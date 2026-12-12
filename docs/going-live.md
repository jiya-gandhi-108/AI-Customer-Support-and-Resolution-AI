# Going live: adding your API keys

ResolveAI works fully offline, using a rules engine, hash embeddings and mock commerce data, so you can try
everything before adding any key. Each key below switches one part to the real service. **Keys go in the
environment file (`.env` locally, `.env.production` on a server) or in the app's encrypted integration settings.
They never go in the code or the browser.**

## 1. Google Gemini (the AI)

1. Create a key at https://aistudio.google.com/apikey.
2. In the environment file, set:
   ```
   LLM_PROVIDER=gemini
   GEMINI_API_KEY=your-key
   # optional, for cost estimates in Analytics (USD per 1M tokens, from Google's current price list):
   LLM_PRICE_INPUT_PER_M=
   LLM_PRICE_OUTPUT_PER_M=
   ```
3. Restart: `make up` locally, or `make prod-up` on a server.
4. Check that it worked:
   - **AI Agents** shows the provider as Gemini.
   - A new conversation's **Audit Logs → Developer** tab shows `gemini` and token counts.
5. **Knowledge Base → Rebuild search index.** Documents indexed offline used the hash embedder; rebuilding re-embeds
   them with Gemini embeddings so semantic search works. It runs in the background.
6. **Measure it:**
   - **Analytics → AI → Run evaluation** (209 cases with Gemini; costs a small amount of tokens)
   - `PROVIDER=gemini make eval`
   - `make eval-scenarios`

   Compare with the offline baseline in `eval/README.md`, then set the intent threshold the report recommends in
   **AI Agents → Thresholds**.

If Gemini is unreachable or returns an error, each step falls back to the rules engine. The fallback is recorded on
the execution (**Developer → Fallback**), so outages never stop replies.

## 2. Shopify

1. In Shopify admin: **Settings → Apps and sales channels → Develop apps → Create an app**.
2. Give it the Admin API scopes `read_customers` and `read_orders`, install it, and copy the **Admin API access
   token** (it starts with `shpat_`).
3. In ResolveAI: **Integrations → Shopify → Connect**. Enter your `your-store.myshopify.com` domain and the token.
   The connection is tested immediately.
4. **Sync now** imports customers and orders. Run it again whenever you want fresh data; it updates existing records
   instead of duplicating them.

## 3. HubSpot

1. In HubSpot: **Settings → Integrations → Private apps → Create**, with the scope `crm.objects.contacts.read`.
2. In ResolveAI: **Integrations → HubSpot → Connect**, paste the token, then **Sync now**.

## 4. Email

**Sending replies:** **Integrations → Email** needs:
- the SMTP host and port (587 for STARTTLS)
- a username and password (for Gmail or Google Workspace, use an app password)
- the From address

Agent and AI replies on email conversations are then sent, and each reply shows "Emailed to customer" or the reason
it wasn't sent.

**Receiving email:** click **Create inbound address** and paste the private URL into your mail provider's inbound
webhook (Postmark, SendGrid Inbound Parse, Mailgun Routes, or a forwarding service).
- Send JSON with `from_email`, `from_name`, `subject`, `text`, `message_id` and `in_reply_to`.
- Include `sender_authenticated` from the provider's SPF/DKIM verdict, so spoofed senders are kept apart.

## 5. Your own order system (REST)

**Integrations → REST API** needs:
- the base URL of an API that follows the contract in `backend/app/tools/commerce/rest.py` (order lookup, refund
  and return endpoints)
- an API key

Private network addresses are blocked unless `ALLOW_PRIVATE_INTEGRATION_HOSTS=true`.

## 6. The website widget

1. **Integrations → Website widget:** set the branding and the allowed websites (`https://www.yourstore.com`), then
   save.
2. Paste the snippet before `</body>` on your site.
3. Chat from your site. It appears in the inbox as a **Test** conversation while test mode is on.
4. Turn off test mode. Optionally set up **Signed-in visitors** (identity secret) so logged-in customers are linked
   to their records.

## After adding keys

- Re-run `make test` and the evaluation. Results are recorded, so you can compare before and after.
- Review the evaluation labels (`make review who="…"`) so the accuracy figures rest on human-checked ground truth.
