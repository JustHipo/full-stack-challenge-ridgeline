"""File: tests/test_stock_client.py

Phase 2: stock client reliability (R-17, T-08 to T-11): retries with backoff and capped retry_after,
exhaustion marks parts unavailable (never raises, never guesses), 404s are answers, timeouts are retried,
batching, staleness, out of stock everywhere and quantity coverage.
"""
from __future__ import annotations

from decimal import Decimal

import httpx

from app.core.clock import parse_datetime
from tests.conftest import fixture_handler

NOW = parse_datetime("2026-10-12T09:30:00-05:00")


def test_success_first_try(make_stock_client, sleeps) -> None:
    """Healthy API: one attempt, no waiting."""
    lookup = make_stock_client().fetch(["RL171482", "RL120374"])
    assert lookup.available and lookup.attempts == 1 and sleeps == []
    assert "RL171482" in lookup.readings
    assert lookup.not_found == ["RL120374"]


def test_503_then_success_retries_with_capped_retry_after(make_stock_client, sleeps) -> None:
    """T-11: two 503s (retry_after 2 s) then 200: three attempts, waits capped at 2 s."""
    handler = fixture_handler(fail_first=2)
    lookup = make_stock_client(handler).fetch(["RL171482"])
    assert lookup.available and lookup.attempts == 3
    assert sleeps == [2.0, 2.0]
    assert handler.calls["n"] == 3


def test_retries_exhausted_marks_unavailable(make_stock_client, sleeps) -> None:
    """R-17: when every attempt fails the parts are 'unavailable', nothing raises."""
    lookup = make_stock_client(fixture_handler(fail_first=99)).fetch(["RL171482", "RL110322"])
    assert not lookup.available
    assert lookup.attempts == 3
    assert lookup.unavailable == ["RL171482", "RL110322"]
    assert len(lookup.errors) == 3 and len(sleeps) == 2


def test_backoff_without_retry_after_is_exponential(make_stock_client) -> None:
    """0.25, 0.5, 1.0, 2.0 then capped at 2.0."""
    client = make_stock_client()
    assert [client.backoff_delay(a, None) for a in range(1, 6)] == [0.25, 0.5, 1.0, 2.0, 2.0]
    assert client.backoff_delay(1, 10.0) == 2.0


def test_timeout_is_retried(make_stock_client, sleeps) -> None:
    """A timeout counts as a failed attempt and is retried."""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """Time out once, then delegate to the fixture."""
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return fixture_handler()(request)

    lookup = make_stock_client(handler).fetch(["RL171482"])
    assert lookup.available and lookup.attempts == 2 and sleeps == [0.25]


def test_client_error_is_not_retried(make_stock_client, sleeps) -> None:
    """D-10: a 400 is a bug on our side, not worth retrying: unavailable after one attempt."""
    lookup = make_stock_client(lambda r: httpx.Response(400, json={"error": "bad"})).fetch(["RL171482"])
    assert not lookup.available and lookup.attempts == 1 and sleeps == []


def test_more_than_50_parts_are_batched(make_stock_client) -> None:
    """The API takes at most 50 parts per call."""
    handler = fixture_handler()
    parts = [f"RLX{i:05d}" for i in range(120)]
    lookup = make_stock_client(handler).fetch(parts)
    assert handler.calls["n"] == 3
    assert len(lookup.not_found) == 120


def test_stale_out_of_stock_not_found_and_coverage(make_stock_client) -> None:
    """T-08, T-09, T-10, T-17 evaluated against the sample clock."""
    from app.services.stock_client import evaluate_stock

    lookup = make_stock_client().fetch(["RL107944", "RL110322", "RL120374", "RL109071"])
    stale = evaluate_stock(lookup, "RL107944", NOW, 24)
    assert stale.status == "in_stock" and stale.stale and stale.age_hours == 49.5
    assert evaluate_stock(lookup, "RL110322", NOW, 24).status == "out_of_stock_everywhere"
    assert evaluate_stock(lookup, "RL120374", NOW, 24).status == "not_found"
    motors = evaluate_stock(lookup, "RL109071", NOW, 24, Decimal(40))
    assert motors.covers_quantity_total is True and motors.covers_quantity_single_warehouse is False


def test_unavailable_part_evaluates_as_unavailable(make_stock_client) -> None:
    """Exhausted retries -> status 'unavailable' (the flags service will say so)."""
    from app.services.stock_client import evaluate_stock

    lookup = make_stock_client(fixture_handler(fail_first=99)).fetch(["RL171482"])
    assert evaluate_stock(lookup, "RL171482", NOW, 24).status == "unavailable"


def test_draft_stock_endpoint(api) -> None:
    """GET /drafts/DQ-24109/stock shows the stale RL107944 on line 6."""
    body = api.get("/drafts/DQ-24109/stock").json()
    assert body["api_available"] is True
    line6 = next(ln for ln in body["lines"] if ln["line"] == 6)
    assert line6["stale"] is True and line6["age_hours"] == 49.5
