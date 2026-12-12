import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.ratelimit import close_redis
from app.db.session import dispose_engine

log = get_logger("app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    log.info("startup", environment=s.environment, llm_provider=s.llm_provider)
    sweeper = None
    if s.ai_execution_mode == "inline" and s.sla_sweep_interval_seconds > 0:
        import asyncio

        from app.sla.sweeper import loop

        sweeper = asyncio.create_task(loop(s.sla_sweep_interval_seconds))
    yield
    if sweeper:
        sweeper.cancel()
    from app.services.ai_dispatch import drain

    await drain(max_wait=20)
    await dispose_engine()
    await close_redis()
    log.info("shutdown")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title=f"{s.app_name} API",
        version="0.1.0",
        description="Multi-tenant AI customer support and resolution platform.",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Workspace-Id", "X-Request-Id", "Idempotency-Key"],
    )

    def _security_headers(request: Request, response) -> None:
        """Defence-in-depth headers on every API response (the dashboard sets its own in next.config.ts)."""
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if not request.url.path.startswith("/api/docs"):  # Swagger UI loads its own assets
            h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if s.is_production:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id, path=request.url.path)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled_error")
            response = JSONResponse(
                {"error": {"code": "internal_error", "message": "Unexpected error", "request_id": request_id}},
                status_code=500,
            )
        response.headers["X-Request-Id"] = request_id
        _security_headers(request, response)
        log.info(
            "request",
            method=request.method,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - start) * 1000, 1),
        )
        return response

    @app.middleware("http")
    async def widget_cors(request: Request, call_next):
        """The public widget API is called from customers' websites. Origins are checked per workspace inside each
        endpoint (allow-list); here we only echo the origin so the browser can read the (allowed or refused) answer.
        No cookies or credentials are ever accepted on these routes."""
        if not request.url.path.startswith("/api/widget"):
            return await call_next(request)
        origin = request.headers.get("origin")
        headers = {
            "Access-Control-Allow-Origin": origin or "*",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Widget-Session",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }
        if request.method == "OPTIONS":
            from starlette.responses import Response

            return Response(status_code=204, headers=headers)
        response = await call_next(request)
        for k, v in headers.items():
            response.headers[k] = v
        if "access-control-allow-credentials" in response.headers:
            del response.headers["access-control-allow-credentials"]
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail:
            body = {"error": detail}
        else:
            body = {"error": {"code": f"http_{exc.status_code}", "message": str(detail)}}
        return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        fields = [
            {"field": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path")), "message": e["msg"]}
            for e in exc.errors()
        ]
        message = fields[0]["message"] if fields else "Invalid request"
        return JSONResponse(
            {"error": {"code": "validation_error", "message": message, "fields": fields}}, status_code=422
        )

    app.include_router(api_router, prefix="/api")
    return app


app = create_app()
