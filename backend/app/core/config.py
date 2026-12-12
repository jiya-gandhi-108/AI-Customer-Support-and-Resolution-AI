from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "ResolveAI"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = True

    # Database — async URL for the app, sync URL derived for Alembic.
    database_url: str = "postgresql+asyncpg://resolveai:resolveai@localhost:5432/resolveai"
    db_pool_size: int = 10
    db_max_overflow: int = 10

    redis_url: str = "redis://localhost:6379/0"

    # Security
    secret_key: SecretStr = SecretStr("change-me-in-production-please-32b")
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt integration credentials at rest.
    encryption_key: SecretStr | None = None
    # Public URL of the web app (used in invitation links).
    app_base_url: str = "http://localhost:3000"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])

    # AI provider — Google Gemini is the primary provider; the runtime talks to a provider interface.
    llm_provider: Literal["gemini"] = "gemini"
    gemini_api_key: SecretStr | None = None
    # Model names change often; confirm the current ones in Google AI Studio and set them in .env.
    gemini_chat_model: str = "gemini-2.5-flash"
    gemini_reasoning_model: str = "gemini-2.5-pro"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768
    llm_timeout_seconds: float = 30.0
    # USD per 1M tokens for the chat model. Leave unset and costs are reported as "not configured".
    llm_price_input_per_m: float | None = None
    llm_price_output_per_m: float | None = None
    # inline: run the AI graph in the API process after the request; celery: hand off to the worker.
    ai_execution_mode: Literal["inline", "celery", "off"] = "inline"
    # SLA sweep: in-process loop for single-process deployments (inline mode); Celery beat runs it otherwise.
    sla_sweep_interval_seconds: int = 60

    # Knowledge base
    storage_dir: str = "storage"
    max_upload_mb: int = 15
    # Integrations may only reach public hosts unless explicitly allowed (self-hosted private order systems).
    allow_private_integration_hosts: bool = False
    chunk_target_tokens: int = 350
    chunk_overlap_tokens: int = 50
    retrieval_min_score: float = 0.25  # fused relevance below this counts as "no relevant knowledge"
    # A chunk must also cover at least this share of the question's terms, unless the semantic match alone is strong.
    # Stops "do gift cards expire?" being answered with the gift-wrapping FAQ because both mention "gift".
    retrieval_min_coverage: float = 0.5
    retrieval_strong_semantic: float = 0.75

    # Observability
    otel_exporter_otlp_endpoint: str | None = None

    # Demo mode exposes a read-mostly demo workspace for prospects.
    demo_mode: bool = False

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, v: str) -> str:
        """Managed databases (Render, Neon, Supabase) hand out libpq-style URLs. The app needs the asyncpg form:
        postgresql+asyncpg:// and `ssl=require` instead of libpq-only options (sslmode, channel_binding)."""
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                v = "postgresql+asyncpg://" + v[len(prefix) :]
        parts = urlsplit(v)
        if not parts.query:
            return v
        params = dict(parse_qsl(parts.query))
        mode = params.pop("sslmode", None)
        params.pop("channel_binding", None)
        if mode and mode != "disable" and "ssl" not in params:
            params["ssl"] = "require"
        return urlunsplit(parts._replace(query=urlencode(params)))

    @field_validator("llm_price_input_per_m", "llm_price_output_per_m", "otel_exporter_otlp_endpoint", mode="before")
    @classmethod
    def _blank_to_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            if v.strip().startswith("["):
                import json

                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def sync_database_url(self) -> str:
        """psycopg (migrations, sync tools) spells TLS the libpq way: sslmode=require, not asyncpg's ssl=require."""
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        parts = urlsplit(self.database_url.replace("+asyncpg", "+psycopg"))
        if not parts.query:
            return urlunsplit(parts)
        params = dict(parse_qsl(parts.query))
        ssl = params.pop("ssl", None)
        if ssl and ssl not in ("disable", "false") and "sslmode" not in params:
            params["sslmode"] = "require" if ssl in ("true", "require") else ssl
        return urlunsplit(parts._replace(query=urlencode(params)))

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_production:
        key = settings.secret_key.get_secret_value()
        if key.startswith("change-me") or len(key) < 32:
            raise RuntimeError("SECRET_KEY must be set to a random value of at least 32 characters in production")
        if not settings.encryption_key or not settings.encryption_key.get_secret_value():
            raise RuntimeError("ENCRYPTION_KEY must be set in production (integration credentials are encrypted)")
    return settings
