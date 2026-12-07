# Phase 4: Knowledge base, RAG, tool registry and commerce adapters

## Delivered
- **Knowledge base** (`app/knowledge/`, `/api/knowledge/*`)
  - upload PDF, DOCX, TXT, CSV, Markdown or HTML (15 MB limit), or write a FAQ as Q/A pairs
  - parsing, heading-aware chunking (FAQ pairs stay whole), embeddings, Postgres full-text vectors
  - versions: a new upload deactivates the previous version; activate/deactivate, re-index, delete per version
  - processing runs after commit (in-process or Celery); status uploaded → processing → indexed | failed, with the error
  - retrieval counts per document; stats endpoint; tenant-scoped everywhere
- **Hybrid retrieval** (`app/knowledge/retrieval.py`): pgvector cosine + `ts_rank_cd` + term coverage.
  Relevance needs both a minimum fused score and a minimum share of the question's terms, unless the semantic match
  alone is strong. Without a Gemini key, embeddings use an offline hashing model; the UI says so.
- **Tool registry** (`app/tools/`): 21 tools, including order lookup, tracking, delivery status, refund eligibility,
  refund request, return initiation, subscription lookup/cancel and customer notes.
  - typed arguments, read vs write, a permission per tool, an AI allow-list
  - the AI may only act on entities verified for the current customer
  - idempotency keys on every write
  - refunds always go through an approval request (`approvals:decide_financial`); returns run when the policy allows
  - deterministic refund and return eligibility (`app/tools/policy.py`)
  - commerce adapters: `mock` (backed by the workspace DB) and `rest` (documented sandbox, `docs/commerce-sandbox.md`)
- **Graph nodes now live:** knowledge_retriever, action_planner, policy_validator, tool_executor, human_approval.
  Copilot and Human modes only *suggest* write actions.
- **Grounded replies:** identifiers and amounts must appear in tool facts or sources; claims of actions need a
  succeeded tool; only sources the reply actually uses are cited.
- **Approvals API:** `GET /api/approvals`, `POST /api/approvals/{id}/approve|reject`. The approver needs the
  request's permission, cannot approve their own request, and must give a note to reject. Approving runs the tool.
- **UI**
  - **Knowledge Base page:** stats, filters, documents table, upload dialog (drag and drop), FAQ dialog, document
    dialog (status, chunks, versions, re-index, activate, delete), and a retrieval playground with every score shown
  - **Inbox:** knowledge citations and tool chips under AI replies; an approval card above the composer with
    approve/reject
  - **AI Agents:** tool registry (read-only vs changes data, AI allowed, approval)

## Verification
- Backend: 156 tests pass, 5 skipped (pgvector migration tests that only run in CI). New coverage includes:
  - parsing all formats, chunking, versioning, tenant isolation, upload limits, permissions
  - hybrid search ranking, the relevance rule, the playground
  - every tool's validation, permission and scoping; idempotency; approval self-approval and reject-note rules
  - end to end: lost parcel → refund approval and an "under review" reply; delivered-not-received → hand-off;
    ineligible refund explained; return started; duplicate charge → approval; Copilot never executes;
    knowledge answer with citation; unknown question → hand-off; another customer's order → no tool call
  - regressions found in the browser check: a plain question ("do gift cards expire?") reaches retrieval instead of a
    clarification; sharing one word with a FAQ ("gift" wrapping) no longer counts as an answer; sibling sections of
    a cited document are not all cited
- Frontend: lint, typecheck, 15 Vitest tests (3 new for the Knowledge Base page), production build.
- Browser walkthrough on the demo workspace: upload/FAQ/playground/document dialog, a FAQ answer with its citation,
  a lost parcel creating an approval that was approved from the inbox, and the tool registry.
- Heuristic understanding eval unchanged: intent top-1 0.775 (n=111).

## Honest limits
- Without `GEMINI_API_KEY`, embeddings are lexical (hashing) and replies are templates that quote the source in
  English. Semantic retrieval and natural replies need the key; re-index after adding it.
- The approval card lives in the conversation for now. A workspace-wide approvals queue arrives in Phase 5.
- The customer isn't told automatically when an approval is decided yet (Phase 5).
