# Phase 7: SLA management and automation

## Delivered
### SLA management
- **Configuration** (SLA Management → Policies, `sla:manage`):
  - first-response and resolution targets per priority
  - time zone, working hours per weekday, holidays, or 24/7
  - at-risk threshold
  - escalation rules ("when at risk / breached and priority ≥ X → notify managers / notify assignee / reassign to
    the least-loaded agent / raise priority / mark escalated")
  - category-specific policies
  - Validation covers time zones, all four priorities, resolution ≥ first response, and HH:MM ranges. Saving
    recalculates open tickets' deadlines (migration `0005`).
- **Business-time clocks.** Due dates count working minutes only. Waiting for the customer pauses the clock; when
  they reply, the ticket goes back to open, the clock resumes and the deadline moves by the paused time. Resolving
  records met or breached.
- **Monitoring.** Each ticket shows:
  - its policy, first-response and resolution targets, elapsed and remaining time
  - status: on track, at risk, breached, paused or met
  - breach risk with every contributing factor and its weight
  - escalation status and SLA history
- **Risk is rule-based and explained.** Time used, priority, unassigned, agent load vs capacity, queue length, the
  historical median for the same category (only with ≥ 5 resolved examples, and the sample size is shown),
  reopens, customer sentiment, escalation. There's no ML model; the UI says so.
- **Sweep** every 60 seconds: in-process in single-process mode, or a Celery beat task.
  - Alerts fire on transitions only: the assignee hears about at-risk and breached tickets, managers about critical ones.
  - Escalation rules run, events are recorded, and `sla.at_risk` / `sla.breached` automation triggers fire.
  - "Check now" runs it on demand.
- **Workload.** Open tickets per person against capacity (workspace setting), at-risk and breached counts, an
  overloaded flag (over capacity, or 1.5× the team average), and concrete "move ticket #X from A to B"
  suggestions with a Reassign button.
- **Compliance analytics.**
  - Resolution and first-response compliance
  - Daily trend, breaches by priority, compliance by category
  - Open breaches, at-risk alerts and escalations
  - All computed from recorded outcomes; empty periods say so.
- **Notifications.** The bell now combines pending approvals with SLA and automation notifications: unread
  markers, mark read and mark all read. Each person sees only their own.

### Automation rules
- **Structured builder:**
  - **When:** ticket created, status changed, priority changed, customer message, escalation, SLA at risk, SLA breached.
  - **If:** all or any of up to 20 conditions on 17 whitelisted fields, with type-appropriate operators.
  - **Then:** up to 10 actions: assign to a teammate or the least-loaded agent, set priority, set category,
    classify from the AI intent, add tag, escalate, notify, add internal note, recommend knowledge articles, send
    a follow-up.
- **No code, ever.** Unknown triggers, fields, operators, values, actions or placeholders are rejected.
  Placeholders are a fixed list.
- **Templates** cover the spec's examples: escalate critical complaints, assign delivery tickets, rescue unassigned
  at-risk tickets, detect repeated unresolved issues, classify tickets, recommend articles, follow up when waiting
  on the customer.
- **Dry run** against any ticket shows each condition's result and what would run, without changing anything.
- **History.** Every matched run is stored with condition explanations, per-action results (including skips such
  as "nobody to notify"), status and duration. Rules show run counts and failures from the last 7 days.
- **Safety.**
  - Each rule runs in a savepoint, so a failure is recorded and never breaks the request.
  - Actions don't re-trigger rules.
  - Customer follow-ups go through the same critical policy checks as AI replies.
  - Every change is audited.
- **Demo workspace.** Four templates are enabled, and a real SLA sweep runs at seed time, so statuses and risk are computed.

## Verification
- Backend: 195 tests pass, 5 skipped (pgvector migration tests, CI only). New tests cover:
  - business-time maths across weekends, holidays and time zones
  - at-risk → breached with explained factors, alerts to the assignee and managers, escalation, and no duplicate
    alerts on re-sweep
  - pause/resume moving the deadline by the paused hour, then "met"
  - policy validation, category policies, deletion rules and permissions
  - workload overload and suggestions
  - the history factor (n=6) and compliance analytics
  - private notifications
  - rule validation, including code-injection attempts
  - assignment and tagging, disabled rules, escalate/notify/note with placeholders, dry run
  - a failing rule recorded without breaking the request
  - a policy-checked follow-up (and a blocked one)
  - the catalogue
  - an SLA-triggered rescue of an unassigned ticket
- Frontend: lint, typecheck, 25 Vitest tests (3 new), production build.
- Browser walkthrough of the demo:
  - monitor with 4 at-risk and 12 breached tickets and their reasons
  - workload with an overloaded agent and reassignment suggestions
  - compliance (89% resolution, 90% first response)
  - policy editor
  - ticket SLA card
  - automation rules, templates, dry run and history
  - notifications

## Honest limits
- Risk weights are hand-set starting points, not learned. The historical baseline needs at least 5 resolved tickets
  in the same category.
- The in-process sweeper suits single-process deployments. With several API replicas, use Celery beat (as in
  `docker-compose.yml`) so the sweep runs once.
