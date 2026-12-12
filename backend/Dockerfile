FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends curl libmagic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN pip install --upgrade pip
# EXTRAS=dev adds the test tools (local compose); production images leave it empty.
ARG EXTRAS=""
COPY . .
# Editable install: the code (and its data files, e.g. evaluation datasets) is used straight from /app.
RUN if [ -n "$EXTRAS" ]; then pip install -e ".[${EXTRAS}]"; else pip install -e .; fi

RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/storage && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s CMD curl -fsS http://localhost:8000/api/health/live || exit 1
ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["api"]
