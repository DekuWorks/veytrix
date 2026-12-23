#!/bin/sh
set -eu

# A command given to the image runs by itself. Without this, a host that keeps
# the entrypoint for a one-off command would start the API instead.
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

# Compose has no pre-deploy step, so local mode updates its database here.
# The hosted database is updated by the pre-deploy command in .railway/railway.ts.
if [ "${VEYTRIX_ENV:-}" = "local" ]; then
  alembic upgrade head
else
  echo "Alembic upgrade skipped: hosted updates run before the deploy." >&2
fi

# An empty host listens on IPv4 and IPv6. Railway's private network can use either.
# Compose publishes 127.0.0.1 only, and the hosted API has no public URL.
exec uvicorn veytrix_api.main:app --host "" --port "${PORT:-8000}" --no-access-log --no-server-header
