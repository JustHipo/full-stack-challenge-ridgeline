"""File: tests/test_reliability.py

Phase 7 reliability (Part 3): double approvals blocked at the database (stale version -> 409, also under
real threads), malformed stock answers retried and never guessed, the stock API circuit breaker, one bad
draft not stopping the batch (and retried next run), and a concurrent insert of the same draft.
"""
from __future__ import annotations

import threading
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.identity import Identity
from app.core.runtime import Runtime
from app.db.app_store import AuditEvent, Quote
from app.services import pipeline as pipeline_module
from app.services import review
from app.services.drafts import load_drafts
from app.services.pipeline import process_draft, process_drafts
from tests.conftest import fixture_handler

S02 = Identity("S02", "Kevin Tran", "quote_specialist", "ALL")
S03 = Identity("S03", "Jordan Price", "quote_specialist", "ALL")
S01 = Identity("S01", "Maria Lopez", "quote_specialist", "ALL")


@pytest.fixture
def stored(runtime: Runtime, make_stock_client) -> Runtime:
    """Runtime with the 10 sample drafts processed."""
    process_drafts(runtime, load_drafts(runtime.settings.drafts_path), make_stock_client())
    return runtime


def test_stale_session_cannot_approve_twice(stored: Runtime) -> None:
    """Two people open DQ-24101 at version 1; the second click loses with 409 at the DB (D-31)."""
    with stored.session_factory() as late, stored.session_factory() as early:
        late.get(Quote, "DQ-24101")  # S03 opened the quote (version 1 in their session)
        review.approve(stored, early, "DQ-24101", S02)  # S02 approves first -> version 2
        with pytest.raises(review.ReviewError) as exc:
            review.approve(stored, late, "DQ-24101", S03)  # S03 still sees version 1 and a pending step
        assert exc.value.status_code == 409
    with stored.session_factory() as s:
        quote = s.get(Quote, "DQ-24101")
        assert quote.version == 2 and quote.steps[0].decided_by == "S02"


def test_eight_threads_one_approval(stored: Runtime) -> None:
    """Eight specialists click Approve on DQ-24105 at the same time: exactly one wins."""
    barrier = threading.Barrier(8)
    outcomes: list[Any] = []
    people = [S01, S03] * 4  # S02 prepared DQ-24105, so four-eyes keeps them out

    def click(person: Identity) -> None:
        """One specialist approving in their own session."""
        with stored.session_factory() as s:
            s.get(Quote, "DQ-24105")
            barrier.wait()
            try:
                review.approve(stored, s, "DQ-24105", person)
                outcomes.append("ok")
            except review.ReviewError as exc:
                outcomes.append(exc.status_code)

    threads = [threading.Thread(target=click, args=(p,)) for p in people]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 1
    assert set(outcomes) - {"ok"} <= {409}
    with stored.session_factory() as s:
        approvals = s.scalars(select(AuditEvent).where(AuditEvent.entity_id == "DQ-24105",
                                                       AuditEvent.action == "approval_step.approved")).all()
        assert len(approvals) == 1


@pytest.mark.parametrize("bad_body", [
    {"items": [{"part_number": "RL171482"}]},                                         # missing fields
    {"items": [{"part_number": "RL171482", "warehouses": {"DAL": -3}, "as_of": "2026-10-12T08:00:00-05:00"}]},
    {"items": "nope"},                                                                # wrong type
    {"items": [{"part_number": "RL171482", "warehouses": {"DAL": 1}, "as_of": "yesterday"}]},
])
def test_malformed_answer_is_retried_then_used(make_stock_client, sleeps, bad_body: dict) -> None:
    """A malformed 200 counts as a failed attempt; the next good answer is used."""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """First answer malformed, then the fixture."""
        calls["n"] += 1
        return httpx.Response(200, json=bad_body) if calls["n"] == 1 else fixture_handler()(request)

    lookup = make_stock_client(handler).fetch(["RL171482"])
    assert lookup.available and lookup.attempts == 2
    assert "malformed" in lookup.errors[0]


def test_always_malformed_is_unavailable_not_guessed(make_stock_client) -> None:
    """Never trust a broken answer: unavailable after the retries."""
    lookup = make_stock_client(lambda r: httpx.Response(200, content=b"<html>proxy error</html>")).fetch(["RL171482"])
    assert not lookup.available and lookup.unavailable == ["RL171482"] and lookup.readings == {}


def test_circuit_breaker_opens_skips_and_probes(sleeps) -> None:
    """3 failed lookups open the circuit; calls are skipped for the cool-down; then one probe goes through."""
    from app.services.stock_client import StockClient

    clock = {"t": 0.0}
    handler = fixture_handler(fail_first=9)  # 3 lookups x 3 attempts fail, then healthy
    client = StockClient("http://stock.test", transport=httpx.MockTransport(handler), sleep=sleeps.append,
                         circuit_failure_threshold=3, circuit_cooldown_s=30, monotonic=lambda: clock["t"])
    for _ in range(3):
        assert not client.fetch(["RL171482"]).available
    assert client.circuit_state()["open"] is True
    skipped = client.fetch(["RL171482"])
    assert skipped.attempts == 0 and "circuit open" in skipped.errors[0]
    assert handler.calls["n"] == 9  # no HTTP call while open
    clock["t"] = 31.0
    probe = client.fetch(["RL171482"])
    assert probe.available and client.circuit_state()["consecutive_failed_lookups"] == 0


def test_circuit_open_flag_wording(runtime: Runtime) -> None:
    """The flag says the call was skipped, not '0 attempts'."""
    from app.services.evaluation import evaluate_draft
    from app.services.stock_client import StockClient

    client = StockClient("http://stock.test", transport=httpx.MockTransport(fixture_handler(fail_first=999)),
                         sleep=lambda s: None, circuit_failure_threshold=1, circuit_cooldown_s=60)
    drafts = load_drafts(runtime.settings.drafts_path)
    evaluate_draft(runtime, drafts[0], client)
    second = evaluate_draft(runtime, drafts[1], client)
    assert second.flags[0].reason == ("stock unavailable after retries "
                                      "(stock API circuit open after repeated failures, call skipped)")


def test_one_bad_draft_does_not_stop_the_batch(runtime: Runtime, make_stock_client, monkeypatch) -> None:
    """An unexpected error in DQ-24103 is isolated, audited, and the draft is processed on the next run."""
    real = pipeline_module.evaluate_draft

    def flaky(rt, draft, client):
        """Fail only for DQ-24103."""
        if draft.draft_id == "DQ-24103":
            raise RuntimeError("simulated crash")
        return real(rt, draft, client)

    monkeypatch.setattr(pipeline_module, "evaluate_draft", flaky)
    drafts = load_drafts(runtime.settings.drafts_path)
    results = process_drafts(runtime, drafts, make_stock_client())
    by_id = {r.draft_id: r for r in results}
    assert by_id["DQ-24103"].status == "error" and by_id["DQ-24103"].outcome == "failed"
    assert sum(r.outcome == "stored" for r in results) == 8
    with runtime.session_factory() as s:
        assert s.get(Quote, "DQ-24103") is None
        assert s.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == "DQ-24103")).all() == ["draft.failed"]

    monkeypatch.setattr(pipeline_module, "evaluate_draft", real)
    again = {r.draft_id: r for r in process_drafts(runtime, drafts, make_stock_client())}
    assert again["DQ-24103"].outcome == "stored" and again["DQ-24103"].approver_id == "U05"


class _MissFirstGet:
    """Session proxy whose first ``get`` misses, as if another worker inserted right after our check."""

    def __init__(self, session):
        """Wrap a real session."""
        self._s, self._first = session, True

    def get(self, *args, **kwargs):
        """Return None once, then behave normally."""
        if self._first:
            self._first = False
            return None
        return self._s.get(*args, **kwargs)

    def __getattr__(self, name):
        """Delegate everything else."""
        return getattr(self._s, name)


def test_concurrent_insert_of_same_draft(runtime: Runtime, make_stock_client) -> None:
    """Two workers store DQ-24101 at once: the loser gets 'already_processed', not a crash or a twin."""
    draft = load_drafts(runtime.settings.drafts_path)[0]
    client = make_stock_client()
    with runtime.session_factory() as first:
        assert process_draft(runtime, first, draft, client).outcome == "stored"
    with runtime.session_factory() as second:
        result = process_draft(runtime, _MissFirstGet(second), draft, client)
    assert result.outcome == "already_processed"
    with runtime.session_factory() as s:
        assert len(s.scalars(select(Quote).where(Quote.draft_id == "DQ-24101")).all()) == 1
