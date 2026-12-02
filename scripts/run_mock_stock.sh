#!/usr/bin/env bash
# File: scripts/run_mock_stock.sh
# Starts the data pack's mock stock API. Defaults: port 8080, 10% failures (503), 150 ms latency.
# Override with PORT, MOCK_FAILURE_RATE and MOCK_LATENCY_MS, e.g. MOCK_FAILURE_RATE=0 for development.
set -euo pipefail
cd "$(dirname "$0")/.."
export PORT="${PORT:-8080}"
echo "[scripts/run_mock_stock.sh] starting mock stock API on port ${PORT} (failure rate ${MOCK_FAILURE_RATE:-0.1})"
exec python3.12 data-pack_platform/mock_stock_api.py
