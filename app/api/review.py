"""File: app/api/review.py

Review API (Part 2 "Review and approve", Part 3 roles). Every endpoint needs ``X-User-Id`` (D-13):
- ``GET /me`` who am I, ``GET /review/queue`` what I can act on now
- ``POST /quotes/{id}/approve`` specialist sign-off or routed approver approval
- ``POST /quotes/{id}/reject`` with a reason
- ``PATCH /quotes/{id}`` specialist edit: reprice, recheck stock, reroute, restart approvals
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_identity, get_runtime, get_session
from app.core.identity import Identity
from app.core.logging import traced
from app.core.runtime import Runtime
from app.services import review
from app.services.quotes_view import list_quotes, quote_detail, quote_summary

router = APIRouter(tags=["review (X-User-Id required)"])


class Decision(BaseModel):
    """Body of approve."""

    comment: str | None = None
    expected_version: int | None = Field(default=None, description="Send the version you saw to avoid double approvals")


class Rejection(BaseModel):
    """Body of reject."""

    reason: str = Field(min_length=1)
    expected_version: int | None = None


class LineChange(BaseModel):
    """One line change in an edit."""

    line: int
    quantity: Decimal | None = Field(default=None, gt=0)
    remove: bool = False


class QuoteEdit(BaseModel):
    """Body of PATCH /quotes/{id}. Prices cannot be edited (R-02): they always come from the reporting DB."""

    lines: list[LineChange] = Field(default_factory=list)
    proposed_discount_pct: Decimal | None = Field(default=None, ge=0, lt=100)
    comment: str | None = None
    expected_version: int | None = None


@traced("Maps a review error to an HTTP error")
def http_error(exc: review.ReviewError) -> HTTPException:
    """Return the HTTPException for ``exc``."""
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/me", summary="Who am I (resolved from X-User-Id)")
@traced("Returns the caller's identity")
def me(identity: Identity = Depends(get_identity)) -> dict[str, Any]:
    """Echo the resolved identity."""
    return identity.__dict__


@router.get("/review/queue", summary="Quotes waiting for me right now")
@traced("Lists the quotes the caller can approve or reject now")
def my_queue(identity: Identity = Depends(get_identity), runtime: Runtime = Depends(get_runtime),
             session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    """Specialists: pending_specialist quotes they did not prepare. Approvers: their pending_approver quotes."""
    places = runtime.rules.money.display_decimals
    return [quote_summary(q, places) for q in review.queue_for(list_quotes(session), identity)]


@router.get("/quotes/{draft_id}/permissions", summary="What can I do with this quote?")
@traced("Tells the caller whether they can approve, reject or edit a quote")
def my_permissions(draft_id: str, identity: Identity = Depends(get_identity),
                   session: Session = Depends(get_session)) -> dict[str, Any]:
    """Used by the demo page to enable buttons."""
    try:
        return review.permissions(review.load_quote(session, draft_id), identity)
    except review.ReviewError as exc:
        raise http_error(exc) from exc


@router.post("/quotes/{draft_id}/approve", summary="Approve the open step (specialist or routed approver)")
@traced("Approves a quote step for the caller")
def approve_quote(draft_id: str, body: Decision | None = None, identity: Identity = Depends(get_identity),
                  runtime: Runtime = Depends(get_runtime), session: Session = Depends(get_session)) -> dict[str, Any]:
    """403 wrong person, 409 wrong state or stale version."""
    body = body or Decision()
    try:
        quote = review.approve(runtime, session, draft_id, identity, body.comment, body.expected_version)
    except review.ReviewError as exc:
        raise http_error(exc) from exc
    return quote_detail(quote, runtime.rules.money.display_decimals)


@router.post("/quotes/{draft_id}/reject", summary="Reject the quote at its open step (reason required)")
@traced("Rejects a quote for the caller")
def reject_quote(draft_id: str, body: Rejection, identity: Identity = Depends(get_identity),
                 runtime: Runtime = Depends(get_runtime), session: Session = Depends(get_session)) -> dict[str, Any]:
    """403 wrong person, 409 wrong state or stale version, 422 without reason."""
    try:
        quote = review.reject(runtime, session, draft_id, identity, body.reason, body.expected_version)
    except review.ReviewError as exc:
        raise http_error(exc) from exc
    return quote_detail(quote, runtime.rules.money.display_decimals)


@router.patch("/quotes/{draft_id}", summary="Edit quantities / remove lines / change discount (specialist)")
@traced("Edits a quote: reprice, recheck stock, reroute and restart approvals")
def edit_quote(draft_id: str, body: QuoteEdit, identity: Identity = Depends(get_identity),
               runtime: Runtime = Depends(get_runtime), session: Session = Depends(get_session)) -> dict[str, Any]:
    """Returns the repriced quote; the audit keeps before/after of every changed field."""
    edits = [review.LineEdit(line=c.line, quantity=c.quantity, remove=c.remove) for c in body.lines]
    try:
        quote = review.edit(runtime, session, draft_id, identity, runtime.extras["stock_client"], edits,
                            body.proposed_discount_pct, body.expected_version, body.comment)
    except review.ReviewError as exc:
        raise http_error(exc) from exc
    return quote_detail(quote, runtime.rules.money.display_decimals)
