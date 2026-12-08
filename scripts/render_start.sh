#!/bin/sh
# Bind PORT only after required PostgreSQL schema init succeeds.
set -e

PORT="${PORT:-8000}"
WORKERS="${WEB_CONCURRENCY:-2}"
GUNICORN_TIMEOUT="${GUNICORN_TIMEOUT:-180}"

if [ "${SKIP_STARTUP_MIGRATIONS:-0}" != "1" ]; then
  if [ -n "${DATABASE_URL:-}" ] && echo "$DATABASE_URL" | grep -qE '^postgres(ql)?://'; then
    echo "[migrate] foreground schema init starting"
    python3 scripts/render_db_init.py
    # Mark workers so FastAPI startup skips competing create_all bootstrap.
    export POS_SCHEMA_INIT_DONE=1
    echo "[migrate] foreground schema init finished"
  else
    echo "[migrate] non-PostgreSQL or empty DATABASE_URL — skipping cloud schema init"
  fi
else
  echo "[migrate] SKIP_STARTUP_MIGRATIONS=1 — skipped"
fi

if [ "${USE_UVICORN_ONLY:-0}" = "1" ]; then
  echo "[start] uvicorn only (USE_UVICORN_ONLY=1) on 0.0.0.0:${PORT}"
  exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --proxy-headers --forwarded-allow-ips='*'
fi

echo "[start] gunicorn + uvicorn workers=${WORKERS} timeout=${GUNICORN_TIMEOUT}s on 0.0.0.0:${PORT}"
exec gunicorn app.main:app \
  -k uvicorn.workers.UvicornWorker \
  -w "$WORKERS" \
  -b "0.0.0.0:${PORT}" \
  --timeout "$GUNICORN_TIMEOUT" \
  --graceful-timeout 60 \
  --keep-alive 5 \
  --forwarded-allow-ips='*' \
  --access-logfile - \
  --error-logfile -
