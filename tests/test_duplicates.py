"""File: tests/test_duplicates.py

Phase 4: duplicate detection (R-15, T-03, D-16): DQ-24110 is a duplicate of DQ-24102, keeps the original's
totals and creates no quote; line order does not matter; outside the 24 h window or with other lines it is
not a duplicate; re-running the pipeline creates nothing new.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.core.runtime import Runtime
from app.db.app_store import ApprovalStep, AuditEvent, Quote
from app.services.drafts import Draft, load_drafts
from app.services.pipeline import process_draft, process_drafts


def _drafts(runtime: Runtime) -> dict[str, Draft]:
    """Sample drafts by id."""
    return {d.draft_id: d for d in load_drafts(runtime.settings.drafts_path)}


def _counts(runtime: Runtime) -> tuple[int, int, int]:
    """(quotes, approval steps, audit events) in the store."""
    with runtime.session_factory() as s:
        return (s.scalar(select(func.count(Quote.draft_id))), s.scalar(select(func.count(ApprovalStep.id))),
                s.scalar(select(func.count(AuditEvent.id))))


def test_resubmitted_draft_is_duplicate(runtime: Runtime, make_stock_client) -> None:
    """DQ-24110 -> duplicate_of DQ-24102, original totals, no quote stored."""
    d = _drafts(runtime)
    results = process_drafts(runtime, [d["DQ-24102"], d["DQ-24110"]], make_stock_client())
    dup = results[1]
    assert (dup.status, dup.duplicate_of, dup.approver_id) == ("duplicate", "DQ-24102", None)
    assert dup.net_total == results[0].net_total
    assert dup.effective_discount_pct == results[0].effective_discount_pct
    with runtime.session_factory() as s:
        assert s.get(Quote, "DQ-24110") is None


def test_line_order_does_not_matter(runtime: Runtime, make_stock_client) -> None:
    """Same lines in another order (and renumbered) is still a duplicate."""
    d = _drafts(runtime)
    lines = list(reversed(d["DQ-24110"].lines))
    shuffled = d["DQ-24110"].model_copy(update={
        "lines": [ln.model_copy(update={"line": i + 1}) for i, ln in enumerate(lines)]})
    results = process_drafts(runtime, [d["DQ-24102"], shuffled], make_stock_client())
    assert results[1].status == "duplicate"


def test_outside_window_is_not_duplicate(runtime: Runtime, make_stock_client) -> None:
    """Same RFQ and lines 25 h later: a new quote."""
    d = _drafts(runtime)
    later = d["DQ-24110"].model_copy(update={"created_at": d["DQ-24102"].created_at + timedelta(hours=25)})
    assert process_drafts(runtime, [d["DQ-24102"], later], make_stock_client())[1].status == "approver_required"


def test_different_quantity_is_not_duplicate(runtime: Runtime, make_stock_client) -> None:
    """Same RFQ, one quantity changed: a new quote (a revised request)."""
    d = _drafts(runtime)
    lines = [ln.model_copy() for ln in d["DQ-24110"].lines]
    lines[0] = lines[0].model_copy(update={"quantity": lines[0].quantity + 1})
    changed = d["DQ-24110"].model_copy(update={"lines": lines})
    assert process_drafts(runtime, [d["DQ-24102"], changed], make_stock_client())[1].status != "duplicate"


def test_rerun_creates_nothing_new(runtime: Runtime, make_stock_client) -> None:
    """Idempotency: processing all drafts twice stores 9 quotes once and no extra audit events."""
    drafts = load_drafts(runtime.settings.drafts_path)
    first = process_drafts(runtime, drafts, make_stock_client())
    counts = _counts(runtime)
    second = process_drafts(runtime, drafts, make_stock_client())
    assert counts[0] == 9
    assert _counts(runtime) == counts
    assert [r.outcome for r in second if r.status != "duplicate"] == ["already_processed"] * 9
    assert [(r.status, r.net_total) for r in first] == [(r.status, r.net_total) for r in second]


def test_duplicate_detection_is_audited_once(runtime: Runtime, make_stock_client) -> None:
    """The detection is an action, so it is audited, once."""
    d = _drafts(runtime)
    client = make_stock_client()
    with runtime.session_factory() as s:
        process_draft(runtime, s, d["DQ-24102"], client)
        process_draft(runtime, s, d["DQ-24110"], client)
        process_draft(runtime, s, d["DQ-24110"], client)
        events = s.scalars(select(AuditEvent).where(AuditEvent.entity_id == "DQ-24110")).all()
    assert [e.action for e in events] == ["draft.duplicate_detected"]
