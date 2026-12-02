"""File: app/services/quotes_view.py

Read-only views of stored quotes for the API and the demo page: a short summary for lists and a full
detail (lines with stock, flags, approval steps, routing explanation).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import traced
from app.db.app_store import Quote
from app.services.money import display


@traced("Summarizes a stored quote for lists")
def quote_summary(quote: Quote, places: int = 2) -> dict[str, Any]:
    """Return id, status, totals, approver and flag count."""
    return {
        "draft_id": quote.draft_id, "rfq_id": quote.rfq_id, "customer_id": quote.customer_id,
        "prepared_by": quote.prepared_by, "status": quote.status, "routing_status": quote.routing_status,
        "tier": quote.tier, "net_total": display(quote.net_total, places),
        "effective_discount_pct": display(quote.effective_discount_pct, places),
        "approver_id": quote.approver_id, "flag_count": len(quote.flags), "version": quote.version,
    }


@traced("Builds the full detail of a stored quote")
def quote_detail(quote: Quote, places: int = 2) -> dict[str, Any]:
    """Return the summary plus lines, flags, approval steps and the routing explanation."""
    return {
        **quote_summary(quote, places),
        "draft_created_at": quote.draft_created_at.isoformat(), "processed_at": quote.processed_at.isoformat(),
        "proposed_discount_pct": str(quote.proposed_discount_pct), "list_total": display(quote.list_total, places),
        "net_total_exact": str(quote.net_total), "effective_discount_pct_exact": str(quote.effective_discount_pct),
        "lines": [
            {"line": ln.line, "part_number": ln.part_number, "description": ln.description,
             "quantity": str(ln.quantity), "unit": ln.unit, "extraction_confidence": str(ln.extraction_confidence),
             "price_source": ln.price_source, "list_price": display(ln.list_price, places),
             "unit_price": display(ln.unit_price, places), "net_unit_price": display(ln.net_unit_price, 4),
             "line_net_total": display(ln.line_net_total, places), "stock": ln.stock}
            for ln in quote.lines
        ],
        "specialist_review_flags": [{"line": f.line, "code": f.code, "reason": f.reason}
                                    for f in sorted(quote.flags, key=lambda f: f.id)],
        "approval_steps": [
            {"sequence": s.sequence, "kind": s.kind, "required_role": s.required_role, "assigned_to": s.assigned_to,
             "original_assignee": s.original_assignee, "status": s.status, "decided_by": s.decided_by,
             "decided_at": s.decided_at.isoformat() if s.decided_at else None, "comment": s.comment}
            for s in quote.steps
        ],
        "routing_explanation": quote.routing_explanation,
    }


@traced("Lists stored quotes, optionally filtered by status or assigned approver")
def list_quotes(session: Session, status: str | None = None, approver_id: str | None = None) -> list[Quote]:
    """Return quotes ordered by when the draft arrived."""
    query = select(Quote).order_by(Quote.draft_created_at)
    if status:
        query = query.where(Quote.status == status)
    if approver_id:
        query = query.where(Quote.approver_id == approver_id)
    return list(session.scalars(query).all())
