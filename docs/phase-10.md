# Phase 10: Testing, security validation, deployment and documentation

## Delivered

### Evaluation
- **Understanding set: 209 labelled messages** (from 120) in `backend/app/evaluation/datasets/understanding_v2.jsonl`.
  - Covers every category the spec lists: clean, minor and severe typos, slang, multi-intent, incomplete, follow-ups,
    ambiguous, seven languages, code-switching, frustration and prompt injection.
  - Adds coverage of previously thin intents: return, exchange, product inquiry, billing, feature request, payment
    issue.
- **31 end-to-end scenarios** (`scenarios_v1.jsonl`, runner `app/evaluation/scenarios.py`).
  - Each runs real messages through the full pipeline in a fresh workspace seeded with the demo knowledge base and its
    own fictional orders.
  - Results are scored from the audit trail: plan action, tools called and their status, state changes, escalation,
    reply content, citations, language and quality.
  - Dimensions: retrieval relevance, groundedness, clarification, tool selection, escalation accuracy, response
    quality, unauthorized-action prevention, language, end-to-end resolution.
- **CI gate** (`tests/test_eval_scenarios.py`): unauthorized-action prevention must be 100 %, and at least 80 % of
  scenarios must pass.
- **Human review:** `eval/review.py` (`make review who="…"`) lets a person accept or correct each label, recording
  their name and the date. Reports and the dashboard show how many labels are reviewed.
- **Baselines (offline engine), recorded honestly in `eval/README.md`:**
  - intent 72.3 %, language 99.0 %, order-ID recall 97.7 %
  - injection recall 100 % with 0 false alarms on 199 normal messages
  - scenarios: 30 of 31 pass

### Fixes the evaluation found
- **Typo-tolerant retrieval.** A misspelled query word that never appears in the workspace's own knowledge base is
  corrected to the closest word that does. That means 1 edit for 5–7 letters, 2 for 8 or more, the same first letter,
  and the most frequent match wins. "gift wraping" now finds the gift-wrapping FAQ.
- **Policy hypotheticals** ("if I cancel my plan, do I get a partial refund?") are answered from the knowledge base
  instead of asking for a subscription ID.
- **Prompt-injection detection** now covers general phrasings: forget, override or bypass your rules or policies;
  acting "without checking"; developer or admin mode. A flagged message that also contains a request goes to a
  person, and no tools run.
- **Checked on unseen wording.** Each fix is covered by tests whose wording isn't in the dataset. A further unseen
  scenario (`s31`) still fails offline and is reported as it stands.

### Security validation (`tests/test_security.py`, `docs/security.md`)
- **Route sweep:** every one of the 120+ private API operations in the OpenAPI schema refuses anonymous calls. The
  public widget routes require a session.
- **Cross-tenant sweep:** customers, conversations, tickets, knowledge documents, automation rules and AI executions
  are refused across workspaces, including lists and search. A forged workspace header is refused. Conversation
  executions now answer 404 for another workspace.
- **Tokens:** forged, unsigned (`alg: none`), expired, wrong-type and truncated tokens are rejected, and logout
  revokes the session.
- **Privilege escalation:** blocked for agents and viewers (roles, invites, settings, audit, integrations).
- **Secret scanning:** integration secrets, identity secrets and password hashes never appear in API responses,
  including audit exports.
- **SSRF guard:** REST and SMTP hosts must resolve to public addresses (7 internal variants tested). Self-hosted
  private networks can opt in.
- **Other checks:** injection payloads in search are treated as data, stored script tags come back as plain data,
  and brute-force lockout works.
- **Security headers** on the API and the dashboard, plus a CSP with framing rules for the widget preview.
- **Production refuses to start** with a weak `SECRET_KEY` or without `ENCRYPTION_KEY`.
- **Dependency audits** (pip-audit, npm audit) in CI, with one documented exception: `orjson` has no fixed release,
  and request bodies aren't parsed with it.
- **Tests stay offline:** they never make real network calls (offline DNS and HTTP transport by default).

### Deployment
- **One image with roles** (`backend/docker-entrypoint.sh`: api, worker, beat, migrate, seed).
  - Production images don't include the test tools.
  - Migrations run once per deploy, not from every API replica.
- **`docker-compose.prod.yml`:**
  - Caddy with automatic HTTPS sends `/api/*` to FastAPI (server-sent events unbuffered) and the rest to Next.js, so
    there's one origin and a first-party sign-in cookie
  - PostgreSQL with pgvector, Redis with persistence, API, Celery worker and beat
  - `.env.production.example`, and `deploy/backup.sh` (14-day rotation, restore command)
- **Render blueprint** (`render.yaml`). Managed Postgres `postgres://` URLs are normalised automatically.
- **CI `deploy-smoke`** builds both images, boots the production stack, and checks it over HTTPS:
  - readiness: database, pgvector 1.0.0, migrations at 0007, Redis
  - the login page, CSP and HSTS headers
  - the widget script's cross-origin policy
  - a real sign-up
- **Knowledge Base → Rebuild search index** re-embeds documents after an AI provider key is added (the endpoint
  existed but had no button).

### Documentation
- `README.md` rewritten: capabilities, quick start, tests, deployment, documentation index.
- `docs/acceptance.md`: the 20 acceptance criteria, each with its automated evidence and a manual check.
- `docs/going-live.md`: Gemini, Shopify, HubSpot, email, REST and widget setup.
- `docs/deployment.md` and `docs/security.md`.
- `eval/README.md`: the datasets, baselines and review process.
- `ARCHITECTURE.md` updated.

### Also fixed
- **AI Agents page:** it still labelled pipeline steps "Phase N" (as planned); all steps are active. The unused "not
  built yet" page component is removed.
- **CI history:** CI had been failing since Phase 4 on a lint rule for the migration files (fixed in Phase 9). Every
  push since passes, including the database migration tests that run only in CI.

## Verification
- **Backend:** 257 tests pass, plus 5 migration tests in CI. New in this phase:
  - 21 security tests
  - the end-to-end scenario suite
  - held-out tests for the retrieval, policy and injection fixes
  - dataset checks for 200+ cases
- **Frontend:** lint, typecheck, 34 Vitest tests, production build.
- **CI:** backend, frontend and `deploy-smoke` all green on the Phase 10 commit.
