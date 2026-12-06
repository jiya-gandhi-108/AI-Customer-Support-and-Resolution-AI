# ResolveAI

ResolveAI is a multi-tenant, AI-powered customer support and resolution platform. It understands
messy customer language, retrieves verified policy and order data, performs authorized business
operations with human approval where required, and checks whether each problem was actually resolved.

**Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 · Alembic · LangGraph · Google Gemini ·
PostgreSQL 16 + pgvector · Redis · Celery · Next.js 16 · TypeScript · Tailwind CSS v4 · Recharts

See [ARCHITECTURE.md](ARCHITECTURE.md) for the system design and the phase plan.

## Status

Built phase by phase. Every phase is tested before the next one starts.

| Phase | Scope | State |
|------:|-------|-------|
| 1 | Architecture, full 33-table schema + migration, API foundation, app shell, Docker, CI | ✅ done |
| 2 | Auth, tenants, RBAC, customers, tickets, conversations, inbox | next |
| 3–10 | AI understanding, RAG + tools, approvals + quality scoring, multilingual + gaps, SLA + automation, widget + integrations, analytics + audit, hardening + deploy | planned |

Pages for modules that are not built yet say so plainly. They never show placeholder numbers.

## Quick start (Docker)

```bash
cp .env.example .env          # add GEMINI_API_KEY (needed from Phase 3)
docker compose up -d --build
```

* Web app: http://localhost:3000
* API docs: http://localhost:8000/api/docs
* Readiness: http://localhost:8000/api/health/ready (Settings → System status shows the same data)

The API container runs `alembic upgrade head` on start.

## Local development

```bash
docker compose up -d db redis

# API
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Web
cd frontend
npm install
npm run dev
```

## Tests

```bash
cd backend && pytest -q          # migration tests need Postgres with pgvector (docker compose db)
cd frontend && npm run lint && npm run typecheck && npm test
```

CI (`.github/workflows/ci.yml`) runs the backend suite against `pgvector/pgvector:pg16`. The job
fails if any test is skipped, so the migration tests always run there.

## Repository layout

```
backend/    FastAPI API, Celery worker, SQLAlchemy models, Alembic migrations, tests
frontend/   Next.js dashboard
widget/     Embeddable website chat widget (Phase 8)
eval/       Labelled evaluation dataset and runner (Phase 3+)
docs/       Phase notes and runbooks
```
