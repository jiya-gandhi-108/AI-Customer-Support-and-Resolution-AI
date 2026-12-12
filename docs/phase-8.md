# Phase 8: Website chat widget and integrations

## Delivered

### Website chat widget
- **Install snippet:** `<script src="https://YOUR-DOMAIN/widget.js" data-workspace="PUBLIC_WORKSPACE_KEY" async></script>`.
  The widget is one vanilla JS file (`frontend/public/widget.js`, about 20 KB, no dependencies). Next.js serves it.
- **Visitor experience:**
  - floating button with an unread badge, and a chat panel
  - title, welcome message, brand colour (text contrast chosen automatically), logo, left or right position
  - full screen on phones
  - AI and agent typing indicators
  - history kept across page loads for 30 days (sliding expiry)
  - attachments (images, PDF, text; 5 MB)
  - language picker with RTL support and UI strings in English, Spanish, French, German and Hindi (the AI answers in the language the visitor writes in)
  - a "Talk to a person" button, with an offline notice and escalation contact outside business hours
  - failed sends can be retried, and the widget reconnects after network drops
- **Isolation:** the widget runs in a closed Shadow DOM and renders every message with `textContent`. Messages
  can't inject HTML or script into the host page, and the host page's CSS can't break the widget.
- **Public API on the page:** `ResolveAI.open()`, `ResolveAI.close()` and `ResolveAI.identify({...})`.

### Widget backend (`/api/widget/*`, public)
- **Endpoints:**
  - `POST /init`: public config plus a session. A new session's token is returned once; only its SHA-256 hash is stored.
  - `POST /messages`, `GET /messages`, `POST /typing`, `POST /attachments`, `POST /identify`, `POST /escalate`
  - `GET /stream`: server-sent events over `fetch`, so the token travels in a header, never in a URL
- **Origin allowlisting:**
  - The server checks every request against the workspace's allowed websites (exact or `https://*.domain`).
  - Sessions are bound to the origin that created them, so a stolen token fails from another site.
  - Browsers leave out `Origin` on same-origin GETs, so the `Referer`'s origin is used for those.
  - The dashboard's own origin is always allowed, as a labelled test session (the preview).
- **Public config** returns branding only. No allowlist, rate limits, handling mode or keys.
- **Abuse protection:**
  - rate limits per visitor (configurable 3–120/min), per IP (3× that) and per workspace (600/min)
  - 30 session starts/min per IP
  - 300 messages per session and 2,000 characters per message
  - client message ids to dedupe retries
  - admins can block a session
- **Attachments:**
  - file type is decided by the bytes (PNG, JPEG, GIF, WebP, PDF, UTF-8 text), not the name or the declared type
  - stored under a random id
  - only the uploading session can attach them
  - agents download them through an authenticated endpoint (`nosniff`, `no-store`); there are no public links
- **Identity:**
  - A name or email a visitor types is kept as an unverified *claim*. It is never used to look up or merge with an
    existing customer, which prevents impersonation.
  - Signed-in users are linked only with `user_id` plus an HMAC-SHA256 `signature`, made on the business's server
    with the identity secret. The secret is encrypted at rest and shown once.
- **Streaming filter:** visitors receive only their own conversation's AI and agent messages, typing events and
  status. Internal notes and other chats never pass. Agents appear by first name only.
- **Escalation:** "Talk to a person" sets human mode and high priority, opens a ticket with SLA targets, adds an
  internal note and fires `conversation.escalated` automations.
- **Workspace settings in the pipeline:**
  - the widget's handling mode (AI, copilot, human) applies to new chats
  - knowledge categories restrict retrieval for widget conversations
  - business hours drive the "a person is available" message
- **Test mode:** test chats are labelled in the inbox and left out of quality, SLA and knowledge-gap analytics.

### Integrations dashboard (Integrations page)
- **Categories:** E-commerce, CRM, Email, Communication, Payments, Knowledge sources.
- **Each integration shows:**
  - status
  - last sync and error message
  - configuration form; secrets show only "saved ••••1234", and leaving the field blank keeps the stored value
  - test connection, sync now, disconnect (deletes the credentials)
  - history of connects, tests, syncs and errors, with counts
- **Credentials** are encrypted with Fernet and are never sent back to the browser.
- **Shopify:**
  - the connection test reads the shop
  - sync imports customers and orders (paginated with the Link header)
  - order status is mapped from financial, fulfilment and shipment state
  - tracking and line items are included
  - shop domains must be `*.myshopify.com`, so requests can't be pointed at arbitrary hosts
- **HubSpot:** a private-app token; sync imports contacts as customers, paginated.
- **Email:**
  - SMTP for sending, with a sign-in test.
  - A private inbound webhook address (shown once) turns incoming emails into conversations. Replies thread by
    `In-Reply-To`, and duplicates are ignored.
  - Agent and AI replies on email conversations are sent after commit (a Celery task in worker mode).
  - Each reply records its delivery state ("Emailed to customer", "Not emailed: email isn't connected", or the
    error), and the inbox shows it.
  - Senders that failed SPF/DKIM (`sender_authenticated: false`) get a separate unverified record and never another
    customer's history.
- **REST commerce:** your own order system behind the documented contract. The base URL and API key are stored
  encrypted, and the AI's order tools call it live.
- **Not built yet:** Stripe, Slack and website crawling are listed as "Not available yet" rather than faked.

### Widget settings (Integrations → Website widget)
- Appearance, behaviour (who answers, languages, knowledge scope, attachments, "Talk to a person", escalation
  contact, business hours), security (allowed websites, rate limit), on/off and test mode.
- A **live preview** that runs the real widget against the real API as a test session, with "Start over".
- The install snippet with copy, step-by-step instructions and the public key (safe to publish).
- Identity secret generate and rotate (shown once), and recent visitor sessions with Open and Block.

### Inbox
- A Test badge on test conversations, and the channel shown in the list.
- Visitor attachments with authenticated download.
- Email delivery status on outgoing replies.

## Verification
- Backend: 218 tests pass, 5 skipped (pgvector migration tests, CI only). 23 are new.
  - Widget tests (15):
    - origin allowlist with wildcards; missing or foreign origins refused
    - Referer fallback
    - public config exposes branding only
    - sessions resume and are bound to their origin; blocked sessions refused
    - a visitor question answered by the AI from knowledge, with dedupe
    - test labelling and knowledge-category scoping
    - validation and rate limiting
    - attachment sniffing (an executable renamed to `.png` is refused); uploads can't be reused across sessions;
      cross-workspace and path-traversal downloads refused
    - claimed emails never merged; a bad signature is refused and a good one links
    - escalation opens a ticket
    - agent replies reach the visitor (first name only) and notes don't; stream filtering
    - CORS preflight
  - Integration tests (8), with a mocked HTTP transport:
    - catalogue and honest availability
    - Shopify bad token, foreign domain, connect, paginated sync, re-sync updates, keep-secret-on-save, disconnect
    - HubSpot paging
    - REST credentials encrypted at rest
    - field validation and permissions
    - inbound email threading and dedupe
    - spoofed-sender isolation
    - outbound delivery states, threading of our sent replies
- Frontend: lint, typecheck, 29 Vitest tests (4 new: origin parsing, settings validation, secrets never shown and
  kept when blank, sync summaries), production build.
- Browser walkthrough of the demo:
  - integrations catalogue and Shopify dialog
  - widget settings with live preview
  - a visitor question answered with a citation
  - "Talk to a person" on a Saturday (offline notice), which opened ticket #1085, auto-assigned by automation
  - the agent's reply arriving live in the widget
  - full-screen mobile layout

## Honest limits
- Shopify and HubSpot sync on demand ("Sync now"). Webhooks and scheduled syncs aren't built yet.
- Inbound email needs your mail provider's inbound webhook. ResolveAI doesn't poll IMAP mailboxes.
- Widget UI strings ship in five languages. Other workspace languages fall back to English UI text; the AI still
  replies in the visitor's language.
- The widget's stream does one small database lookup per workspace event per connected visitor. That's fine for
  typical traffic; very high-traffic sites would want a per-conversation channel.
