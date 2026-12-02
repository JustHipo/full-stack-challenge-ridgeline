"""File: tests/test_pipeline_output.py

Phase 4: the whole sample run produces exactly the routing table in docs/decisions.md §4, in the
Deliverable 1 format, and stores quotes, approval steps and audit events.
"""
from __future__ import annotations

import json

from app.core.runtime import Runtime
from app.services.drafts import load_drafts
from app.services.outputs import write_routing_results
from app.services.pipeline import process_drafts

L = lambda line, reason: {"line": line, "reason": reason}  # noqa: E731

EXPECTED = [
    ("DQ-24101", "specialist_only", 435.23, 8.0, None, [], None),
    ("DQ-24102", "approver_required", 132.46, 18.0, "U01", [], None),
    ("DQ-24103", "approver_required", 728.8, 26.22, "U05", [L(3, "part RL120374 not found in stock API")], None),
    ("DQ-24104", "approver_required", 2191.0, 30.0, "U05",
     [L(1, "stock reading 49.5h old (as of 2026-10-10T08:00:00-05:00), over 24h")], None),
    ("DQ-24105", "specialist_only", 471.2, 5.0, None, [L(3, "extraction confidence 0.62")], None),
    ("DQ-24106", "approver_required", 47652.0, 5.0, "U04", [], None),
    ("DQ-24107", "approver_required", 456.54, 15.37, "U01",
     [L(1, "contract price 6.89 expired on 2025-12-31; list price used")], None),
    ("DQ-24108", "specialist_only", 1517.4, 10.0, None, [L(1, "part RL110322 out of stock in all warehouses")], None),
    ("DQ-24109", "approver_required", 1409.85, 18.36, "U04",
     [L(3, "extraction confidence 0.79"), L(6, "stock reading 49.5h old (as of 2026-10-10T08:00:00-05:00), over 24h")],
     None),
    ("DQ-24110", "duplicate", 132.46, 18.0, None, [], "DQ-24102"),
]


def test_routing_results_match_expected(runtime: Runtime, make_stock_client) -> None:
    """Every field of every draft, in file order."""
    results = process_drafts(runtime, load_drafts(runtime.settings.drafts_path), make_stock_client())
    path = write_routing_results(results, runtime.settings.outputs_dir)
    written = json.loads(path.read_text())
    assert [list(e) for e in written] == [["draft_id", "status", "net_total", "effective_discount_pct",
                                           "approver_id", "specialist_review_flags", "duplicate_of"]] * 10
    got = [(e["draft_id"], e["status"], e["net_total"], e["effective_discount_pct"], e["approver_id"],
            e["specialist_review_flags"], e["duplicate_of"]) for e in written]
    assert got == EXPECTED


def test_every_stored_quote_waits_for_a_person(runtime: Runtime, make_stock_client) -> None:
    """R-20: nothing is approved or sent automatically; manager steps wait for the specialist."""
    process_drafts(runtime, load_drafts(runtime.settings.drafts_path), make_stock_client())
    from app.db.app_store import Quote

    with runtime.session_factory() as s:
        quotes = s.query(Quote).all()
        assert {q.status for q in quotes} == {"pending_specialist"}
        for q in quotes:
            assert q.steps[0].kind == "specialist" and q.steps[0].status == "pending"
            if q.routing_status == "approver_required":
                assert q.steps[1].status == "waiting" and q.steps[1].assigned_to == q.approver_id


def test_pipeline_endpoints(api) -> None:
    """POST /pipeline/run, then the quotes, results and audit views."""
    run = api.post("/pipeline/run").json()
    assert run["outcomes"]["DQ-24110"] == "duplicate"
    assert len(api.get("/pipeline/results").json()) == 10
    h = {"X-User-Id": "S02"}
    assert api.get("/quotes").status_code == 401
    assert len(api.get("/quotes", headers=h).json()) == 9
    assert api.get("/quotes/DQ-24110", headers=h).status_code == 404
    detail = api.get("/quotes/DQ-24106", headers=h).json()
    assert detail["approval_steps"][1]["original_assignee"] == "U02"
    actions = [e["action"] for e in api.get("/audit", params={"entity_id": "DQ-24106"}, headers=h).json()]
    assert actions == ["quote.created", "quote.routed", "approval_step.created", "approval_step.created"]
    again = api.post("/pipeline/run").json()
    assert set(again["outcomes"].values()) == {"already_processed", "duplicate"}
