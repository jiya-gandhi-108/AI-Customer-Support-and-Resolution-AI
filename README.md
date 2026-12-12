# ResolveAI

ResolveAI is a multi-tenant, AI-powered customer support and resolution platform. It:
- understands messy customer language (typos, slang, follow-ups, seven languages)
- retrieves verified policies and real order data
- performs permitted business operations, with human approval where money or risk is involved
- tells customers accurately what has and hasn't been resolved

Every AI decision is evaluated, auditable and measured.

**Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 · Alembic · LangGraph · Google Gemini · PostgreSQL 16 + pgvector ·
Redis · Celery · Next.js 16 · TypeScript · Tailwind CSS v4 · Recharts · Docker

## What's inside

| Area | Highlights |
|------|------------|
| **Inbox and tickets** | Live inbox (server-sent events), tickets with merge and bulk actions, customer 360°, AI / Copilot / Human modes, takeover, internal notes, translations |
| **AI resolution** | 16-node LangGraph pipeline: normalization, language, intent (multi-intent), entities with verification, sentiment, ambiguity → clarification, planning, hybrid RAG with citations, policy validation, 21 tools, a quality gate and an audit record per run. Gemini, with a deterministic offline fallback |
| **Control** | Refunds and other sensitive actions go to an approvals queue (approved by a different person); deterministic policy code decides money and eligibility; prompt-injection detection |
| **Quality** | Every reply scored on nine dimensions (pass / review / block), human calibration, draft check for agents |
| **Knowledge** | Uploads (PDF, DOCX, Markdown, HTML, CSV, TXT), FAQs, versions, typo-tolerant hybrid search; knowledge-gap detection → draft → review → publish |
| **Operations** | SLA engine (business hours, holidays, pause/resume, explained breach risk, escalation, workload balancing); automation rules (trigger → conditions → actions, no code execution) |
| **Channels** | Embeddable website chat widget (origin allowlist, signed identity, attachments, CSAT); email in and out; Shopify, HubSpot and REST order-system integrations |
| **Insight** | Overview KPIs and charts, rule-based business insights with evidence, Analytics (support, AI, knowledge, agents) with CSV export, the AI decision audit trail (17-point trail, timeline, developer view), a tamper-evident audit log |
| **Platform** | Workspaces, invitations, five roles with permission checks on every route, tenant isolation, encrypted credentials, structured logs, OpenTelemetry |

## Quick start (Docker)

```bash
cp .env.example .env
make up                                   # docker compose up -d --build: db, redis, api, worker, beat, web
docker compose exec api python -m app.seed   # optional: the demo workspace
```

* Dashboard: http://localhost:3000. Choose **Open the demo workspace**, or `demo@resolveai.dev` /
  `ResolveAI-demo-2026`. Other demo users: `manager@`, `arun@`, `sofia@` and `viewer@resolveai.dev`, all with the same
  password.
* API docs (OpenAPI): http://localhost:8000/api/docs
* Health: http://localhost:8000/api/health/ready

The demo workspace **Lumen Home (Demo)** has:
- 42 customers, 115 orders and 72 tickets
- 40 conversations in 7 languages, including typo-heavy ones
- AI-handled, human-handled and escalated conversations, plus 20 real AI runs
- a knowledge base, SLA data and automation rules

Every demo record is flagged and labelled "Demo workspace · fictional data". Running the seed again replaces it.

**No API keys are needed to try it:** without them, ResolveAI uses its offline rules engine and mock commerce data,
and says so in the app. See [docs/going-live.md](docs/going-live.md) to add Gemini, Shopify, HubSpot and email.

## Local development

```bash
docker compose up -d db redis

cd backend                                 # API
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
python -m app.seed                         # optional demo data
AI_EXECUTION_MODE=inline uvicorn app.main:app --reload --port 8000

cd frontend                                # dashboard (proxies /api to :8000)
npm install
npm run dev
```

## Tests and evaluation

```bash
make test               # backend pytest + frontend lint, typecheck, Vitest
make eval               # understanding evaluation (209 labelled messages)
make eval-scenarios     # 31 end-to-end scenarios against the test database
make review who="You"   # human review of evaluation labels
```

- **Backend:** 257 tests, plus 5 migration tests that need PostgreSQL with pgvector and always run in CI.
- **Frontend:** 34 tests.
- **CI** (`.github/workflows/ci.yml`) runs on every push:
  - lint, format and type checks
  - both test suites
  - the scenario evaluation (unauthorized-action prevention must be 100 %)
  - dependency audits and the production build
  - `deploy-smoke`, which boots the production stack and checks it over HTTPS

Current offline baselines and how to read them are in [eval/README.md](eval/README.md).

## How customers reach you

Every conversation, whatever its channel, goes through the same AI pipeline and shows up in the inbox.

- **Website chat widget:** go to *Integrations → Website widget*, add your site under *Allowed websites*, and paste
  the one-line `<script>` snippet before `</body>`. Then turn off test mode.
- **Public support page:** the same chat on its own page at `https://<your-dashboard>/support/<public-key>`. It
  needs no website, so you can share it in emails, on social profiles, in a QR code or on invoices. You'll find the
  link under *Integrations → Website widget*. Turn it off under *Features*.
- **Email:** under *Integrations → Email*, create an inbound address URL and point your email provider's
  inbound webhook (for example SendGrid Inbound Parse or Mailgun Routes) at it. Incoming mail becomes conversations.
- **Trying it yourself:** use *Test as customer* in the inbox, or open the support page link. Chats made in test
  mode are labelled as tests and left out of analytics.

## Deployment

- **One server with Docker:** `cp .env.production.example .env.production`, fill it in, then `make prod-up`. You get
  Caddy with automatic HTTPS, migrations run once, and the API, worker, beat and dashboard. Back up with `make backup`.
- **Render:** the `render.yaml` blueprint.

Full guide: [docs/deployment.md](docs/deployment.md).

## Documentation

| Document | Contents |
|----------|----------|
| [ARCHITECTURE.md](ARCHITECTURE.md) | System design, tenancy, the AI runtime, data model, every subsystem |
| [docs/acceptance.md](docs/acceptance.md) | The 20 acceptance criteria, each with its automated evidence |
| [docs/going-live.md](docs/going-live.md) | Adding Gemini, Shopify, HubSpot, email and REST credentials; installing the widget |
| [docs/deployment.md](docs/deployment.md) | Production on a server or on Render; backups; operations |
| [docs/security.md](docs/security.md) | Security controls and the tests that prove them |
| [eval/README.md](eval/README.md) | Evaluation datasets, baselines, human review |
| `docs/phase-1.md` … `docs/phase-10.md` | What each build phase delivered and verified |

## Repository layout

```
backend/    FastAPI API, LangGraph AI runtime, Celery worker, SQLAlchemy models, Alembic migrations, tests
  app/evaluation/   evaluation datasets and scoring (shared by CLI, dashboard and CI)
frontend/   Next.js dashboard; public/widget.js is the embeddable website chat widget
eval/       evaluation CLI, human review tool, reports
deploy/     Caddyfile and backup script for the production stack
docs/       guides and phase notes
```

## Status

All 10 build phases are complete. Each phase was built and tested before the next started.

| Phase | Scope |
|------:|-------|
| 1 | Architecture, full schema and migrations, API foundation, app shell, Docker, CI |
| 2 | Auth and sessions, workspaces, invitations, roles, customers, tickets, live inbox, demo workspace |
| 3 | AI understanding (typos, multi-intent, follow-ups, 7 languages), LangGraph pipeline, memory, clarification and hand-off, Copilot, traces |
| 4 | Knowledge base and hybrid RAG with citations, tool registry, policy-checked refunds and returns, approvals, commerce adapters |
| 5 | Nine-dimension response quality engine, approvals follow-through, Copilot panel, AI Quality page |
| 6 | Knowledge-gap detection and publishing, reply-language switching, translations, more languages |
| 7 | SLA engine and automation rules |
| 8 | Website chat widget and integrations (Shopify, HubSpot, email, REST) |
| 9 | Overview, Analytics, CSAT, AI decision audit trail, observability |
| 10 | 209-case evaluation set and 31 end-to-end scenarios, security validation, production deployment, documentation |
