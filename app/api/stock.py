"""File: app/api/stock.py

Stock checks through the stock API client (retries included). Shows exactly what the flags service will
see: in stock, out of stock everywhere, not found, unavailable after retries, and stale readings.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_runtime
from app.core.logging import traced
from app.core.runtime import Runtime
from app.services.drafts import get_draft
from app.services.stock_client import StockClient, StockLookup, evaluate_stock

router = APIRouter(tags=["stock"])


@traced("Formats a stock lookup's call statistics for the API")
def lookup_meta(lookup: StockLookup) -> dict[str, Any]:
    """Return whether the API answered, how many attempts were used and the errors seen."""
    return {"api_available": lookup.available, "attempts": lookup.attempts, "errors": lookup.errors}


@router.get("/stock", summary="Check stock for parts (comma separated)")
@traced("Checks stock for a list of parts through the retrying client")
def check_stock(
    part_numbers: str = Query(..., description="Comma separated, e.g. RL171482,RL120374"),
    runtime: Runtime = Depends(get_runtime),
) -> dict[str, Any]:
    """Return one StockCheck per part plus the call statistics."""
    client: StockClient = runtime.extras["stock_client"]
    parts = [p.strip() for p in part_numbers.split(",") if p.strip()]
    if not parts:
        raise HTTPException(status_code=422, detail="part_numbers is empty")
    lookup = client.fetch(parts)
    now, max_age = runtime.clock.now(), runtime.rules.specialist_review.stock_max_age_hours
    return {**lookup_meta(lookup), "checked_at": now.isoformat(), "max_age_hours": str(max_age),
            "parts": [evaluate_stock(lookup, p, now, max_age).to_dict() for p in dict.fromkeys(parts)]}


@router.get("/drafts/{draft_id}/stock", summary="Check stock for every line of a draft")
@traced("Checks stock for every line of a draft (one batch call with retries)")
def draft_stock(draft_id: str, runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """Return per-line stock checks including quantity coverage (T-17)."""
    draft = get_draft(runtime.settings.drafts_path, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail=f"draft {draft_id} not found")
    client: StockClient = runtime.extras["stock_client"]
    lookup = client.fetch([ln.part_number for ln in draft.lines])
    now, max_age = runtime.clock.now(), runtime.rules.specialist_review.stock_max_age_hours
    return {
        **lookup_meta(lookup), "draft_id": draft_id, "checked_at": now.isoformat(), "max_age_hours": str(max_age),
        "lines": [{"line": ln.line, **evaluate_stock(lookup, ln.part_number, now, max_age, ln.quantity).to_dict()}
                  for ln in draft.lines],
    }


@router.get("/stock-api/health", summary="Is the stock API reachable? (single call, no retries)")
@traced("Pings the stock API health endpoint")
def stock_api_health(runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """Return reachability of the configured stock API."""
    client: StockClient = runtime.extras["stock_client"]
    return {"url": client.base_url, **client.health(), "circuit": client.circuit_state()}
