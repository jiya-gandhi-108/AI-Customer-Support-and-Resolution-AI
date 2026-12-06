# Phase 1 — Architecture and foundation

## Delivered
- `ARCHITECTURE.md`: services, tenancy model, AI runtime principles, data model, security, phase plan.
- Backend: settings (env-driven, Gemini-first), structured logging with PII redaction, async DB session,
  request-ID middleware, `/api/health/live` and `/api/health/ready` (DB, pgvector, migration revision, Redis),
  Celery app, RBAC catalogue for the five roles.
- Schema: all 33 spec tables in SQLAlchemy and one Alembic revision (`0001`). It includes the pgvector
  `vector(768)` column with an HNSW cosine index, a generated `tsvector` column for keyword search,
  tenant-scoped idempotency on tool calls, an append-only `audit_logs` table enforced by DB triggers,
  and the seeded system roles.
- Frontend: design tokens, a collapsible sidebar with all 14 sections, a keyboard global search,
  notification, workspace and user menus, a mobile nav, a live System status card, and honest
  "not built yet" states.
- Docker Compose (db, redis, api, worker, beat, web), Dockerfiles, Makefile, CI workflow.

## Verification
- Backend: 39 tests pass, plus 5 migration tests. These need pgvector, which this build sandbox
  cannot install, so they run in CI, where the job fails if any test skips. The migration DDL was also
  applied to a real PostgreSQL 16 here, with only the pgvector table left out. That check confirmed
  32 tables, the seeded roles and the append-only trigger rejecting UPDATE.
- Frontend: lint, typecheck, 5 component tests and a production build all pass. The pages were
  checked in a headless browser at desktop and mobile sizes.

## Decisions
- One organization = one workspace. A user can belong to many (workspace switching).
- Enums are stored as VARCHAR + CHECK constraints, so adding a value is an easy migration.
- Embeddings use 768 dimensions (Gemini `gemini-embedding-001` with reduced output dimensionality).
