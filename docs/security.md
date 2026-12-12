# Security

How ResolveAI protects tenants, customers and businesses, and how each control is tested. Tests named here are in
`backend/tests/`.

## Identity and sessions
- **Passwords** are hashed with Argon2.
- **Sign-in tokens:**
  - Access tokens are short-lived JWTs (HS256, required `exp`, `sub`, `sid` and `type` claims).
  - Refresh tokens are opaque, stored as SHA-256 hashes, rotated on use, and kept in an httpOnly, SameSite=Lax cookie
    that's Secure in production.
  - Logging out revokes the session.
- **Tests** (`test_security.py`): forged signature, `alg: none`, expired tokens, refresh tokens used as access
  tokens, truncated tokens and logout are all rejected.
- **Brute force:** sign-in is rate-limited per IP and per email, and the lockout applies even to the correct password
  during the window (`test_login_brute_force_is_rate_limited`). Sign-up and invite acceptance are rate-limited too.
- **Production refuses to start** with a default or short `SECRET_KEY`, or without `ENCRYPTION_KEY`
  (`test_production_refuses_weak_or_missing_keys`).

## Authorization and tenancy
- **Every request runs in one workspace.**
  - It's selected by `X-Workspace-Id` and checked against the user's active membership.
  - Every query filters by `organization_id`.
  - Records from another workspace answer 404, so their existence isn't confirmed.
- **Roles:** Owner, Administrator, Support Manager, Support Agent and Viewer, enforced by permission strings on
  every route. Nobody can change their own role or modify someone above them, and the last owner can't be removed.
- **Tests:**
  - `test_every_private_route_requires_authentication`: every operation in the OpenAPI schema (over 120) refuses
    anonymous calls.
  - `test_cross_tenant_access_is_refused_for_every_resource_type`: customers, conversations, tickets, knowledge,
    automation rules and AI executions, including search and lists.
  - `test_privilege_escalation_is_blocked`
  - `test_tenancy.py`

## AI safety
- **Customer text is data, never instructions.**
  - Prompt-injection patterns are detected (100 % recall on the evaluation set, no false alarms on 199 normal
    messages, plus held-out phrasings in `test_injection_detector_generalises_beyond_the_dataset`).
  - A flagged message gets a safe reply, or goes to a person if it also contains a request. No tools run
    (`test_ai_never_acts_on_injected_instructions`).
- **Deterministic code decides money, permissions and policy.** Refund eligibility, amounts and windows are
  computed, not generated.
- **State-changing tools** need a verified customer-owned record. Refunds need approval by a different authorized
  person (`test_tools.py`).
- **Copilot mode never executes.** Unauthorized-action prevention is a CI gate at 100 % across 10 end-to-end
  scenarios.
- **The quality engine blocks replies** that claim an action that didn't run, leak internals, contain placeholders or
  ask for secrets (`test_quality.py`).
- **No private reasoning** is requested, stored or shown. Audit trails hold decision summaries, evidence and results.

## Data protection
- **Integration credentials:**
  - encrypted with Fernet (`ENCRYPTION_KEY`)
  - never returned to the browser (only "saved ••••1234")
  - deleted on disconnect
  - `test_secrets_and_password_hashes_never_appear_in_responses` scans API responses, audit log exports included,
    for secrets and password hashes
- **Logs** carry IDs and timings, never message text or tool arguments. Email addresses, phone numbers and card-like
  numbers are redacted.
- **Uploads:**
  - the file type is decided by the bytes (magic numbers), not the name
  - size limits apply
  - files are stored under random IDs
  - widget attachments can only be attached by the session that uploaded them, and are served to agents only through
    an authenticated endpoint with `nosniff` and `no-store`
- **The audit log** is append-only (a database trigger rejects UPDATE and DELETE) and hash-chained. **Verify
  integrity** recomputes the chain (`test_audit_trail.py`).

## Website widget
- **The public key only identifies a workspace.** Every request's origin is checked against the workspace's allowed
  websites, and sessions are bound to their origin.
- **CORS** echoes the origin without credentials.
- **Rate limits** apply per visitor, per IP and per workspace. Admins can block a session.
- **Visitor-typed identity is a claim** and is never merged with an existing customer. Linking a visitor to a
  customer needs an HMAC signature from the business's server.
- **The widget renders text only**, inside a closed Shadow DOM.

## Network
- **SSRF guard:**
  - Integration hosts an admin can type (REST base URL, SMTP host) must resolve to public addresses.
  - Loopback, private, link-local (cloud metadata), CGNAT, multicast and reserved addresses are refused, both when
    saving and at use time.
  - Self-hosted setups can opt in with `ALLOW_PRIVATE_INTEGRATION_HOSTS=true`.
  - `test_integrations_cannot_reach_internal_addresses` covers seven variants.
  - The Shopify domain must be `*.myshopify.com`; the HubSpot host is fixed.
- **Headers:**
  - **API:** `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`,
    `Referrer-Policy`, `Permissions-Policy`, and HSTS in production.
  - **Dashboard:** a same-origin CSP, no framing (except the widget preview, by the dashboard itself), and the same
    other headers.
  - Caddy adds HSTS at the edge.
- **Injection:** all SQL goes through SQLAlchemy with bound parameters; SQL, UNION and stacked payloads are tested
  in search (`test_injection_payloads_are_treated_as_data`). CSV exports never start a cell with a formula character.

## Dependencies
CI runs `pip-audit` and `npm audit --omit=dev --audit-level=high` on every push.

**Known, accepted:** `orjson` 3.13.0 has advisories PYSEC-2026-4403 to 4406, and no fixed release exists yet.
- It's installed as a dependency of LangSmith and FastAPI.
- ResolveAI never parses request bodies with it (Starlette uses the standard `json` module) and doesn't enable
  LangSmith tracing.
- The exception is explicit in CI and should be removed once a fixed version is released.

## Reporting
Please report vulnerabilities privately to the repository owner rather than in a public issue.
