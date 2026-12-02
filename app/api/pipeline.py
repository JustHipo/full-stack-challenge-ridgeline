"""File: app/api/pipeline.py

Runs the pipeline over the sample drafts and writes ``outputs/routing_results.json`` (Deliverable 1),
and exposes read-only views of stored quotes and the audit log so each run can be checked in Swagger.
Reading quotes and the audit log needs X-User-Id; actions live in app/api/review.py.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_identity, get_runtime, get_session
from app.core.identity import Identity
from app.core.logging import get_logger, traced
from app.core.runtime import Runtime
from app.db.app_store import Base, Quote
from app.services import audit
from app.services.drafts import load_drafts
from app.services.outputs import build_routing_results, write_routing_results
from app.services.pipeline import process_drafts
from app.services.quotes_view import list_quotes, quote_detail, quote_summary

router = APIRouter(tags=["pipeline"])


@traced("Drops and recreates the app store tables (demo only, fixed clock required)")
def reset_store(runtime: Runtime) -> None:
    """Start the demo from an empty store. Refused on the real clock so production data is never wiped."""
    if not runtime.clock.is_fixed:
        raise HTTPException(status_code=409, detail="fresh=true is only allowed with a fixed demo clock (RQA_NOW)")
    Base.metadata.drop_all(runtime.engine)
    Base.metadata.create_all(runtime.engine)
    get_logger().warning("[app/api/pipeline.py] reset_store: app store emptied for a fresh demo run")


@router.post("/pipeline/run", summary="Process the sample drafts and write outputs/routing_results.json")
@traced("Runs the pipeline over draft_quotes.json and writes the deliverable")
def run_pipeline(fresh: bool = False, runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """Idempotent: a second run returns the stored results. ``fresh=true`` empties the demo store first."""
    if fresh:
        reset_store(runtime)
    drafts = load_drafts(runtime.settings.drafts_path)
    results = process_drafts(runtime, drafts, runtime.extras["stock_client"])
    places = runtime.rules.money.display_decimals
    path = write_routing_results(results, runtime.settings.outputs_dir, places)
    return {
        "output_file": str(path),
        "outcomes": {r.draft_id: r.outcome for r in results},
        "routing_results": build_routing_results(results, places),
    }


@router.get("/pipeline/results", summary="Read outputs/routing_results.json as last written")
@traced("Reads the routing results file from disk")
def read_results(runtime: Runtime = Depends(get_runtime)) -> list[dict[str, Any]]:
    """404 until the pipeline has run once."""
    path = runtime.settings.outputs_dir / "routing_results.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="routing_results.json not written yet: POST /pipeline/run")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/quotes", summary="List stored quotes (read-only)")
@traced("Lists stored quotes with optional status / approver filters")
def get_quotes(status: str | None = None, approver_id: str | None = None,
               identity: Identity = Depends(get_identity), runtime: Runtime = Depends(get_runtime), session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    """Duplicates never appear here: they are not stored (D-16)."""
    places = runtime.rules.money.display_decimals
    return [quote_summary(q, places) for q in list_quotes(session, status, approver_id)]


@router.get("/quotes/{draft_id}", summary="Stored quote detail: lines, stock, flags, approval steps, routing")
@traced("Returns one stored quote in full")
def get_quote(draft_id: str, identity: Identity = Depends(get_identity), runtime: Runtime = Depends(get_runtime), session: Session = Depends(get_session)) -> dict[str, Any]:
    """404 when the quote is not stored (for example a duplicate). Needs X-User-Id."""
    quote = session.get(Quote, draft_id)
    if quote is None:
        raise HTTPException(status_code=404, detail=f"quote {draft_id} not stored")
    return quote_detail(quote, runtime.rules.money.display_decimals)


@router.get("/audit", summary="Audit log, oldest first (optionally for one draft)")
@traced("Lists audit events")
def get_audit(entity_id: str | None = None, identity: Identity = Depends(get_identity), session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    """Every action with who, what, when, before and after (R-16)."""
    return [audit.event_to_dict(e) for e in audit.list_events(session, entity_id)]
