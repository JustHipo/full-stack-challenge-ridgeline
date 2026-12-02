"""File: app/services/outputs.py

Writes Deliverable 1, ``outputs/routing_results.json``: one object per draft, in the order of
``draft_quotes.json``, with money and percentages truncated to 2 decimals (D-06) and ``reason`` wording
from the flags service. Internal flag codes are not part of the format and are left out.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.logging import get_logger, traced
from app.services.money import deliverable_number
from app.services.pipeline import ProcessResult


@traced("Builds the routing_results.json entries from pipeline results")
def build_routing_results(results: list[ProcessResult], places: int = 2) -> list[dict[str, Any]]:
    """Return the list in the exact Deliverable 1 shape."""
    return [
        {
            "draft_id": r.draft_id,
            "status": r.status,
            "net_total": deliverable_number(r.net_total, places),
            "effective_discount_pct": deliverable_number(r.effective_discount_pct, places),
            "approver_id": r.approver_id,
            "specialist_review_flags": [{"line": f["line"], "reason": f["reason"]} for f in r.flags],
            "duplicate_of": r.duplicate_of,
        }
        for r in results
    ]


@traced("Writes outputs/routing_results.json")
def write_routing_results(results: list[ProcessResult], outputs_dir: Path, places: int = 2) -> Path:
    """Write the file (pretty-printed, UTF-8) and return its path."""
    outputs_dir = Path(outputs_dir)
    outputs_dir.mkdir(parents=True, exist_ok=True)
    path = outputs_dir / "routing_results.json"
    path.write_text(json.dumps(build_routing_results(results, places), indent=2) + "\n", encoding="utf-8")
    get_logger().info("[app/services/outputs.py] write_routing_results: wrote %d entries to %s", len(results), path)
    return path
