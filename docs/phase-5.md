# Phase 5: Human approvals, Copilot and response quality evaluation

## Delivered
- **Response quality engine** (`app/ai/evaluation.py`): the nine spec dimensions, each with a score, pass/fail,
  and evidence; failed checks; suggested improvements; timestamp; evaluator version.
  - **Relevance:** the reply asks the question, explains the hand-off, or covers the customer's key terms or main intent.
  - **Accuracy:** every order number, amount and transaction ID is found in verified data or sources. Critical.
  - **Groundedness:** the share of the answer's content words that come from facts or sources.
  - **Completeness:** each confident intent is addressed. One clarifying question at a time is allowed.
  - **Clarity:** length, sentence length, one question when clarifying.
  - **Tone:** no dismissive phrasing or shouting, and the frustration is acknowledged when the customer is upset.
  - **Policy compliance:** no internal leakage or placeholders, no asking for passwords, codes or card numbers
    (critical), no over-promising.
  - **Action correctness:** no claim of an action that didn't run (critical), and pending approvals are disclosed.
  - **Language consistency:** the reply is in the customer's language.
  - **Optional LLM judge** (Gemini, schema-constrained) for relevance, completeness, clarity and tone. It can only
    lower scores and never overrides a rule. Without a key, scoring is rule-based and labelled as such.
- **Outcomes:** pass, review or block, with per-workspace `pass_min`, `review_min`, *hold* or *send and flag* for
  review, and the judge on or off (`PUT /api/ai/settings`, `quality:manage`). Critical failures always block.
- **Stored and comparable:** every draft (sent, held, Copilot suggestion, post-approval update) is saved in
  `response_quality_scores`. `/api/quality/scores`, `/summary` (daily averages, dimension averages, outcome mix,
  top issues), `/calibration`.
- **Calibration:** managers label what the outcome *should* have been. Reports agreement, a confusion matrix, the
  number of "AI passed, a person would block" cases, and a threshold suggestion only once ≥ 20 labels exist.
- **Approvals:** a workspace queue at `/approvals` (pending, approved, rejected), live notifications in the top
  bar, and the in-conversation card.
  - Approve runs the action in the approver's context. The customer then gets an update built only from the
    executed result, through the quality gate. If the gate holds it, a note is left for an agent instead.
  - Reject sends nothing to the customer. The conversation returns to the agents' queue in Human mode, with the
    reviewer's reason as a note.
  - Self-approval stays forbidden, and rejecting needs a reason.
- **Copilot** (a Customer | Copilot tab in the inbox, or a dialog on narrower screens):
  - conversation summary
  - editable suggested reply, or the held AI draft, with its quality outcome
  - missing information, including unverified identifiers
  - recommended resolution with verified facts and next steps
  - suggested write actions: "Request approval" or "Run" through the same tool registry
  - relevant articles, with "Quote in reply"
  - editable internal note draft, with "Save as note"
  - "Check draft" in the composer runs the agent's own text through the policy checks and shows the evidence;
    it's advice, not a block
- **Replies acknowledge frustration** when the customer is upset, both in the Gemini prompt and in the offline templates.

## Verification
- Backend: 167 tests pass, 5 skipped (pgvector migration tests, CI only). New tests cover:
  - every dimension and the critical vetoes
  - thresholds and the hold vs send-and-flag behaviour
  - the judge only lowering scores
  - calibration maths, and labels with their permissions and tenant isolation
  - honest empty summaries
  - approve → refund executed → customer update → ticket moves on
  - reject → nothing sent, back to an agent with the reason
  - the Copilot view: suggested-only actions, articles, missing info, the note draft, tenant isolation
  - draft checks catching an invented amount, an unexecuted refund claim, and a request for card details
- Frontend: lint, typecheck, 19 Vitest tests (4 new), production build.
- Browser walkthrough on the demo workspace:
  - a frustrated lost-parcel message gets an apologetic reply and an approval request
  - the bell shows it; approving from `/approvals` refunds the order, and the customer gets the update
  - Copilot shows the summary, a 100-score suggestion, a suggested refund to request, and an article
  - "Check draft" flags a made-up amount, an unexecuted claim and a card-number request
  - the AI Quality page and evaluation dialog show the scores, charts and label buttons
- Heuristic understanding eval unchanged (intent top-1 0.775). Added rule: "my parcel is lost".

## Honest limits
- With no Gemini key, the soft dimensions (relevance, completeness, clarity, tone) are rule-based approximations.
  Treat their scores as indicators until calibrated against your labels.
- The demo workspace starts with no quality history; numbers appear as the AI drafts replies.
