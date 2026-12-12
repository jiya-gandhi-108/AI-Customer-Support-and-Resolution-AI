# ResolveAI — Architecture

ResolveAI is a multi-tenant AI customer support and resolution platform. This document is the
source of truth for how the system is put together. Each development phase updates it.

## 1. System overview

```
                ┌──────────────────────┐        ┌──────────────────────┐
  Agents ──────▶│  web (Next.js 16)    │        │ widget.js (embed)    │◀── End customers
                │  dashboard + inbox   │        │ on business websites │
                └─────────┬────────────┘        └──────────┬───────────┘
                          │ REST + SSE (JWT)                │ REST + SSE (public key + origin check)
                          ▼                                 ▼
                ┌───────────────────────────────────────────────────────┐
                │                 api (FastAPI, Python 3.12+)            │
                │  auth · tenants · tickets · inbox · KB · tools · SLA   │
                │  widget · analytics · audit                           │
                │        │                                              │
                │        ▼                                              │
                │  AI runtime: LangGraph resolution graph               │
                │  (normalize → language → context → intent → entities  │
                │   → sentiment → ambiguity → retrieve → plan → policy  │
                │   → tools/approval → evaluate → respond → persist)    │
                └───────┬───────────────────┬──────────────────┬────────┘
                        │                   │                  │
                ┌───────▼───────┐   ┌───────▼───────┐  ┌───────▼────────┐
                │ PostgreSQL 16 │   │    Redis 7    │  │ worker (Celery)│
                │ + pgvector    │   │ cache, pubsub,│  │ ingestion, SLA │
                │ system of rec │   │ rate limits,  │  │ sweeps, rules, │
                └───────────────┘   │ Celery broker │  │ gap detection  │
                                    └───────────────┘  └────────────────┘
                        LLM provider: Google Gemini (behind a provider interface)
```

| Service  | Tech | Responsibility |
|----------|------|----------------|
| `api`    | FastAPI, SQLAlchemy 2 (async), Pydantic v2 | All HTTP APIs, SSE streams, LangGraph execution for live conversations |
| `worker` | Celery on Redis | Document ingestion/embedding, SLA sweeps, automation rules, knowledge-gap aggregation, evaluation runs |
| `web`    | Next.js (App Router), TypeScript, Tailwind, shadcn/ui, Recharts | Agent/admin dashboard |
| `widget` | Framework-free TypeScript bundle | Embeddable website chat |
| `db`     | PostgreSQL 16 + pgvector | System of record, vector index, append-only audit |
| `redis`  | Redis 7 | Broker, pub/sub for real-time fan-out, rate limiting, idempotency keys |

## 2. Repository layout

```
backend/
  app/
    core/        config, logging, security, errors
    db/          engine/session, declarative base, mixins
    models/      SQLAlchemy models (one module per domain)
    schemas/     Pydantic API schemas            (Phase 2+)
    api/         routers; `deps.py` holds auth + tenant resolution
    services/    domain services (tickets, SLA, KB …)  (Phase 2+)
    ai/          LangGraph graph, nodes, LLM provider, prompts  (Phase 3+)
    tools/       tool registry + commerce adapters  (Phase 4)
    worker.py    Celery app
  alembic/       migrations
  tests/
frontend/        Next.js app
widget/          embeddable widget                 (Phase 8)
eval/            evaluation dataset + runner       (Phase 3+, 200+ cases by Phase 10)
docs/            phase notes, runbooks
```

## 3. Multi-tenancy

* **Tenant = organization = workspace.** A user may belong to several organizations through
  `organization_members` (this powers workspace switching). Each organization is one workspace.
* Every tenant-owned table carries a non-null `organization_id` FK with `ON DELETE CASCADE`
  and an index leading with `organization_id`.
* Tenant resolution happens once per request in `api/deps.py`: the JWT gives the user, the
  `X-Workspace-Id` header selects the organization, membership is verified, and the resulting
  `TenantContext` is the only way services get an organization id. Services never accept an
  organization id from the request body.
* Repository helpers apply `organization_id = :ctx` to every query. Tests assert cross-tenant
  reads return 404, not 403, so the system does not reveal that a record exists.
* Retrieval (pgvector) filters by `organization_id` **inside** the SQL query, before the
  similarity ordering, so one tenant's documents can never be returned to another tenant.

## 4. AI runtime design principles

1. **LLMs interpret, code decides.** Gemini is used for understanding (normalization, intent,
   entities, sentiment), for reasoning over retrieved evidence, and for writing responses.
   Permissions, refund amounts, eligibility windows, SLA maths and policy checks are
   deterministic Python.
2. **Structured outputs only.** Every LLM call that feeds a decision returns a Pydantic model
   (Gemini `response_schema`). Invalid output → one retry → safe fallback (clarify or escalate).
3. **Verify before acting.** Extracted entities (order IDs, amounts) are looked up through
   read-only tools and must match the conversation's customer before any state-changing tool
   can use them.
4. **Tools are the only path to data.** The LLM never sees SQL or the database. The tool registry
   declares, for each tool, whether it is read-only or state-changing, the permission it
   requires, its argument schema, and whether it needs approval. State-changing tools require an
   idempotency key.
5. **Untrusted text stays data.** Customer messages and retrieved chunks go into prompts inside
   delimited sections marked as untrusted. System policy is never built from them.
6. **Confidence is measured, not asserted.** Routing thresholds (clarify / act / escalate) are
   calibrated against the human-labelled evaluation set. They are not the model's self-reported
   confidence.
7. **Everything is traced.** Each graph run creates an `agent_executions` row. Each node writes
   an `agent_traces` row with its inputs, outputs, latency, tokens and cost. These rows feed the
   audit timeline. The traces hold concise decision summaries, never hidden reasoning.

## 5. Data model (Phase 1 schema)

All 33 tables from the spec exist from the first migration, so later phases add behaviour rather
than reshaping core tables. Highlights:

* `messages` stores `original_text` (never modified), plus `normalized_text`, `language`,
  `language_confidence`, `is_mixed_language`, and an `ai_annotations` JSONB column (intents,
  entities, sentiment) linked to the execution that produced them.
* `knowledge_documents` (versioned, `is_active`) → `document_chunks` (text, tsvector for keyword
  search, metadata) → `embeddings` (`vector(768)`, model name). Hybrid retrieval combines a
  BM25-style `ts_rank` with cosine distance.
* `audit_logs` is append-only. A database trigger rejects `UPDATE` and `DELETE`, and each row
  stores `prev_hash` and `row_hash` (SHA-256 chain per organization), so tampering is detectable.
* `tool_calls` has a unique `(organization_id, idempotency_key)` constraint.
* `is_demo` flags on customers, conversations, tickets, orders and documents keep seeded demo
  data apart from real records.

## 6. Authentication and real time (Phase 2)

* **Sessions.** Login returns a 15-minute JWT access token, which the browser keeps in memory only.
  A refresh token sits in an httpOnly, SameSite=Lax cookie scoped to `/api/auth`. Every refresh
  rotates it (`user_sessions.family_id`). Replaying an already-rotated token revokes the whole
  family, which ends the stolen session and the real one.
* **Same-origin API.** Next.js rewrites `/api/*` to the FastAPI service, so the browser never makes
  cross-origin calls and the cookie never leaves the first party.
* **Real time.** Writes publish workspace-scoped events to Redis (`rt:org:<id>`), and
  `/api/stream` relays them to browsers over SSE. Events raised inside a request are held until the
  database transaction commits, so a client that refetches on an event always sees the committed
  state. The stream resolves auth with a short-lived DB session, so long streams never hold a pool
  connection.
* **Audit chain.** `record_audit` takes a per-organization advisory lock and hashes each row together
  with the previous row's hash. `verify_chain` recomputes the chain to detect tampering.

## 7. AI runtime (Phase 3)

```
customer message ─▶ (after commit) ─▶ run_message  [Redis lock per conversation]
  load context (short txn: history, memory, pending question, orders, settings) → AgentExecution row
  graph (no txn held):
    message_normalizer → language_detector → context_retriever → intent_classifier (1 LLM call)
    → entity_extractor (regex ∪ LLM, verified against DB) → sentiment_analyzer → ambiguity_detector
    ─┬─ clarification ─────────────────────────────┐
     └─ knowledge_retriever ─▶ action_planner ◀────┘ → policy_validator ─┬─ tool_executor → human_approval
                                                                       └──────────────┬──────────────────┘
       response_generator → response_quality_evaluator → conversation_persister → audit_logger
```

* **Providers.** `GeminiProvider` uses schema-constrained JSON (`response_schema=Understanding`). On an
  error or invalid output it retries once, then `HeuristicProvider` (rules, measured in eval) takes over and
  the fallback reason is recorded. Model names and per-token prices come from env. Cost is reported only
  when prices are configured.
* **Modes.** AI sends the reply if deterministic checks pass, otherwise it holds the reply and hands off.
  Copilot stores a suggestion on the execution. Human only annotates the message (configurable).
* **Memory.** `conversations.entity_memory` holds verified entities, recent intents, summary and actions.
* **Knowledge (Phase 4).** Upload → parse (PDF/DOCX/TXT/CSV/MD/HTML) → heading-aware chunks → embeddings
  (Gemini, or an offline hashing model that is labelled as such). Retrieval fuses pgvector cosine (0.55),
  `ts_rank_cd` (0.30) and term coverage (0.15). A chunk is *relevant* only if it scores ≥ `RETRIEVAL_MIN_SCORE`
  **and** covers ≥ `RETRIEVAL_MIN_COVERAGE` of the question's terms (or matches strongly by meaning). No relevant
  chunk means hand-off, never an invented answer. The playground uses the same rule.
* **Tools (Phase 4).** `app/tools/registry.py`: typed args, read/write split, permission per tool, an AI
  allow-list, verified-entity scoping (the AI can only touch the current customer's verified records),
  idempotency keys, and an approval gate. Refund/return eligibility is deterministic code (`app/tools/policy.py`).
  Commerce goes through an adapter (`mock` backed by the DB, or `rest` for a real sandbox).
* **Quality engine (Phase 5).** `app/ai/evaluation.py` scores every AI draft (sent, held, Copilot suggestion,
  post-approval update) on nine dimensions. Rule-based checks decide the critical ones (action claims, grounding,
  leakage, placeholders, requests for secrets) and block on their own. An optional LLM judge may only *lower*
  relevance, completeness, clarity and tone. Outcome: block on any critical failure or score < `review_min`; review
  on any failed check or score < `pass_min`; else pass. Workspaces set thresholds and whether review drafts are held
  or sent-and-flagged. Results are stored in `response_quality_scores`; managers label drafts and
  `/api/quality/calibration` reports agreement, the confusion matrix, pass-when-a-person-would-block counts, and a
  threshold suggestion once ≥ 20 labels exist. A quality score never authorizes anything.
* **Approvals follow-through (Phase 5).** Approve runs the tool in the approver's context, then sends the customer
  an update built only from the executed result (through the same quality gate). Reject sends nothing; the
  conversation returns to an agent with the reviewer's reason as a note.
* **Copilot (Phase 5).** `GET /conversations/{id}/copilot` assembles summary, suggested reply, articles, missing
  info, recommended resolution (write actions only *suggested*), and a note draft. `POST …/copilot/check` runs an
  agent's draft through the deterministic checks as advice.
* **Knowledge gaps (Phase 6).** After each execution, `app/knowledge/gaps.py` records signals as
  `knowledge_gap_events`: no relevant source, weak match, repeated clarification, escalation, "that didn't help"
  after an AI answer, and documents that state different numbers for the same thing. Events are grouped into
  `knowledge_gap_records` by stemmed topic words. The dashboard shows top gaps, unanswered questions, missing
  categories, FAQ/article suggestions and daily coverage (from executions). Drafts come from the real questions
  (template, or Gemini with `[CONFIRM: …]` placeholders for every fact); publishing needs `knowledge:publish`, an
  accuracy confirmation and no placeholders left. Impact = events in the 14 days before vs since publishing.
* **Languages (Phase 6).** Reply language switches only on a confidently detected message; otherwise it stays with
  the conversation's language, then the customer's preferred language, then the workspace default. Internal
  summaries are written in the workspace language. Agents can translate a message on demand (model only; stored
  beside the untouched original). Admins can add languages beyond the initial seven.
* **SLA engine (Phase 7).** `app/sla/calendar.py` does business-time maths (working hours per weekday, policy time
  zone, holidays, or 24/7). Due dates come from the matching policy (category-specific, else default). Waiting on
  the customer pauses the resolution clock; a customer reply resumes it and pushes the deadline by the paused
  working time. `app/sla/engine.py` scores breach risk as a sum of named factors (time used, priority, unassigned,
  agent load vs capacity, queue length, historical median for the category when n ≥ 5, reopens, upset customer,
  escalation), every factor shown with its weight. No ML model and no accuracy claims. A sweep (in-process loop in
  inline mode, Celery beat otherwise; every 60 s) persists status/risk, records SLA events, notifies assignees and
  managers on transitions only, applies the policy's escalation rules, and fires `sla.*` automation triggers.
* **Automation (Phase 7).** `app/automation/schema.py` is the whole rule language: 7 triggers, 17 whitelisted fields
  with typed operators, 11 action types and a fixed set of `{{placeholders}}`; anything else is rejected at
  validation. `app/automation/engine.py` evaluates rules in order inside savepoints (a failing rule is recorded,
  never breaks the request), records every run with condition-by-condition explanations, and doesn't let actions
  re-trigger rules. Customer follow-ups pass the same critical policy checks as AI replies.
* **Grounding.** Every identifier and amount in a reply must appear in tool facts or retrieved sources, action
  claims need a succeeded tool call, and only sources the reply actually draws on are cited.
  `pending_question` holds the one outstanding clarification, with candidates and an attempt count.
  Verified information is never requested twice. After `max_clarifications` attempts the conversation
  is handed to a person.
* **Hand-off.** The conversation goes to Human mode and Escalated status, `handoff_summary` is saved
  (issue, intents, verified entities, recent messages, previous actions, suggested next steps), the
  linked ticket is created or escalated, and an AI-drafted internal note is added.
* **Observability.** Each node writes an `agent_traces` row (duration, decision summary, tokens, model,
  error). Raw outputs and token data are visible only with `audit:debug`.

## 8. Website widget and integrations (Phase 8)

- **Widget.** `frontend/public/widget.js` is a dependency-free script that runs in a closed Shadow DOM and renders
  text with `textContent` only. It talks to the public `/api/widget/*` routes:
  - `init` returns a session token once (only its hash is stored)
  - `messages`, `typing`, `attachments`, `identify` and `escalate`
  - `stream` is server-sent events over `fetch`, with the token in an `X-Widget-Session` header
- **Trust model.**
  - The public key only identifies a workspace.
  - Every request's origin must match the allowlist, and sessions are bound to their origin.
  - CORS for widget routes echoes the origin without credentials, and the server still enforces the allowlist.
  - Visitor-typed identity is a claim. Linking to a customer requires an HMAC signature from the business's server.
  - Stream events are re-checked against the session's own conversation, so notes and other chats never leak.
- **Pipeline reuse.** Widget messages go through the same path as dashboard messages: realtime publish, SLA
  "customer replied", the `message.received` automation trigger, then the AI after commit. Widget settings add a
  handling mode, a knowledge-category retrieval filter and business-hours availability.
- **Integrations.** `app/integrations/providers.py` defines each provider's fields, connection test and sync behind
  a swappable `httpx` transport (mocked in tests).
  - Credentials are Fernet-encrypted JSON.
  - Status, last error, last sync and a capped history live on the `integrations` row.
  - Outbound email is delivered after commit (`email.deliver` Celery task in worker mode) and its result is stored on
    the message.
- **Test traffic.** `conversations.is_test` marks preview and test-mode chats. Quality, SLA and gap analytics
  exclude them.

## 9. Analytics and the AI decision audit trail (Phase 9)

- **Analytics** (`app/analytics/service.py`): computed on request from operational tables for a period in the
  workspace time zone.
  - Each metric is `{value, n, kind, unit, previous}`.
  - `kind` is `measured` (records), `evaluation` (labelled test set) or `estimate` (token prices).
  - Rates with no denominator are `null`, never 0.
  - Test conversations are excluded everywhere.
- **Insights** (`app/analytics/insights.py`) are deterministic rules with minimum counts and attached evidence.
- **CSAT** is written only by `POST /api/widget/csat`, once, after resolution.
- **Evaluation runs** reuse `app/evaluation/understanding.py` (also the CLI) with the workspace's provider and store
  an `evaluation_runs` row.
- **Audit** (`app/api/routes/audit.py`):
  - The trail joins the execution summary, node traces, the trigger and reply messages, tool calls, approvals, the
    quality score and audit entries.
  - The timeline is those records sorted by their own timestamps.
  - `audit:debug` unlocks raw node I/O and full tool results.
  - `audit_logs` is append-only (trigger) and hash-chained; `/audit/logs/verify` recomputes the chain.
- **Observability:** `ai.node`, `ai.execution` and `tool.call` structured log lines carry the workspace,
  conversation and execution IDs, latency, tokens and model, with no message text.

## 10. Evaluation, security validation and deployment (Phase 10)

- **Evaluation** (`app/evaluation/`):
  - `understanding.py` scores 209 labelled messages without a database.
  - `scenarios.py` runs 31 end-to-end scenarios, each in a fresh workspace with the demo knowledge base and its own
    orders, and checks the result from the audit trail: plan, tools, reply, citations, escalation, quality.
  - The same code backs the CLI, **Analytics → Run evaluation**, and the CI gate (unauthorized actions 100 %).
  - Labels carry `human_reviewed`; `eval/review.py` records human review.
- **Security** (`tests/test_security.py`, `docs/security.md`):
  - an OpenAPI-driven route sweep and a cross-tenant sweep
  - token tampering, privilege escalation, secret scanning and injection payloads
  - SSRF guard (`app/integrations/netguard.py`), security headers, production key checks, dependency audits
- **Deployment:**
  - One image with roles (`docker-entrypoint.sh`: api, worker, beat, migrate, seed).
  - `docker-compose.prod.yml`: Caddy (TLS) sends `/api` to FastAPI and the rest to Next.js; migrations run once in a
    one-off service.
  - A Render blueprint.
  - CI `deploy-smoke` boots the production stack and checks it over HTTPS.

## 11. Security baseline

Argon2 password hashing · short-lived JWT access tokens + rotating refresh tokens · RBAC
(Owner, Administrator, Support Manager, Support Agent, Viewer) enforced by permission strings ·
Redis rate limiting · strict CORS allowlist · Fernet-encrypted integration credentials ·
upload validation (MIME sniffing + size limits) · PII redaction in logs · origin allowlist for
the widget.

## 12. Observability

structlog JSON logs carry `request_id`, `organization_id`, `conversation_id` and `execution_id`.
OpenTelemetry instrumentation for FastAPI, SQLAlchemy and outbound HTTP is configured through
`OTEL_EXPORTER_OTLP_ENDPOINT` and stays off when that variable is unset. Token usage and cost
are recorded per node in `agent_traces`.

## 13. Phase plan

| Phase | Scope | Status |
|------:|-------|--------|
| 1 | Architecture, monorepo, full schema + migration, app shells, Docker, CI | ✅ |
| 2 | Auth, tenants, RBAC, customers, tickets, conversations, inbox APIs + UI | ✅ |
| 3 | AI understanding + LangGraph + conversation memory | ✅ |
| 4 | RAG, knowledge base, tool registry, mock commerce adapter | ✅ |
| 5 | Approvals queue, Copilot, response quality scoring | ✅ |
| 6 | Multilingual support, knowledge-gap detection | ✅ |
| 7 | SLA prediction, automation | ✅ |
| 8 | Chat widget, integrations | ✅ |
| 9 | Analytics, observability, audit trail UI | ✅ |
| 10 | Evaluation (200+), security validation, deployment, docs | ✅ |
