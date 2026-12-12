# Final acceptance criteria: evidence

How each of the 20 criteria in the specification is met. Each one points to the automated test that proves it and a
way to see it yourself. Test files are under `backend/tests/` and `frontend/src/__tests__/`; run everything with
`make test`. The demo workspace is created with `make seed`. Its login is `demo@resolveai.dev` / `ResolveAI-demo-2026`,
or use **Open the demo workspace** on the login page.

| # | Criterion | Automated evidence | See it yourself |
|--:|-----------|--------------------|-----------------|
| 1 | A customer can send a typo-heavy message | `test_ai_graph.py::test_typo_message_clarifies_then_follow_up_resolves_without_new_inquiry`, `test_ai_units.py::test_normalizer_fixes_spec_typos`; scenario `s10` (typo-heavy lost parcel), `s06` (typo in a knowledge question) | Inbox → a conversation → **Test as customer**, type `my ordr nevr arived` |
| 2 | The AI correctly identifies the underlying problem | Understanding evaluation (209 labelled cases): intent top-1 **72.3 %** offline, multi-intent 100 %, `test_ai_units.py::test_heuristic_multi_intent_and_frustration` | Analytics → AI → **Run evaluation**; Audit Logs → any execution → step 4 |
| 3 | The system understands follow-up messages | `test_ai_units.py::test_follow_up_resolution`, `test_ai_graph.py::test_never_asks_again_for_information_already_given`; scenario `s19`; follow-up detection 90 % on the set | Ask "where is my order?" with several orders, then answer "the second one" |
| 4 | The system detects the customer's language | `test_ai_units.py::test_language_detection`, `test_hinglish_is_hindi_and_mixed`, `test_ai_graph.py::test_multilingual_reply_language`; language detection **99.0 %** (209 cases); scenarios `s29`, `s30` | Send a message in Hindi or Spanish; the inbox shows the language and the AI replies in it |
| 5 | The AI retrieves relevant company policies | `test_knowledge.py::test_upload_index_and_hybrid_search`, `test_ai_resolution.py::test_knowledge_answer_cites_sources_and_unknowns_are_handed_off`; scenarios `s01`–`s07` (retrieval 7/8, groundedness 13/14) | Ask "how long do refunds take?"; the reply cites "Returns and Refunds Policy › Refund timing" |
| 6 | The AI checks actual order or customer data | `test_tools.py::test_read_tools_are_scoped_to_customer_and_tenant`, `test_ai_graph.py::test_unverified_or_cross_tenant_order_is_never_trusted`; scenarios `s14`, `s16`, `s17` | Audit Logs → an order execution → steps 12–13 show the tool calls and their results |
| 7 | The AI performs permitted business operations | `test_ai_resolution.py::test_return_is_started_autonomously_when_eligible`; scenario `s12` | "I want to return order ORD-… it doesn't fit" on an eligible order → the return is started |
| 8 | Sensitive actions require the correct approval | `test_tools.py::test_refund_requires_approval_by_a_different_authorized_person`, `test_ai_resolution.py::test_lost_parcel_creates_refund_request_and_tells_customer_it_is_under_review`; scenarios `s09`, `s13`; unauthorized-action prevention **10/10** (CI gate: must be 100 %) | Approvals page; a refund waits for a manager and never claims to be issued |
| 9 | The AI can escalate with complete conversation context | `test_conversations.py::test_escalation_creates_escalated_ticket_with_context`, `test_ai_resolution.py::test_delivered_but_not_received_is_handed_off_with_facts`; scenarios `s08`, `s15`, `s22`, `s24` (escalation 5/5) | An escalated conversation shows the hand-off summary: request, facts found, actions taken |
| 10 | Human agents can take over conversations | `test_conversations.py::test_agent_reply_in_ai_mode_is_human_takeover`, `test_ai_graph.py::test_human_mode_annotates_only` | Reply in an AI-mode conversation, or switch the mode to Human |
| 11 | AI-generated responses are evaluated | `test_quality.py::test_every_ai_reply_is_scored_on_nine_dimensions_and_stored`, `test_held_drafts_are_scored_and_stored_unsent` | AI Quality page; Audit Logs → step 16 |
| 12 | Knowledge gaps are identified | `test_gaps.py::test_unanswered_questions_become_one_gap_across_conversations`, `test_draft_review_publish_workflow_never_publishes_placeholders` | Knowledge Base → Gaps (the demo has gaps such as "gift cards expire") |
| 13 | SLA deadlines are monitored | `test_sla.py::test_due_dates_risk_alerts_breach_and_no_duplicate_alerts`, `test_waiting_on_customer_pauses_and_a_reply_resumes`, `test_business_minutes_skip_nights_weekends_and_holidays` | SLA Management → Monitor; a ticket's SLA card |
| 14 | Businesses can install the website chat widget | `test_widget.py` (15 tests: origin allowlist, sessions, attachments, signed identity, escalation, stream filtering, CORS) | Integrations → Website widget → copy the snippet; the live preview runs the real widget |
| 15 | Analytics reflect real system events | `test_analytics.py` (support metrics match ticket records, AI metrics from executions, empty workspace reports nulls, CSAT only from customers, test chats excluded) | Overview and Analytics; every tile shows its sample size and empty states say "no data" |
| 16 | Developers can inspect execution audit trails | `test_audit_trail.py` (17-point trail, timeline of stored records, restricted debug view, hash-chain verification, append-only log) | Audit Logs → AI decisions → any execution → Decision trail / Timeline / Developer |
| 17 | Tenant data remains isolated | `test_tenancy.py`, `test_security.py::test_cross_tenant_access_is_refused_for_every_resource_type`, `::test_every_private_route_requires_authentication`, per-feature isolation tests | Create a second workspace: nothing from the first is visible or reachable |
| 18 | Automated tests cover core workflows | **257 backend tests** (5 more run only in CI: migrations against real PostgreSQL + pgvector), **34 frontend tests**, the 31-scenario end-to-end evaluation; CI runs all of them plus lint, type checks, dependency audits and the production build | GitHub → Actions → CI |
| 19 | The application runs locally through documented instructions | README "Quick start" (Docker) and "Local development" | `make up`, then http://localhost:3000 |
| 20 | The application can be deployed to a cloud environment | CI job `deploy-smoke` builds the production images, boots `docker-compose.prod.yml` (Caddy HTTPS, migrations, API, worker, beat, web) and checks it over HTTPS; Render blueprint `render.yaml` | `docs/deployment.md` |

## What isn't claimed

- **Accuracy figures come from labels that haven't been human-reviewed yet** (see `eval/README.md`). Review them
  with `make review who="…"` before quoting numbers.
- **The figures above are for the offline rules engine.** With a Gemini key, re-run `PROVIDER=gemini make eval` and
  the scenario suite; scores aren't comparable across providers.
- **Shopify, HubSpot and SMTP are tested against recorded API behaviour** (mocked HTTP). They haven't been run
  against your live accounts yet; that happens when you add the keys (see `docs/going-live.md`).
- **Cloud deployment is verified by booting the production stack in CI.** The Render blueprint is a template that
  hasn't been deployed from this session.
