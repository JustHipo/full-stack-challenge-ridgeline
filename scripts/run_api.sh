#!/usr/bin/env bash
# File: scripts/run_api.sh
# Starts the FastAPI service with Uvicorn. Defaults: port 8000, stock API at http://localhost:8080.
# Loads .env when present. Swagger UI: http://localhost:${API_PORT}/docs
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
API_PORT="${API_PORT:-8000}"
echo "[scripts/run_api.sh] starting API on port ${API_PORT}"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${API_PORT}"
