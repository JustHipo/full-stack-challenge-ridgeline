"""File: tests/test_routing.py

Phase 3: approval tiers (one test per tier), backup approver when the manager is out (T-01), the VP with
no backup (T-02), a backup chain with two hops, and the four-eyes specialist pool (D-20).
"""
from __future__ import annotations

from decimal import Decimal

from app.core.runtime import Runtime
from app.services.drafts import load_drafts
from app.services.evaluation import evaluate_draft
from app.services.routing import route_quote

D = Decimal


def _evaluate(runtime: Runtime, client, draft_id: str):
    """Evaluate one sample draft with the fake stock API."""
    draft = next(d for d in load_drafts(runtime.settings.drafts_path) if d.draft_id == draft_id)
    return evaluate_draft(runtime, draft, client)


def test_tier_specialist_only(runtime: Runtime, make_stock_client) -> None:
    """DQ-24101: 8% and $435.23 -> specialist only, no approver."""
    ev = _evaluate(runtime, make_stock_client(), "DQ-24101")
    assert ev.status == "specialist_only" and ev.routing.approver_id is None


def test_tier_regional_manager_by_discount(runtime: Runtime, make_stock_client) -> None:
    """DQ-24102: 18% for a West customer -> Priya Nair (U01)."""
    ev = _evaluate(runtime, make_stock_client(), "DQ-24102")
    assert (ev.status, ev.routing.tier, ev.routing.approver_id) == ("approver_required", "regional_manager", "U01")


def test_tier_regional_manager_by_amount(runtime: Runtime, make_stock_client) -> None:
    """T-07: DQ-24106 is only 5% but $47,652 -> manager tier by amount."""
    ev = _evaluate(runtime, make_stock_client(), "DQ-24106")
    assert ev.routing.tier == "regional_manager"
    assert ev.routing.matched_conditions == ["net_total >= 25000"]


def test_tier_vp(runtime: Runtime, make_stock_client) -> None:
    """DQ-24104: 30% -> VP of Sales (U05)."""
    ev = _evaluate(runtime, make_stock_client(), "DQ-24104")
    assert (ev.routing.tier, ev.routing.approver_id) == ("vp_sales", "U05")


def test_effective_discount_routes_to_vp(runtime: Runtime, make_stock_client) -> None:
    """T-06: DQ-24103 proposes 22% (manager) but is 26.22% effective -> VP."""
    assert _evaluate(runtime, make_stock_client(), "DQ-24103").routing.approver_id == "U05"


def test_backup_approver_when_manager_out(runtime: Runtime, make_stock_client) -> None:
    """T-01: Central manager U02 is out today -> backup U04, the hand-off is explained."""
    ev = _evaluate(runtime, make_stock_client(), "DQ-24109")
    assert ev.routing.original_approver_id == "U02"
    assert ev.routing.approver_id == "U04"
    assert [(h.from_id, h.to_id) for h in ev.routing.hops] == [("U02", "U04")]


def test_manager_back_in_office_gets_the_quote(make_runtime, make_stock_client) -> None:
    """Same draft once Tom is back (2026-10-17): no hand-off."""
    rt = make_runtime(now="2026-10-17T09:30:00-05:00")
    assert _evaluate(rt, make_stock_client(), "DQ-24109").routing.approver_id == "U02"


def test_vp_out_has_no_backup(make_runtime, make_stock_client) -> None:
    """T-02: the VP never hands off; the quote stays with U05 and is flagged."""
    rt = make_runtime({"U05": {"out_of_office_from": "2026-10-12", "out_of_office_to": "2026-10-13"}})
    ev = _evaluate(rt, make_stock_client(), "DQ-24104")
    assert ev.routing.approver_id == "U05" and ev.routing.hops == []
    assert any(f.code == "approver_out_no_backup" and f.line is None for f in ev.flags)


def test_backup_chain_two_hops(make_runtime, make_stock_client) -> None:
    """U02 out and its backup U04 out too -> U05 (U04's backup)."""
    rt = make_runtime({"U04": {"out_of_office_from": "2026-10-12", "out_of_office_to": "2026-10-12"}})
    ev = _evaluate(rt, make_stock_client(), "DQ-24106")
    assert ev.routing.approver_id == "U05"
    assert [(h.from_id, h.to_id) for h in ev.routing.hops] == [("U02", "U04"), ("U04", "U05")]


def test_specialist_pool_excludes_preparer(runtime: Runtime) -> None:
    """D-20 (Juan): S01 prepared the draft, so only S02 and S03 can sign off."""
    decision = route_quote(runtime.reporting, runtime.rules, effective_discount_pct=D("5"), net_total=D("100"),
                           customer_region="West", prepared_by="S01", today=runtime.clock.today())
    assert decision.eligible_specialists == ["S02", "S03"]


def test_routing_preview_endpoint(api) -> None:
    """GET /drafts/DQ-24106/evaluation shows the hand-off U02 -> U04."""
    body = api.get("/drafts/DQ-24106/evaluation").json()
    assert body["approver_id"] == "U04"
    assert body["routing"]["backup_hops"][0]["from"] == "U02"
