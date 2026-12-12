# Phase 9: Analytics, observability and the AI decision audit trail

## Delivered

### Overview dashboard
- **KPI cards:** conversations, open tickets, resolved tickets, resolved by AI, escalated to a person, average first
  response, average resolution, customer satisfaction, AI resolution rate, SLA compliance, pending approvals, and
  tickets at risk of an SLA breach.
- Each card shows its sample size and the change vs the previous period of the same length.
- **When there's no data, cards say so** ("No ratings yet", "No SLA deadlines decided") instead of showing 0 %.
- **Ten charts:**
  - ticket volume (created vs resolved)
  - AI vs human resolution
  - category distribution and priority distribution
  - resolution-time trend and first-response trend
  - CSAT trend
  - SLA compliance
  - AI execution success
  - agent workload
- Every chart has a table view of the same numbers. Days without data are gaps, not zeros.
- The two-series colours are a validated colour-blind-safe pair. A legend and the table view cover the one with lower
  contrast.
- **Business insights**, generated from records by explicit rules, each with the numbers behind it and a link to the
  records:
  - most common problems
  - growing ticket categories
  - largest open backlog
  - knowledge gaps
  - repeated complaints and repeat contacts
  - common escalation reasons
  - automation opportunities (categories without a routing rule; intents the AI mostly hands off)
- An insight appears only with at least 5 related records. No language model writes them, so nothing is invented.
- Period: 7, 30 or 90 days, or custom dates, kept in the URL.

### Analytics page (Support · AI · Knowledge · Agents)
- **Support:**
  - created, resolved, open and escalated tickets
  - backlog trend
  - first response and resolution (mean and median)
  - CSAT
  - SLA compliance for resolution and first response
  - categories and priorities
- **AI:**
  - AI-handled and AI-resolved conversations, AI resolution rate
  - human takeover rate, clarification rate and escalation rate
  - tool success, per tool, including calls blocked by policy and p50 latency
  - response-quality average and pass rate
  - retrieval relevance and best score
  - p50 and p95 latency
  - tokens, and estimated cost (only when LLM prices are configured; otherwise the page says why it isn't estimated)
  - outcomes, providers and models
- **Intent and entity accuracy are measured, not guessed.** Live traffic has no answer keys, so **Run evaluation**
  scores the workspace's configured provider on the labelled dataset and stores an `evaluation_runs` row.
  - The scoring code moved into `backend/app/evaluation/understanding.py`; the CLI in `eval/` now uses it.
  - The page shows top-1 intent accuracy, order-ID precision and recall, language detection, multi-intent,
    follow-ups, and prompt-injection recall and false-alarm rate.
  - It also shows the case count, the provider, and the fact that the labels are drafts until a person reviews them.
- **Knowledge:**
  - retrieval success (share of knowledge questions with a relevant source), with a daily trend
  - unanswered questions with their text
  - open, new and resolved gaps
  - most-cited articles in the period, and documents never retrieved
- **Agents:**
  - resolved tickets, median resolution, replies
  - current open workload
  - CSAT (with n), SLA met, and escalation rate
- **Labels:** measured figures are unlabelled, test-set figures are labelled **Test set**, and price-based figures
  are labelled **Estimate**.
- **CSV export** (`analytics:export`):
  - metrics with sample size, kind and previous period, plus every table
  - cells are spreadsheet-safe (a value can never start a formula)
  - each export is audited
- **Test chats** from the widget preview or test mode are excluded everywhere.

### Customer satisfaction (real, not entered)
- When a website chat is resolved, the widget asks "How did we do?" with 1–5 stars and an optional comment.
- The rating is accepted once per conversation, only after resolution, and only from that visitor's session.
- Agents can see it but can't set it. Migration `0007` adds the comment and submission time, plus a 1–5 check
  constraint.
- In the demo workspace (fictional data), seeded resolved conversations carry ratings as if customers had rated them.

### Audit Logs page
- **AI decisions:**
  - search by execution ID or conversation ID
  - filter by status, outcome, node, errors only and date range
  - export to CSV
- **The inspector shows all 17 decision points from the spec,** built from what was recorded:
  - the original message, detected language and normalized interpretation
  - intent with scores, and entities with verification
  - sentiment and urgency, and conversation context
  - knowledge retrieved, with score, keyword and semantic relevance
  - the plan, and the policy validation result
  - tool calls and their outcomes, and approval decisions (who and when)
  - the final response, the quality evaluation, and the escalation or resolution reason
- Only concise decision summaries are shown; private model reasoning is never stored.
- **The timeline** lists stored records in time order: the message, the execution start, every node trace (with
  duration and retries), tool calls, approval requested and decided, the quality score, the reply sent, audit entries
  and the execution end. Nothing is synthesised.
- **Developer tab** (`audit:debug`, admins and owners): per-node status, duration, attempt, provider and model,
  tokens, cost, errors, and raw inputs and outputs. Also retries, fallback reason and final-state keys.
- Without `audit:debug`, tool results show only their shape, not customer data.
- **Audit log:**
  - filter by action prefix, actor, record type, related ID and dates
  - expandable details with the entry hash
  - CSV and JSON export (`audit:export`, itself audited)
  - **Verify integrity** recomputes the whole hash chain
- Entries are append-only: a database trigger rejects UPDATE and DELETE, and a test proves it.

### Observability
- **Structured logs** (structlog, JSON):
  - one `ai.node` line per graph node: node, status, duration, provider and model, tokens, error
  - one `ai.execution` line per run: status, outcome, duration, tokens, estimated cost
  - one `tool.call` line per tool call: tool, status, latency, attempt, error
- Every line carries the workspace, conversation and execution IDs. Arguments and message text aren't logged, and
  the existing PII redaction still applies.
- OpenTelemetry stays available through `OTEL_EXPORTER_OTLP_ENDPOINT`.

### Also fixed
- **Demo timeline order:** the demo seed now shifts each backdated AI run's traces, tool calls, quality scores and
  replies together, so the timeline keeps its real order. Audit entries keep their true write time; they can't be
  edited.
- **Ruff config:** ruff now treats `alembic` as a third-party package, so the migration files pass CI lint. The local
  `alembic/` folder had been read as project code.

## Verification
- **Backend:** 232 tests pass, 5 skipped (pgvector migration tests, CI only). 14 are new.
  - Analytics tests:
    - an empty workspace reports nulls, not zeros
    - support metrics match ticket records, including backlog and categories
    - the rising-category and automation insights carry their evidence
    - date ranges are respected and validated
    - CSAT only from the customer, once, after resolution; agents can't set it; test chats are excluded
    - AI metrics come from executions
    - CSV export is permissioned, audited and formula-safe
    - an evaluation run measures intent at n=111 and is invisible to other workspaces
    - agent metrics
  - Audit tests:
    - search by execution or conversation ID, node, status and date filters; permissions; tenant isolation
    - the 17-point trail, with a timeline sorted by time and no reasoning fields
    - the debug view is restricted
    - the lost-parcel refund trail shows verified entities, tools, the approval by name before/after in order, and the
      sent reply; tool results are redacted without debug
    - the log filters, chain verification, the database refusing UPDATE and DELETE, audited exports, and the manager
      vs owner export permission
- **Frontend:** lint, typecheck, 34 Vitest tests (5 new: formatting with no fake deltas, honest empty tiles and
  estimate labels, daily success-rate derivation, the insights empty state, the inspector's 17 steps and timeline
  without a developer tab), production build.
- **Browser walkthrough of the demo:**
  - Overview: 12 KPIs, 10 charts and 9 evidence-backed insights
  - Analytics AI tab: intent accuracy 77.5 % measured on the test set, cost "Not estimated"
  - Knowledge and Agents tabs
  - Audit Logs: execution inspector with trail, timeline and developer view
  - Audit log: chain verified intact

## Honest limits
- "Resolved by AI" counts conversations that were resolved with AI replies and no agent reply. A conversation is
  marked resolved when an agent or a rule resolves it; the AI doesn't close conversations on its own.
- CSAT is collected in the website widget. Email conversations have no rating step yet.
- Evaluation labels are drafts until a person reviews them (the page says so). Phase 10 grows the set to 200+ cases.
- Analytics are computed on request from the operational tables. That's fine at this scale; very large workspaces
  would want pre-aggregated daily rollups.
