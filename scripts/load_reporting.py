"""File: scripts/load_reporting.py

Rebuilds the read-only reporting SQLite file from the CSV export (simulates the nightly refresh).
Usage: .venv/bin/python scripts/load_reporting.py   (honours RQA_REPORTING_EXPORT_DIR / RQA_REPORTING_DB_PATH)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.logging import setup_logging, traced  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.db.reporting_loader import build_reporting_db  # noqa: E402


@traced("Rebuilds reporting.sqlite from the CSV export and prints the row counts")
def main() -> int:
    """Entry point."""
    settings = get_settings()
    setup_logging(settings.log_level)
    counts = build_reporting_db(settings.reporting_export_dir, settings.reporting_db_path)
    print(f"[scripts/load_reporting.py] main: {settings.reporting_db_path} -> {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
