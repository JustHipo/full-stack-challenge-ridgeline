"""File: app/services/pipeline.py

Processing pipeline (phase 4). For each draft, in order:

1. Already stored (same draft_id)? Return the stored result: re-runs are idempotent, nothing is redone.
2. Duplicate of a stored quote (R-15)? No quote, no approval request, no stock call. Report the
   original's totals with ``duplicate_of`` (D-16) and audit the detection once.
3. Otherwise evaluate (pricing, stock, routing, flags) and store the quote, its lines, flags and approval
   steps in one transaction, with audit events. Nothing is sent to anyone: every quote waits for a person
   (R-20). Status ``pending_specialist`` first; the approver step opens after the specialist signs off.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging import get_logger, traced
from app.core.runtime import Runtime
from app.db.app_store import ApprovalStep, Quote, QuoteFlag, QuoteLine
from app.services import audit
from app.services.drafts import Draft
from app.services.duplicates import find_duplicate, lines_signature
from app.services.evaluation import QuoteEvaluation, evaluate_draft
from app.services.pricing import PricingError
from app.services.stock_client import StockClient


@dataclass
class ProcessResult:
    """What happened to one draft (one entry of routing_results.json)."""

    draft_id: str
    status: str  # specialist_only | approver_required | duplicate | rejected | error
    net_total: Decimal | None
    effective_discount_pct: Decimal | None
    approver_id: str | None
    flags: list[dict[str, Any]] = field(default_factory=list)
    duplicate_of: str | None = None
    outcome: str = "stored"  # stored | already_processed | duplicate | rejected | failed
    detail: str | None = None


@traced("Builds a result from a quote already stored in the app store", level=logging.DEBUG)
def result_from_quote(quote: Quote, outcome: str) -> ProcessResult:
    """Return the stored quote's routing result (used for re-runs)."""
    return ProcessResult(
        draft_id=quote.draft_id, status=quote.routing_status, net_total=quote.net_total,
        effective_discount_pct=quote.effective_discount_pct, approver_id=quote.approver_id,
        flags=[{"line": f.line, "code": f.code, "reason": f.reason} for f in sorted(quote.flags, key=lambda f: f.id)],
        outcome=outcome,
    )


@traced("Builds the child rows of a quote (lines, flags, approval steps) from an evaluation", level=logging.DEBUG)
def build_children(evaluation: QuoteEvaluation) -> tuple[list[QuoteLine], list[QuoteFlag], list[ApprovalStep]]:
    """Return new, unattached rows; used at creation and when an edit replaces them."""
    draft, priced, routing = evaluation.draft, evaluation.priced, evaluation.routing
    lines = [
        QuoteLine(
            line=ln.line, part_number=ln.part_number, description=ln.description, quantity=ln.quantity,
            unit=ln.unit, extraction_confidence=ln.extraction_confidence, price_source=ln.price_source,
            list_price=ln.list_price, unit_price=ln.unit_price, net_unit_price=ln.net_unit_price,
            line_list_total=ln.line_list_total, line_net_total=ln.line_net_total,
            stock=evaluation.stock[ln.line].to_dict(),
        )
        for ln in priced.lines
    ]
    flags = [QuoteFlag(line=f.line, code=f.code, reason=f.reason) for f in evaluation.flags]
    steps = [ApprovalStep(
        sequence=1, kind="specialist", required_role="quote_specialist", assigned_to=None,
        original_assignee=None, status="pending",
        comment=f"any of {routing.eligible_specialists} (not the preparer {draft.prepared_by})",
    )]
    if routing.routing_status == "approver_required":
        steps.append(ApprovalStep(
            sequence=2, kind="approver", required_role=routing.required_role or "", assigned_to=routing.approver_id,
            original_assignee=routing.original_approver_id, status="waiting",
        ))
    return lines, flags, steps


@traced("Copies an evaluation's totals and routing onto a quote row", level=logging.DEBUG)
def apply_evaluation(quote: Quote, evaluation: QuoteEvaluation) -> None:
    """Set the priced and routed fields (shared by creation and edits)."""
    draft, priced, routing = evaluation.draft, evaluation.priced, evaluation.routing
    quote.proposed_discount_pct = draft.proposed_discount_pct
    quote.list_total, quote.net_total = priced.list_total, priced.net_total
    quote.effective_discount_pct = priced.effective_discount_pct
    quote.routing_status, quote.tier, quote.approver_id = routing.routing_status, routing.tier, routing.approver_id
    quote.lines_signature = lines_signature(draft)
    quote.routing_explanation = routing.to_dict()


@traced("Turns an evaluation into stored rows: quote, lines, flags and approval steps", level=logging.DEBUG)
def build_quote(evaluation: QuoteEvaluation, processed_at: Any) -> Quote:
    """Return the Quote with its children (not yet added to a session)."""
    draft = evaluation.draft
    quote = Quote(
        draft_id=draft.draft_id, rfq_id=draft.rfq_id, customer_id=draft.customer_id, prepared_by=draft.prepared_by,
        draft_created_at=draft.created_at, processed_at=processed_at, status="pending_specialist", version=1,
    )
    apply_evaluation(quote, evaluation)
    lines, flags, steps = build_children(evaluation)
    quote.lines.extend(lines)
    quote.flags.extend(flags)
    quote.steps.extend(steps)
    return quote


@traced("Snapshots a stored quote's key fields for the audit log", level=logging.DEBUG)
def quote_snapshot(quote: Quote) -> dict[str, Any]:
    """Return the fields an auditor needs to see after creation or a change."""
    return {
        "status": quote.status, "routing_status": quote.routing_status, "tier": quote.tier,
        "net_total": str(quote.net_total), "effective_discount_pct": str(quote.effective_discount_pct),
        "approver_id": quote.approver_id, "version": quote.version,
        "flags": [{"line": f.line, "code": f.code} for f in quote.flags],
    }


@traced("Processes one draft: idempotency, duplicate check, evaluation and storage")
def process_draft(runtime: Runtime, session: Session, draft: Draft, stock_client: StockClient) -> ProcessResult:
    """Return the result for ``draft``; commits its own transaction."""
    now = runtime.clock.now()
    existing = session.get(Quote, draft.draft_id)
    if existing is not None:
        return result_from_quote(existing, "already_processed")

    original = find_duplicate(session, draft, runtime.rules.duplicates.window_hours)
    if original is not None:
        if not audit.has_event(session, draft.draft_id, "draft.duplicate_detected"):
            audit.record(
                session, at=now, actor=audit.SYSTEM_ACTOR, action="draft.duplicate_detected", entity_type="draft",
                entity_id=draft.draft_id, after={"duplicate_of": original.draft_id},
                details={"rfq_id": draft.rfq_id, "note": draft.note, "rule": "R-15",
                         "window_hours": str(runtime.rules.duplicates.window_hours)},
            )
            session.commit()
        return ProcessResult(
            draft_id=draft.draft_id, status="duplicate", net_total=original.net_total,
            effective_discount_pct=original.effective_discount_pct, approver_id=None,
            duplicate_of=original.draft_id, outcome="duplicate",
        )

    try:
        evaluation = evaluate_draft(runtime, draft, stock_client)
    except PricingError as exc:
        audit.record(session, at=now, actor=audit.SYSTEM_ACTOR, action="draft.rejected", entity_type="draft",
                     entity_id=draft.draft_id, details={"reason": str(exc)})
        session.commit()
        return ProcessResult(draft_id=draft.draft_id, status="rejected", net_total=None, effective_discount_pct=None,
                             approver_id=None, outcome="rejected", detail=str(exc))

    quote = build_quote(evaluation, now)
    session.add(quote)
    try:
        session.flush()
    except IntegrityError:
        # Another worker stored the same draft_id between our check and our insert: keep theirs.
        session.rollback()
        return result_from_quote(session.get(Quote, draft.draft_id), "already_processed")
    audit.record(session, at=now, actor=audit.SYSTEM_ACTOR, action="quote.created", entity_type="quote",
                 entity_id=quote.draft_id, before=None, after=quote_snapshot(quote),
                 details={"stock_attempts": evaluation.lookup.attempts, "stock_errors": evaluation.lookup.errors})
    audit.record(session, at=now, actor=audit.SYSTEM_ACTOR, action="quote.routed", entity_type="quote",
                 entity_id=quote.draft_id, after={"approver_id": quote.approver_id, "tier": quote.tier},
                 details=quote.routing_explanation)
    for step in quote.steps:
        audit.record(session, at=now, actor=audit.SYSTEM_ACTOR, action="approval_step.created",
                     entity_type="approval_step", entity_id=quote.draft_id,
                     after={"sequence": step.sequence, "kind": step.kind, "assigned_to": step.assigned_to,
                            "original_assignee": step.original_assignee, "status": step.status})
    session.commit()
    get_logger().info("[app/services/pipeline.py] process_draft: %s stored as %s (approver %s, %d flags)",
                      draft.draft_id, quote.routing_status, quote.approver_id, len(quote.flags))
    return result_from_quote(quote, "stored")


@traced("Processes a list of drafts in order, one transaction per draft")
def process_drafts(runtime: Runtime, drafts: list[Draft], stock_client: StockClient) -> list[ProcessResult]:
    """Return one result per draft, same order as the input (routing_results.json keeps it)."""
    results = []
    with runtime.session_factory() as session:
        for draft in drafts:
            try:
                results.append(process_draft(runtime, session, draft, stock_client))
            except Exception as exc:  # noqa: BLE001 - one bad draft must not stop the batch
                results.append(record_failure(runtime, session, draft, exc))
    return results


@traced("Records a draft that failed unexpectedly so it is visible and can be retried")
def record_failure(runtime: Runtime, session: Session, draft: Draft, exc: Exception) -> ProcessResult:
    """Roll back the draft's partial work, audit the failure, report status 'error'. Nothing is stored for
    the draft, so the next run processes it again (no lost quotes, no half-stored quotes)."""
    session.rollback()
    get_logger().exception("[app/services/pipeline.py] record_failure: %s failed: %s", draft.draft_id, exc)
    audit.record(session, at=runtime.clock.now(), actor=audit.SYSTEM_ACTOR, action="draft.failed", entity_type="draft",
                 entity_id=draft.draft_id, details={"error": f"{exc.__class__.__name__}: {exc}", "retry": "next run"})
    session.commit()
    return ProcessResult(draft_id=draft.draft_id, status="error", net_total=None, effective_discount_pct=None,
                         approver_id=None, outcome="failed", detail=f"{exc.__class__.__name__}: {exc}")


@traced("Lists stored quote ids in processing order", level=logging.DEBUG)
def stored_quote_ids(session: Session) -> list[str]:
    """Return every stored draft_id (used by tests and the demo)."""
    return list(session.scalars(select(Quote.draft_id).order_by(Quote.draft_created_at)).all())
