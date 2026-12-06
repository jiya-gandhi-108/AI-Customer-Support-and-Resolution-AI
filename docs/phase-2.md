# Phase 2: Auth, tenants, customers, tickets and conversations

## Delivered
**Backend**
- Accounts: Argon2 hashing, generic login errors with timing equalization, Redis rate limits (login per
  IP and per email, register, refresh, invite), and rotating refresh sessions with reuse detection (migration `0002`).
- Tenancy: every tenant route resolves `TenantContext` from a membership-checked `X-Workspace-Id`.
  Cross-tenant IDs return 404. Assignees must be active, non-viewer members of the same workspace.
- RBAC: 5 system roles mapped to `resource:action` permissions. Members can't grant a role above their own,
  only owners can grant owner, and the last owner is protected.
- Workspaces: creating one seeds 7 languages (Arabic marked RTL), a widget config and a default SLA policy.
  Languages can be toggled and a default set.
- Team: invitation links (7-day expiry, rotated on re-invite), accept flow for new or existing accounts,
  role and status changes, removal.
- Customers: search, filters, sort, pagination, stats (open/total tickets, orders, lifetime value), orders,
  subscriptions, notes and an activity timeline built from real records.
- Tickets: per-workspace numbering (#1001…), a status state machine (resolved/closed only reopen), an event
  for every change, SLA due dates from the default policy, filters/sort/pagination, atomic bulk updates,
  duplicate detection (transparent string similarity within the same customer), merging, notes, CSV export.
- Conversations: 9 inbox folders + 8 filters, idempotent agent replies (`client_message_id`), edits that keep
  `original_text`, human takeover when an agent replies in AI mode, escalation (raises priority, switches to
  human, creates or escalates the linked ticket, adds a note), typing indicators, read state, and a clearly
  labelled "test as customer" channel.
- Real time: Redis pub/sub → SSE, with events delivered after commit. Audit: hash-chained, append-only.
- Demo seed: reproducible, every record flagged `is_demo`.

**Frontend**
- Sign in (including one-click demo), registration with field errors, invitation acceptance.
- Auth provider: in-memory access token, silent refresh, retry once on 401, workspace switching
  and creation.
- Inbox: three columns (folders + filters + list | conversation | customer context), AI/Copilot/Human
  switch, assignment, priority/status, escalate, resolve/reopen, internal notes, message editing,
  live updates, typing indicator, RTL-aware text.
- Tickets: filterable, sortable, paginated table with URL state, bulk assign/status/priority, CSV export,
  new-ticket dialog. Detail page with editable fields, tags, activity + notes timeline, duplicates and merge.
- Customers: list and profile (orders, subscriptions, tickets, notes, activity, edit).
- Team: members with workload, invitations with copyable link, role changes, deactivate/remove.
- Settings: workspace profile, default handling mode, languages, system status.
- Overview: a live queue snapshot from real counts. The full analytics dashboard is Phase 9.

## Verification
- Backend: 69 tests pass. They cover auth, refresh rotation and reuse, rate limits, invitations and role
  ceilings, tenant isolation (404s, list and search leakage, spoofed workspace headers, cross-tenant
  assignment), viewer and agent restrictions, the ticket state machine, numbering, filters/sort/pagination,
  atomic bulk updates, duplicates and merge, CSV, messaging, edits, folders, takeover, escalation, the audit
  chain, event-after-commit ordering, and seed shape. Five migration tests need pgvector and run in CI.
- Frontend: lint, typecheck, 10 unit/component tests and a production build all pass.
- Browser walkthrough on a production build:
  - demo login, inbox reply delivered live to a second tab, filters, ticket and customer pages
  - registration with password validation, customer → ticket, invite → accept as a new agent
  - the agent can't invite; sign-out; protected-route redirect; mobile conversation view

## Known limits
- Invitation emails need the email integration (Phase 8). Until then the inviter copies the link.
- SLA due dates use wall-clock time. Business hours, holidays and pausing come with the SLA engine (Phase 7).
- File attachments are stored in the schema, but the upload UI arrives with document handling (Phase 4).
- Re-seeding archives the previous demo workspace rather than deleting it, because audit rows are append-only.
