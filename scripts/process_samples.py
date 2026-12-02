"""File: scripts/process_samples.py

Processes the sample drafts with the service code and writes outputs/routing_results.json
(Deliverable 1), without starting the HTTP server. Needs the stock API running (scripts/run_mock_stock.sh).
Usage: .venv/bin/python scripts/process_samples.py [--fresh]
  --fresh  start from an empty app store (demo only; refused on the real clock)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.logging import traced  # noqa: E402
from app.core.runtime import build_runtime  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.db.app_store import Base  # noqa: E402
from app.main import attach_stock_client  # noqa: E402
from app.services.drafts import load_drafts  # noqa: E402
from app.services.outputs import build_routing_results, write_routing_results  # noqa: E402
from app.services.pipeline import process_drafts  # noqa: E402


@traced("Processes draft_quotes.json and writes outputs/routing_results.json")
def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    runtime = build_runtime(get_settings())
    try:
        if args.fresh:
            if not runtime.clock.is_fixed:
                print("--fresh is only allowed with a fixed demo clock (RQA_NOW)")
                return 2
            Base.metadata.drop_all(runtime.engine)
            Base.metadata.create_all(runtime.engine)
        client = attach_stock_client(runtime)
        results = process_drafts(runtime, load_drafts(runtime.settings.drafts_path), client)
        places = runtime.rules.money.display_decimals
        path = write_routing_results(results, runtime.settings.outputs_dir, places)
        print(json.dumps(build_routing_results(results, places), indent=2))
        print(f"[scripts/process_samples.py] main: wrote {path}")
    finally:
        runtime.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
