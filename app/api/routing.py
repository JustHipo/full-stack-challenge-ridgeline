"""File: app/api/routing.py

Routing preview: evaluates a draft (pricing + stock + routing + flags) without storing anything, so
Swagger can check tiers, backups and flags before the pipeline (phase 4) stores quotes.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_runtime
from app.core.logging import traced
from app.core.runtime import Runtime
from app.services.drafts import get_draft
from app.services.evaluation import evaluate_draft
from app.services.pricing import PricingError

router = APIRouter(prefix="/drafts", tags=["routing preview"])


@router.get("/{draft_id}/evaluation", summary="Preview routing and specialist flags for a draft (nothing stored)")
@traced("Evaluates one draft and returns its routing decision and flags")
def preview_evaluation(draft_id: str, runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """404 for an unknown draft, 422 when it cannot be priced."""
    draft = get_draft(runtime.settings.drafts_path, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail=f"draft {draft_id} not found")
    try:
        evaluation = evaluate_draft(runtime, draft, runtime.extras["stock_client"])
    except PricingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return evaluation.to_dict(runtime.rules.money.display_decimals)
