"""File: app/api/pricing.py

Draft intake view and pricing preview. Preview only: nothing is stored here (the pipeline in phase 4
stores quotes). Lets Swagger check contract vs list, expired contracts, discounts and effective discount.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_runtime
from app.core.logging import traced
from app.core.runtime import Runtime
from app.services.drafts import get_draft, load_drafts
from app.services.pricing import PricingError, price_draft, priced_draft_to_dict

router = APIRouter(prefix="/drafts", tags=["drafts and pricing"])


@router.get("", summary="List the sample drafts (intake stub)")
@traced("Lists the drafts from draft_quotes.json")
def list_drafts(runtime: Runtime = Depends(get_runtime)) -> list[dict[str, Any]]:
    """Return a summary of each draft in file order."""
    return [
        {"draft_id": d.draft_id, "rfq_id": d.rfq_id, "customer_id": d.customer_id, "created_at": d.created_at.isoformat(),
         "prepared_by": d.prepared_by, "proposed_discount_pct": str(d.proposed_discount_pct),
         "line_count": len(d.lines), "note": d.note}
        for d in load_drafts(runtime.settings.drafts_path)
    ]


@router.get("/{draft_id}/pricing", summary="Price a draft (preview, nothing stored)")
@traced("Prices one draft and returns exact and truncated values")
def preview_pricing(draft_id: str, runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """404 for an unknown draft, 422 when it cannot be priced (unknown customer)."""
    draft = get_draft(runtime.settings.drafts_path, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail=f"draft {draft_id} not found")
    rules = runtime.rules
    try:
        priced = price_draft(runtime.reporting, draft, runtime.clock.today(), rules.specialist_review.flag_expired_contract)
    except PricingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return priced_draft_to_dict(priced, rules.money.display_decimals)
