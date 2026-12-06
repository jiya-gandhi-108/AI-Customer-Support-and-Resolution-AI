# Phase 3: AI understanding, LangGraph and conversation memory

## Delivered
- **Structured understanding** (`app/ai/schemas.py`): multi-label intents over the 19 spec categories,
  entities (order, transaction and subscription IDs, email, amount, date, product, customer reference),
  requested resolution, sentiment (4 levels), urgency (4 levels), follow-up flag, wants-human and an agent summary.
  Original text is never changed. `messages.normalized_text`, `language` and `ai_annotations` store the interpretation.
- **Deterministic layer**
  - normalizer: typo lexicon plus fuzzy vocabulary, repeated characters and words, identifiers protected
  - prompt-injection scan
  - language detection by script and stopwords, including Hinglish and mixed-language flags
  - regex entity extraction with canonical forms
  - verification of IDs against this workspace and this customer: cross-tenant and hallucinated IDs never verify
- **Follow-ups:** "yes", "that one", "the second one", "2", "ORD-…", "the last one", "same issue", "I already sent
  it" resolve against the pending question and entity memory, and continue the earlier intent.
- **Ambiguity policy:** one clarification at a time. It offers the customer's real recent orders, or confirms the only
  one; it never asks again for verified info; unverified IDs prompt a re-check; repeated failure hands off.
  Thresholds are per-workspace settings, to be calibrated with the eval runner.
- **LangGraph** (`app/ai/graph.py`): the 16 spec nodes with conditional routing; every node is traced; node errors
  hand off safely. Retrieval, tools and approval nodes record `skipped` until Phases 4–5.
- **Providers:** Gemini (schema-constrained JSON, retry), plus a deterministic fallback with recorded fallback reason.
- **Mode behaviour:** AI replies (or hands off with a summary, ticket and note); Copilot suggests, and the agent uses
  or dismisses; Human annotates only.
- **Deterministic reply checks:** no claims of actions that never ran, no internal leakage or placeholders,
  correct language, one question. Critical failures block the reply.
- **Runtime:** starts after commit (in-process or Celery), uses a per-conversation Redis lock and short
  transactions, and records executions, traces and a hash-chained audit entry.
- **APIs:** `POST /conversations/{id}/ai/run`, `GET /conversations/{id}/executions`, `GET /ai/executions[/{id}]`
  (debug detail needs `audit:debug`), `GET/PUT /ai/settings`.
- **UI**
  - under customer messages: interpretation, intent and entity chips (verified ✓ or unverified), follow-up
    and injection badges
  - "AI trace" and "Why this reply?" open the execution timeline
  - in conversations: hand-off summary card, Copilot suggestion panel, "Suggest reply", an "AI is reading…"
    indicator, and a note while waiting on a customer answer
  - the **AI Agents** page shows model status, thresholds, the pipeline map and the run history
- **Evaluation:** `eval/datasets/understanding_v1.jsonl` (120 cases, 12 categories, 7 languages) and
  `eval/run_understanding.py` (metrics, per-language and per-category accuracy, failures, threshold calibration).

## Verification
- Backend: 117 tests pass, 5 skipped (the pgvector migration tests that only run in CI). The 47 new tests cover:
  - every spec typo example and identifier protection
  - 7-language and Hinglish detection, entity extraction, follow-up resolution, injection, reply checks
  - end to end through the API:
    - clarify, then a follow-up that keeps the intent and verifies the order, then hand-off with a summary and ticket
    - no re-asking, cross-tenant IDs, human requests, Copilot that never sends, Human mode that only annotates
    - injection that is flagged but not obeyed, repeated clarification that escalates, LLM-hallucinated IDs
      that stay unverified
    - a provider outage that falls back and is recorded, trace visibility by role, settings permissions,
      a Spanish reply
- Frontend: lint, typecheck, 12 tests and a build all pass. Browser walkthrough on demo data: AI clarification
  with real order options, a "the second one" follow-up, then hand-off; the trace drawer; a Copilot suggestion;
  the AI Agents page.
- Bugs found and fixed during verification:
  - SSE was gzip-buffered by the Next.js proxy, so live AI updates stalled. Now `Cache-Control: no-transform`.
  - The rule provider treated every 4-letter word as shouting (false "highly frustrated").
  - Seeded messages could carry future timestamps.
  - Hand-off summaries could read "needs clarification" after a follow-up.

## Honest limits
- No Gemini accuracy numbers yet; they need your API key (`eval/run_understanding.py --provider gemini`).
- Eval labels are drafts (0/120 human-reviewed). The rule baseline was tuned alongside the dataset and is optimistic.
- In AI mode, every understood request currently ends in a hand-off, because answers need the knowledge base
  and actions need tools (Phase 4). That is deliberate: the system never pretends to resolve.
- Language support is detect-and-reply. Full multilingual configuration, translated summaries and
  per-language evaluation dashboards come in Phase 6.
