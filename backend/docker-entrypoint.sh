#!/bin/sh
# One image, several roles. Migrations run only where asked (the dev stack, or the one-off `migrate` service in
# production), never from every API replica at once.
set -e
case "${1:-api}" in
  migrate)
    exec alembic upgrade head ;;
  api)
    if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then alembic upgrade head; fi
    # Hosts without a shell (e.g. Render free): create the demo workspace once, never reset it on restart.
    if [ "${SEED_DEMO_IF_MISSING:-false}" = "true" ]; then python -m app.seed --if-missing || true; fi
    exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="*" \
      --workers "${WEB_CONCURRENCY:-2}" ;;
  worker)
    exec celery -A app.worker.celery_app worker --loglevel=INFO --concurrency="${WORKER_CONCURRENCY:-2}" ;;
  beat)
    exec celery -A app.worker.celery_app beat --loglevel=INFO --schedule=/tmp/celerybeat-schedule ;;
  seed)
    exec python -m app.seed ;;
  *)
    exec "$@" ;;
esac
