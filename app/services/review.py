"""File: app/services/review.py

Human review (R-01, R-16, R-18, R-20, D-20, D-27). Status machine of a quote:

    pending_specialist --specialist approves--> approved            (specialist_only)
    pending_specialist --specialist approves--> pending_approver    (approver_required)
    pending_approver   --routed approver approves--> approved
    pending_* --reject (by whoever may act now)--> rejected
    pending_* --specialist edits--> pending_specialist  (repriced, rerouted, version + 1)

Who may act:
- Specialist step: any quote specialist except the preparer (four-eyes, Juan D-20).
- Approver step: only the routed approver, with the backup already applied (U04 for Tom's quotes).
Every decision carries ``expected_version`` optionally: a stale version gets 409, which is how two
people clicking at once cannot both approve (the step status check is the second guard).
"Approved" means approved by people and ready to send; sending is out of scope (D-14). Nothing here
changes a price: an edit can only change quantities, remove lines or change the discount, and prices are
read again from the reporting DB (R-02).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.identity import Identity
from app.core.logging import traced
from app.core.runtime import Runtime
from app.db.app_store import ApprovalStep, Quote
from app.services import audit
from app.services.drafts import Draft, DraftLine
from app.services.evaluation import evaluate_draft
from app.services.pipeline import apply_evaluation, build_children, quote_snapshot
from app.services.stock_client import StockClient

OPEN_STATUSES = {"pending_specialist", "pending_approver"}


class ReviewError(Exception):
    """A refused review action, with the HTTP status the API should answer."""

    @traced("Builds a review error with its HTTP status")
    def __init__(self, status_code: int, message: str) -> None:
        """403 not allowed, 404 unknown, 409 wrong state or stale version, 422 bad input."""
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class LineEdit:
    """A change to one line: new quantity, or remove it."""

    line: int
    quantity: Decimal | None = None
    remove: bool = False


@traced("Returns the approval step that is open now, or None")
def current_step(quote: Quote) -> ApprovalStep | None:
    """The specialist step while pending_specialist, the approver step while pending_approver."""
    kind = {"pending_specialist": "specialist", "pending_approver": "approver"}.get(quote.status)
    return next((s for s in quote.steps if s.kind == kind and s.status == "pending"), None)


@traced("Checks whether this person may act on the quote's open step")
def can_act(quote: Quote, identity: Identity) -> tuple[bool, str]:
    """Return (allowed, reason). Encodes R-18 and the four-eyes rule D-20."""
    step = current_step(quote)
    if step is None:
        return False, f"quote is {quote.status}; nothing to approve"
    if step.kind == "specialist":
        if not identity.is_specialist:
            return False, "the specialist sign-off needs a quote specialist"
        if identity.user_id == quote.prepared_by:
            return False, f"{identity.user_id} prepared this quote; another specialist must sign off (four-eyes)"
        return True, "specialist sign-off"
    if identity.user_id != step.assigned_to:
        return False, f"only the routed approver {step.assigned_to} can approve this step"
    return True, "routed approver"


@traced("Rejects a stale write when the caller saw an older version")
def check_version(quote: Quote, expected_version: int | None) -> None:
    """409 when ``expected_version`` is given and differs (double approval / lost update guard)."""
    if expected_version is not None and expected_version != quote.version:
        raise ReviewError(409, f"quote changed: version is {quote.version}, you sent {expected_version}; reload it")


@traced("Commits, turning a concurrent change (stale version) into a 409")
def commit_or_conflict(session: Session, draft_id: str) -> None:
    """The database-level guard against double approvals: the UPDATE matches only the version we read."""
    try:
        session.commit()
    except StaleDataError as exc:
        session.rollback()
        raise ReviewError(409, f"quote {draft_id} was changed by someone else at the same time; reload it") from exc


@traced("Loads a quote or raises 404")
def load_quote(session: Session, draft_id: str) -> Quote:
    """Return the stored quote."""
    quote = session.get(Quote, draft_id)
    if quote is None:
        raise ReviewError(404, f"quote {draft_id} not found")
    return quote


@traced("Approves the quote's open step and moves the status forward")
def approve(
    runtime: Runtime, session: Session, draft_id: str, identity: Identity,
    comment: str | None = None, expected_version: int | None = None,
) -> Quote:
    """Specialist sign-off or routed approver approval, audited with before/after."""
    quote = load_quote(session, draft_id)
    check_version(quote, expected_version)
    allowed, reason = can_act(quote, identity)
    if not allowed:
        raise ReviewError(409 if current_step(quote) is None else 403, reason)
    now = runtime.clock.now()
    step = current_step(quote)
    before = quote_snapshot(quote)
    step_before = {"status": step.status, "decided_by": step.decided_by}
    step.status, step.decided_by, step.decided_at, step.comment = "approved", identity.user_id, now, comment
    if step.kind == "specialist" and quote.routing_status == "approver_required":
        quote.status = "pending_approver"
        nxt = next(s for s in quote.steps if s.kind == "approver")
        nxt.status = "pending"
    else:
        quote.status = "approved"
    quote.version += 1
    audit.record(session, at=now, actor=identity.user_id, action="approval_step.approved", entity_type="approval_step",
                 entity_id=quote.draft_id, before=step_before,
                 after={"sequence": step.sequence, "kind": step.kind, "status": step.status,
                        "decided_by": identity.user_id, "comment": comment},
                 details={"why_allowed": reason, "role": identity.role})
    audit.record(session, at=now, actor=identity.user_id, action="quote.status_changed", entity_type="quote",
                 entity_id=quote.draft_id, before=before, after=quote_snapshot(quote))
    commit_or_conflict(session, quote.draft_id)
    return quote


@traced("Rejects the quote at its open step (a reason is required)")
def reject(
    runtime: Runtime, session: Session, draft_id: str, identity: Identity, reason: str,
    expected_version: int | None = None,
) -> Quote:
    """The person who may approve now may also reject; the quote stops there."""
    if not reason or not reason.strip():
        raise ReviewError(422, "a rejection needs a reason")
    quote = load_quote(session, draft_id)
    check_version(quote, expected_version)
    allowed, why = can_act(quote, identity)
    if not allowed:
        raise ReviewError(409 if current_step(quote) is None else 403, why)
    now = runtime.clock.now()
    step = current_step(quote)
    before = quote_snapshot(quote)
    step.status, step.decided_by, step.decided_at, step.comment = "rejected", identity.user_id, now, reason
    for other in quote.steps:
        if other.status == "waiting":
            other.status = "cancelled"
    quote.status = "rejected"
    quote.version += 1
    audit.record(session, at=now, actor=identity.user_id, action="approval_step.rejected", entity_type="approval_step",
                 entity_id=quote.draft_id, before={"status": "pending"},
                 after={"sequence": step.sequence, "kind": step.kind, "status": "rejected", "reason": reason},
                 details={"why_allowed": why, "role": identity.role})
    audit.record(session, at=now, actor=identity.user_id, action="quote.status_changed", entity_type="quote",
                 entity_id=quote.draft_id, before=before, after=quote_snapshot(quote))
    commit_or_conflict(session, quote.draft_id)
    return quote


@traced("Rebuilds a Draft from a stored quote, applying line edits and a new discount")
def draft_from_quote(quote: Quote, edits: list[LineEdit], discount_pct: Decimal | None) -> Draft:
    """Return the edited draft (validated by the Draft schema); 422 for unknown lines or no lines left."""
    by_line = {e.line: e for e in edits}
    unknown = set(by_line) - {ln.line for ln in quote.lines}
    if unknown:
        raise ReviewError(422, f"unknown line numbers: {sorted(unknown)}")
    lines = []
    for ln in quote.lines:
        edit = by_line.get(ln.line)
        if edit and edit.remove:
            continue
        lines.append(DraftLine(
            line=ln.line, part_number=ln.part_number, description=ln.description,
            quantity=edit.quantity if edit and edit.quantity is not None else ln.quantity,
            unit=ln.unit, extraction_confidence=ln.extraction_confidence,
        ))
    if not lines:
        raise ReviewError(422, "an edit cannot remove every line; reject the quote instead")
    return Draft(
        draft_id=quote.draft_id, rfq_id=quote.rfq_id, customer_id=quote.customer_id,
        created_at=quote.draft_created_at, prepared_by=quote.prepared_by,
        proposed_discount_pct=discount_pct if discount_pct is not None else quote.proposed_discount_pct, lines=lines,
    )


@traced("Edits a quote: reprices from the reporting DB, rechecks stock, reroutes, restarts approvals")
def edit(
    runtime: Runtime, session: Session, draft_id: str, identity: Identity, stock_client: StockClient,
    edits: list[LineEdit], discount_pct: Decimal | None = None, expected_version: int | None = None,
    comment: str | None = None,
) -> Quote:
    """Only a specialist may edit an open quote. Every decision taken so far is reset (D-28)."""
    quote = load_quote(session, draft_id)
    check_version(quote, expected_version)
    if quote.status not in OPEN_STATUSES:
        raise ReviewError(409, f"quote is {quote.status}; only open quotes can be edited")
    if not identity.is_specialist:
        raise ReviewError(403, "only a quote specialist can edit a quote")
    if not edits and discount_pct is None:
        raise ReviewError(422, "nothing to change")
    now = runtime.clock.now()
    before = {**quote_snapshot(quote), "proposed_discount_pct": str(quote.proposed_discount_pct),
              "lines": [{"line": ln.line, "part_number": ln.part_number, "quantity": str(ln.quantity)} for ln in quote.lines]}
    evaluation = evaluate_draft(runtime, draft_from_quote(quote, edits, discount_pct), stock_client)
    lines, flags, steps = build_children(evaluation)

    quote.lines.clear()
    quote.flags.clear()
    quote.steps.clear()
    session.flush()
    apply_evaluation(quote, evaluation)
    quote.lines.extend(lines)
    quote.flags.extend(flags)
    quote.steps.extend(steps)
    quote.status = "pending_specialist"
    quote.version += 1
    after = {**quote_snapshot(quote), "proposed_discount_pct": str(quote.proposed_discount_pct),
             "lines": [{"line": ln.line, "part_number": ln.part_number, "quantity": str(ln.quantity)} for ln in quote.lines]}
    audit.record(session, at=now, actor=identity.user_id, action="quote.edited", entity_type="quote",
                 entity_id=quote.draft_id, before=before, after=after,
                 details={"comment": comment, "edits": [e.__dict__ | {"quantity": None if e.quantity is None else str(e.quantity)}
                                                        for e in edits],
                          "discount_pct": None if discount_pct is None else str(discount_pct),
                          "stock_attempts": evaluation.lookup.attempts})
    audit.record(session, at=now, actor=identity.user_id, action="quote.rerouted", entity_type="quote",
                 entity_id=quote.draft_id, before={"approver_id": before["approver_id"], "tier": before["tier"]},
                 after={"approver_id": quote.approver_id, "tier": quote.tier}, details=quote.routing_explanation)
    commit_or_conflict(session, quote.draft_id)
    return quote


@traced("Lists the open quotes this person can act on right now")
def queue_for(quotes: list[Quote], identity: Identity) -> list[Quote]:
    """Specialists see quotes waiting for a specialist they did not prepare; approvers see their own step."""
    return [q for q in quotes if q.status in OPEN_STATUSES and can_act(q, identity)[0]]


@traced("Describes what the caller can do with a quote (for the demo page)")
def permissions(quote: Quote, identity: Identity) -> dict[str, Any]:
    """Return can_approve / can_reject / can_edit with the reason."""
    allowed, reason = can_act(quote, identity)
    return {"can_approve": allowed, "can_reject": allowed,
            "can_edit": identity.is_specialist and quote.status in OPEN_STATUSES, "reason": reason}
