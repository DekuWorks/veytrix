#!/bin/sh
set -eu

# Alembic runs only for the local paper posture. The application also refuses
# to boot when live broker mode is set or the environment is not local.
if [ "${VEYTRIX_ENV:-}" = "local" ]; then
  alembic upgrade head
else
  echo "Alembic upgrade skipped: VEYTRIX_ENV is not local." >&2
fi

# An empty host listens on IPv4 and IPv6. Railway's private network can use either.
# Compose publishes 127.0.0.1 only, and the hosted API has no public URL.
exec uvicorn veytrix_api.main:app --host "" --port "${PORT:-8000}" --no-access-log --no-server-header
