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
| 2 | Auth + sessions, workspaces, team invites, RBAC, customers, tickets, live inbox, demo workspace | ✅ done |
| 3 | AI understanding (typos, multi-intent, follow-ups, 7 languages), 16-node LangGraph, memory, clarify/hand-off, Copilot, traces, eval set | ✅ done |
| 4 | Knowledge base (upload, FAQ, versions, playground), hybrid RAG with citations, 21-tool registry, policy-checked refunds/returns, approval gate, mock + REST commerce adapters | ✅ done |
| 5 | Nine-dimension response quality engine (pass/review/block, thresholds, human calibration), approvals queue + follow-through, Copilot panel, draft policy check, AI Quality page | ✅ done |
| 6 | Knowledge-gap detection (6 signals, topic grouping, coverage trend, draft → approve → publish, impact tracking), reply-language switching, agent translations, add languages, per-language quality | ✅ done |
| 7 | SLA engine (business calendars, holidays, pause/resume, explained breach risk, alerts, escalation policies, workload + redistribution, compliance analytics) and automation rules (trigger → conditions → actions, templates, dry-run, history) | ✅ done |
| 8 | Embeddable website chat widget (origin allowlist, signed identity, attachments, escalation, live preview) and integrations (Shopify, HubSpot, email in/out, REST) with encrypted credentials, test, sync and history | ✅ done |
| 9 | Overview KPIs + charts + rule-based insights, Analytics (support, AI, knowledge, agents) with CSV export and measured intent/entity accuracy, customer CSAT, AI decision audit trail (17-point trail, timeline, debug view), hash-chain verification, structured observability logs | ✅ done |
| 10 | Eval set (200+), security tests, deployment, docs | next |

Pages for modules that are not built yet say so plainly. They never show placeholder numbers.

## Quick start (Docker)

```bash
cp .env.example .env          # set SECRET_KEY; GEMINI_API_KEY is needed from Phase 3
docker compose up -d --build
```

* Web app: http://localhost:3000
* API docs: http://localhost:8000/api/docs
* Readiness: http://localhost:8000/api/health/ready (Settings → System status shows the same data)

The API container runs `alembic upgrade head` on start.

### Demo workspace

```bash
docker compose exec api python -m app.seed      # or: cd backend && python -m app.seed
```

This creates **Lumen Home (Demo)** with 42 customers, 115 orders, 72 tickets and 40 conversations
in 7 languages, including typo-heavy messages. Every record is flagged `is_demo`. Sign in at
`/login` with **Open the demo workspace**, or use `demo@resolveai.dev` / `ResolveAI-demo-2026`.
Other demo users: `manager@`, `arun@`, `sofia@` and `viewer@resolveai.dev`, all with the same
password. Running the seed again replaces the demo workspace.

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

## AI configuration

Put `GEMINI_API_KEY` in `.env`, and confirm the model names (`GEMINI_CHAT_MODEL` and others) in Google AI
Studio, because Google renames them often. Without a key, ResolveAI runs on a rule-based fallback and shows
that clearly in AI Agents. Optional `LLM_PRICE_INPUT_PER_M` / `LLM_PRICE_OUTPUT_PER_M` turn on cost
estimates. `AI_EXECUTION_MODE=celery` runs AI work in the worker (the Docker default), `inline` runs it
in the API process, and `off` disables it. Measure accuracy with `eval/run_understanding.py` (see
`eval/README.md`).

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
frontend/   Next.js dashboard; public/widget.js is the embeddable website chat widget
eval/       Labelled evaluation dataset and runner (Phase 3+)
docs/       Phase notes and runbooks
```
