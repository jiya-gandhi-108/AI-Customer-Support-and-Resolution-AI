# Deploying ResolveAI

There are two supported paths. Both use the same images, built from `backend/Dockerfile` and `frontend/Dockerfile`.

| | **A. One server with Docker** (recommended) | **B. Render** (managed) |
|---|---|---|
| What runs | Caddy (HTTPS), PostgreSQL + pgvector, Redis, API, Celery worker, Celery beat, dashboard | API (with AI and background jobs in-process), dashboard, managed Postgres, Key Value |
| Good for | Production, predictable cost, full control | Quick hosted setup, small teams |
| Verified | Every push: CI builds the images and boots this exact stack, then checks it over HTTPS | Template; not yet deployed from this repository |

## A. One server with Docker Compose

**Requirements:** a Linux VM (2 vCPU and 4 GB RAM is comfortable for a small team) with Docker Engine and the Compose
plugin, ports 80 and 443 open, and a DNS `A` record for your domain pointing at the server.

```bash
git clone https://github.com/jiya-gandhi-108/AI-Customer-Support-and-Resolution-AI.git resolveai
cd resolveai
cp .env.production.example .env.production
# Fill in .env.production: DOMAIN, ACME_EMAIL, POSTGRES_PASSWORD, SECRET_KEY, ENCRYPTION_KEY (and GEMINI_API_KEY)
python3 -c "import secrets; print(secrets.token_urlsafe(48))"                                   # SECRET_KEY
python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"         # ENCRYPTION_KEY
make prod-up            # docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```

On the first start, Caddy gets a Let's Encrypt certificate for `DOMAIN`. The `migrate` service applies database
migrations once, and then the API, worker and beat start. Open `https://DOMAIN` and choose **Create a workspace**.

**How traffic flows:** Caddy sends `/api/*` straight to the API (server-sent events aren't buffered) and everything
else to the dashboard. The browser sees one origin, so the sign-in cookie stays first-party and no CORS is needed for
the dashboard. The website widget calls `https://DOMAIN/api/widget/*` from customers' sites, and the API checks those
origins against each workspace's allowlist.

**Updating:**
```bash
git pull && make prod-up
```
Images are rebuilt and migrations run before the new API starts.

**Backups:**
- `make backup` writes a compressed `pg_dump` to `./backups` and keeps the last 14.
- Schedule it with cron, e.g. `15 3 * * * cd /srv/resolveai && ./deploy/backup.sh`.
- Uploaded files (knowledge documents, widget attachments) live in the `storage` volume. Include it in your VM or
  volume snapshots.
- The restore command is at the bottom of `deploy/backup.sh`.

**Operations:**
- **Health:** `GET /api/health/live` is a liveness check. `GET /api/health/ready` checks the database, pgvector,
  migrations and Redis, and returns 503 when something's wrong.
- **Logs:** `make prod-logs`. Logs are JSON, one line per request, AI node, AI execution and tool call, with workspace,
  conversation and execution IDs.
- **Tracing:** set `OTEL_EXPORTER_OTLP_ENDPOINT` to send OpenTelemetry traces to a collector.
- **Scaling:**
  - raise `WEB_CONCURRENCY` (API processes) and `WORKER_CONCURRENCY` (AI and background jobs)
  - run a single `beat`
  - move PostgreSQL to a managed service by changing `DATABASE_URL`
- **API documentation:** `https://DOMAIN/api/docs` (OpenAPI).

## B. Render

1. In Render: **New → Blueprint** and select this repository. `render.yaml` creates the database, Key Value, the API
   (with a 5 GB disk for uploads) and the dashboard.
2. When prompted, set:
   - `ENCRYPTION_KEY` (a Fernet key, as above)
   - `APP_BASE_URL` and `CORS_ORIGINS`: the dashboard's URL, e.g. `https://resolveai-web.onrender.com`
   - optionally `GEMINI_API_KEY`
3. Migrations run as the API's pre-deploy command.

**Trade-off:** Render services don't share a disk, so this layout runs AI executions and the SLA sweep inside the
API service (`AI_EXECUTION_MODE=inline`, one process). For more throughput, use path A, or move uploads to shared
object storage and add a worker.

**pgvector:** Render Postgres supports the `vector` extension. The first migration enables it, and
`/api/health/ready` reports its version.

## Production checklist

- [ ] `ENVIRONMENT=production`. The API refuses to start with a weak `SECRET_KEY` or without `ENCRYPTION_KEY`.
- [ ] `DEMO_MODE=false`, unless this is a public demo instance.
- [ ] HTTPS only. Caddy redirects HTTP, and HSTS is sent.
- [ ] Back up the database and `storage` daily, and test a restore.
- [ ] Set `LLM_PRICE_INPUT_PER_M` / `LLM_PRICE_OUTPUT_PER_M` so Analytics can estimate AI cost.
- [ ] Add your website's origin to **Integrations → Website widget → Allowed websites**, then turn off test mode.
- [ ] Review the evaluation labels and run `PROVIDER=gemini make eval` with your production provider
      (`eval/README.md`).
