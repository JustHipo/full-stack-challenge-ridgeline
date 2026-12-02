"""File: tests/test_end_to_end.py

Phase 7 end to end against the REAL mock stock API (``data-pack_platform/mock_stock_api.py`` started as a
subprocess on a free port, real HTTP): the healthy run, a flaky API (30% 503s), a dead API, a slow API
(timeouts), and the whole human flow through the HTTP API. Never touches ports 8000/8080/8100/8180.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from typing import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.runtime import Runtime, build_runtime
from app.core.settings import DATA_PACK, Settings
from app.main import attach_stock_client, create_app
from app.services.drafts import load_drafts
from app.services.outputs import build_routing_results
from app.services.pipeline import process_drafts
from tests.test_pipeline_output import EXPECTED

MOCK = DATA_PACK / "mock_stock_api.py"


def free_port() -> int:
    """Ask the OS for a free TCP port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class MockServer:
    """The data pack's mock stock API in a subprocess."""

    def __init__(self, failure_rate: float = 0.0, latency_ms: int = 0) -> None:
        """Start it and wait until it answers (any HTTP status counts as up)."""
        self.port = free_port()
        env = {**os.environ, "PORT": str(self.port), "MOCK_FAILURE_RATE": str(failure_rate),
               "MOCK_LATENCY_MS": str(latency_ms)}
        self.proc = subprocess.Popen([sys.executable, str(MOCK)], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                httpx.get(f"{self.url}/v1/health", timeout=5)
                return
            except httpx.HTTPError:
                time.sleep(0.05)
        self.stop()
        raise RuntimeError("mock stock API did not start")

    @property
    def url(self) -> str:
        """Base URL."""
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        """Terminate the subprocess."""
        self.proc.terminate()
        self.proc.wait(timeout=5)


@pytest.fixture
def mock_server(request) -> Iterator[MockServer]:
    """Parametrize with (failure_rate, latency_ms); default healthy and fast."""
    failure_rate, latency_ms = getattr(request, "param", (0.0, 0))
    server = MockServer(failure_rate, latency_ms)
    yield server
    server.stop()


def e2e_runtime(settings: Settings, server_url: str, **stock: float) -> Runtime:
    """Runtime pointed at the real mock, with fast backoff so the suite stays quick."""
    custom = settings.model_copy(update={"stock_api_url": server_url, "stock_backoff_base_s": 0.01,
                                         "stock_backoff_max_s": 0.05, **stock})
    rt = build_runtime(custom, rebuild_reporting=True)
    attach_stock_client(rt)
    return rt


def as_tuples(results) -> list[tuple]:
    """routing_results entries as comparable tuples."""
    return [(e["draft_id"], e["status"], e["net_total"], e["effective_discount_pct"], e["approver_id"],
             e["specialist_review_flags"], e["duplicate_of"]) for e in build_routing_results(results)]


def test_healthy_api_produces_expected_routing(settings: Settings, mock_server: MockServer) -> None:
    """Real HTTP, no failures: exactly the table in docs/decisions.md §4."""
    rt = e2e_runtime(settings, mock_server.url)
    try:
        results = process_drafts(rt, load_drafts(rt.settings.drafts_path), rt.extras["stock_client"])
        assert as_tuples(results) == EXPECTED
    finally:
        rt.close()


@pytest.mark.parametrize("mock_server", [(0.3, 0)], indirect=True)
def test_flaky_api_is_absorbed_by_retries(settings: Settings, mock_server: MockServer) -> None:
    """30% of calls fail with 503; 10 attempts make a full miss ~6 in a million: same table as healthy."""
    rt = e2e_runtime(settings, mock_server.url, stock_max_attempts=10)
    try:
        results = process_drafts(rt, load_drafts(rt.settings.drafts_path), rt.extras["stock_client"])
        assert as_tuples(results) == EXPECTED
    finally:
        rt.close()


@pytest.mark.parametrize("mock_server", [(1.0, 0)], indirect=True)
def test_dead_api_flags_every_quote_but_routes_them(settings: Settings, mock_server: MockServer) -> None:
    """100% 503: every stored quote flagged 'stock unavailable after retries', routing unchanged, fast."""
    rt = e2e_runtime(settings, mock_server.url)
    started = time.monotonic()
    try:
        results = process_drafts(rt, load_drafts(rt.settings.drafts_path), rt.extras["stock_client"])
    finally:
        rt.close()
    elapsed = time.monotonic() - started
    got = build_routing_results(results)
    expected_routing = [(e[0], e[1], e[4]) for e in EXPECTED]
    assert [(e["draft_id"], e["status"], e["approver_id"]) for e in got] == expected_routing
    for entry in got:
        if entry["status"] != "duplicate":
            assert entry["specialist_review_flags"][0]["line"] is None
            assert entry["specialist_review_flags"][0]["reason"].startswith("stock unavailable after retries")
    assert elapsed < 10  # circuit breaker: only the first 3 drafts pay for retries


@pytest.mark.parametrize("mock_server", [(0.0, 800)], indirect=True)
def test_slow_api_times_out_and_is_marked_unavailable(settings: Settings, mock_server: MockServer) -> None:
    """800 ms latency vs a 0.2 s timeout: timeouts are retried, then 'unavailable'; nothing hangs."""
    rt = e2e_runtime(settings, mock_server.url, stock_timeout_s=0.2, stock_max_attempts=2)
    try:
        lookup = rt.extras["stock_client"].fetch(["RL171482"])
    finally:
        rt.close()
    assert not lookup.available and lookup.attempts == 2
    assert all("timeout" in e for e in lookup.errors)


def test_api_flow_end_to_end(settings: Settings, mock_server: MockServer) -> None:
    """HTTP all the way: process, specialist sign-off, backup approver, audit, results file."""
    rt = e2e_runtime(settings, mock_server.url)
    with TestClient(create_app(runtime=rt)) as api:
        run = api.post("/pipeline/run", params={"fresh": True}).json()
        assert sorted(set(run["outcomes"].values())) == ["duplicate", "stored"]
        assert api.post("/quotes/DQ-24109/approve", headers={"X-User-Id": "S01"}).json()["status"] == "pending_approver"
        assert api.post("/quotes/DQ-24109/approve", headers={"X-User-Id": "U02"}).status_code == 403
        done = api.post("/quotes/DQ-24109/approve", headers={"X-User-Id": "U04"}, json={"comment": "ok"}).json()
        assert done["status"] == "approved"
        actors = [e["actor"] for e in api.get("/audit", params={"entity_id": "DQ-24109"},
                                               headers={"X-User-Id": "U05"}).json()]
        assert actors[-4:] == ["S01", "S01", "U04", "U04"]
        written = json.loads((rt.settings.outputs_dir / "routing_results.json").read_text())
        assert [e["draft_id"] for e in written] == [e[0] for e in EXPECTED]
        assert api.get("/stock-api/health").json()["reachable"] is True
