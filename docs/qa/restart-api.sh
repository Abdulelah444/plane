#!/usr/bin/env bash
# Restart the API dev server: kill the process on :$PLAPP_API_PORT (default 8012)
# and start a fresh one. Used by the leave-and-return Playwright spec to prove a
# run survives an API restart (the generation runs in the Celery worker, not the
# API process).
set -euo pipefail

PORT="${PLAPP_API_PORT:-8012}"

# The repo root: this script lives in docs/qa/, so two levels up.
cd "$(dirname "$0")/../.."
cd apps/api

# Kill whatever is listening on :$PORT (the API), not by a command-line pattern
# that would also match the test's own process.
PID=$(ss -tlnp 2>/dev/null | grep ":$PORT " | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2 || true)
if [ -n "${PID:-}" ]; then
  kill "$PID" 2>/dev/null || true
  sleep 1
fi

set -a
# shellcheck disable=SC1091
. ./.env
set +a

setsid nohup uv run python manage.py runserver 127.0.0.1:"$PORT" --noreload > "/tmp/opencode/tg4-lead-api-$PORT.log" 2>&1 &
disown
