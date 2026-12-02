"""File: tests/test_review.py

Phase 5: roles and the review flow (R-01, R-16, R-18, R-20, D-20, D-28): header identity, four-eyes
specialist sign-off, only the routed approver (backup applied) approves, double approval refused,
reject with reason, edit reprices and reroutes with before/after audit, metrics.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def H(user: str) -> dict[str, str]:
    """X-User-Id header for ``user``."""
    return {"X-User-Id": user}


@pytest.fixture
def processed(api: TestClient) -> TestClient:
    """The API after processing the sample drafts."""
    assert api.post("/pipeline/run", params={"fresh": True}).status_code == 200
    return api


def test_identity_header(processed: TestClient) -> None:
    """401 without header, 403 for an unknown user, identity for a known one."""
    assert processed.get("/me").status_code == 401
    assert processed.get("/me", headers=H("X99")).status_code == 403
    assert processed.get("/me", headers=H("u04")).json()["role"] == "sales_operations_director"


def test_specialist_only_quote_needs_one_specialist(processed: TestClient) -> None:
    """DQ-24101 (prepared by S01): S02 signs off -> approved."""
    body = processed.post("/quotes/DQ-24101/approve", headers=H("S02"), json={"comment": "ok"}).json()
    assert body["status"] == "approved"
    assert body["approval_steps"][0]["decided_by"] == "S02"


def test_preparer_cannot_sign_off(processed: TestClient) -> None:
    """D-20 four-eyes: S01 prepared DQ-24101."""
    r = processed.post("/quotes/DQ-24101/approve", headers=H("S01"))
    assert r.status_code == 403 and "four-eyes" in r.json()["detail"]


def test_manager_cannot_skip_the_specialist(processed: TestClient) -> None:
    """R-01: U01 cannot approve DQ-24102 before a specialist signs off."""
    assert processed.post("/quotes/DQ-24102/approve", headers=H("U01")).status_code == 403


def test_routed_backup_approves_and_original_cannot(processed: TestClient) -> None:
    """T-01: DQ-24106 goes to U04 because U02 is out; U02 and U05 are refused, U04 approves."""
    assert processed.post("/quotes/DQ-24106/approve", headers=H("S01")).json()["status"] == "pending_approver"
    assert processed.post("/quotes/DQ-24106/approve", headers=H("U02")).status_code == 403
    assert processed.post("/quotes/DQ-24106/approve", headers=H("U05")).status_code == 403
    final = processed.post("/quotes/DQ-24106/approve", headers=H("U04")).json()
    assert final["status"] == "approved"
    assert [s["decided_by"] for s in final["approval_steps"]] == ["S01", "U04"]


def test_double_approval_is_refused(processed: TestClient) -> None:
    """Stale version -> 409; approving an approved quote -> 409."""
    v = processed.get("/quotes/DQ-24105", headers=H("S01")).json()["version"]
    assert processed.post("/quotes/DQ-24105/approve", headers=H("S01"), json={"expected_version": v}).status_code == 200
    assert processed.post("/quotes/DQ-24105/approve", headers=H("S03"), json={"expected_version": v}).status_code == 409
    assert processed.post("/quotes/DQ-24105/approve", headers=H("S03")).status_code == 409


def test_reject_needs_reason_and_stops_the_quote(processed: TestClient) -> None:
    """VP rejects DQ-24104 after the specialist; waiting steps are cancelled."""
    processed.post("/quotes/DQ-24104/approve", headers=H("S01"))
    assert processed.post("/quotes/DQ-24104/reject", headers=H("U05"), json={"reason": ""}).status_code == 422
    body = processed.post("/quotes/DQ-24104/reject", headers=H("U05"), json={"reason": "30% too deep"}).json()
    assert body["status"] == "rejected"
    assert processed.post("/quotes/DQ-24104/approve", headers=H("U05")).status_code == 409


def test_queues_follow_roles(processed: TestClient) -> None:
    """S01 does not see the quotes they prepared; U04 sees DQ-24106 only after the specialist step."""
    s01 = {q["draft_id"] for q in processed.get("/review/queue", headers=H("S01")).json()}
    assert "DQ-24101" not in s01 and "DQ-24102" in s01
    assert processed.get("/review/queue", headers=H("U04")).json() == []
    processed.post("/quotes/DQ-24106/approve", headers=H("S02"))
    assert [q["draft_id"] for q in processed.get("/review/queue", headers=H("U04")).json()] == ["DQ-24106"]


def test_edit_reprices_reroutes_and_audits(processed: TestClient) -> None:
    """DQ-24102 at 18% (manager) edited to 10% -> specialist only; approvals restart; audit has before/after."""
    processed.post("/quotes/DQ-24102/approve", headers=H("S01"))
    assert processed.patch("/quotes/DQ-24102", headers=H("U01"), json={"proposed_discount_pct": 10}).status_code == 403
    body = processed.patch("/quotes/DQ-24102", headers=H("S01"),
                           json={"proposed_discount_pct": 10, "comment": "customer accepted 10%"}).json()
    assert (body["status"], body["routing_status"], body["approver_id"]) == ("pending_specialist", "specialist_only", None)
    assert body["effective_discount_pct"] == "10.00" and body["version"] == 3  # created 1, approved 2, edited 3
    events = processed.get("/audit", params={"entity_id": "DQ-24102"}, headers=H("S01")).json()
    edited = next(e for e in events if e["action"] == "quote.edited")
    assert edited["actor"] == "S01"
    assert edited["before"]["proposed_discount_pct"] == "18" and edited["after"]["proposed_discount_pct"] == "10"
    rerouted = next(e for e in events if e["action"] == "quote.rerouted")
    assert rerouted["before"]["approver_id"] == "U01" and rerouted["after"]["approver_id"] is None


def test_edit_quantity_can_push_into_manager_tier(processed: TestClient) -> None:
    """Raising DQ-24101's quantities past $25,000 reroutes to the West manager U01."""
    body = processed.patch("/quotes/DQ-24101", headers=H("S02"), json={"lines": [{"line": 1, "quantity": 5000}]}).json()
    assert body["approver_id"] == "U01" and body["routing_status"] == "approver_required"


def test_edit_cannot_remove_every_line(processed: TestClient) -> None:
    """An empty quote is a rejection, not an edit."""
    lines = [{"line": n, "remove": True} for n in (1, 2, 3)]
    assert processed.patch("/quotes/DQ-24101", headers=H("S02"), json={"lines": lines}).status_code == 422


def test_every_review_action_is_audited(processed: TestClient) -> None:
    """R-16: who, what, when, before and after for approvals."""
    processed.post("/quotes/DQ-24108/approve", headers=H("S01"), json={"comment": "backorder ok"})
    events = processed.get("/audit", params={"entity_id": "DQ-24108"}, headers=H("S03")).json()
    changed = [e for e in events if e["action"] == "quote.status_changed"][-1]
    assert changed["actor"] == "S01" and changed["at"] == "2026-10-12T09:30:00-05:00"
    assert changed["before"]["status"] == "pending_specialist" and changed["after"]["status"] == "approved"


def test_metrics(processed: TestClient) -> None:
    """Draft-to-approval minutes from created_at (08:05) to the decision (09:30) = 85 min."""
    processed.post("/quotes/DQ-24101/approve", headers=H("S02"))
    m = processed.get("/metrics", headers=H("U05")).json()
    assert m["minutes_draft_to_final_approval"]["avg"] == 85.0
    assert m["duplicates_detected"] == 1
    assert m["quotes_by_status"]["approved"] == 1


def test_demo_page_is_served(api: TestClient) -> None:
    """/demo returns the HTML page; / redirects to it."""
    r = api.get("/demo")
    assert r.status_code == 200 and "Ridgeline Quote Approvals" in r.text
    assert api.get("/", follow_redirects=False).status_code in (302, 307)
