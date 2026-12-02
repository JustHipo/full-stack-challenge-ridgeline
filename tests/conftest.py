"""File: tests/conftest.py

Shared fixtures. Every test gets its own temporary reporting DB and app store, the fixed sample clock
(2026-10-12 09:30 Central) and a stock client wired to an in-process fake of the stock API (httpx
MockTransport over stock_fixture.json), so tests never touch Juan's databases or ports.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.runtime import Runtime, build_runtime
from app.core.settings import DATA_PACK, Settings
from app.main import attach_stock_client, create_app
from app.services.stock_client import StockClient

STOCK_FIXTURE = json.loads((DATA_PACK / "stock_fixture.json").read_text())


def fixture_handler(fail_first: int = 0, status: int = 503) -> Callable[[httpx.Request], httpx.Response]:
    """Fake stock API: the first ``fail_first`` calls answer ``status``, then answers from the fixture."""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve /v1/health and /v1/stock like mock_stock_api.py does."""
        calls["n"] += 1
        if calls["n"] <= fail_first:
            return httpx.Response(status, json={"error": "service_unavailable", "retry_after_seconds": 2})
        if request.url.path == "/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        parts = [p for p in request.url.params.get("part_numbers", "").split(",") if p][:50]
        return httpx.Response(200, json={
            "items": [STOCK_FIXTURE[p] for p in parts if p in STOCK_FIXTURE],
            "not_found": [p for p in parts if p not in STOCK_FIXTURE],
        })

    handler.calls = calls  # type: ignore[attr-defined]
    return handler


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointing every file at a temporary folder (never var/ or var/claude/)."""
    return Settings(
        app_db_url=f"sqlite:///{tmp_path / 'app.sqlite'}",
        reporting_db_path=tmp_path / "reporting.sqlite",
        outputs_dir=tmp_path / "outputs",
        stock_api_url="http://stock.test",
        log_level="WARNING",
    )


@pytest.fixture
def runtime(settings: Settings) -> Iterator[Runtime]:
    """A Runtime built from the real data pack, closed after the test."""
    rt = build_runtime(settings, rebuild_reporting=True)
    yield rt
    rt.close()


@pytest.fixture
def sleeps() -> list[float]:
    """Collects the backoff delays the stock client would have slept."""
    return []


@pytest.fixture
def make_stock_client(sleeps: list[float]) -> Callable[..., StockClient]:
    """Factory for a StockClient backed by a fake transport; sleeping is recorded, not performed."""

    def factory(handler: Callable[[httpx.Request], httpx.Response] | None = None, **kwargs: float) -> StockClient:
        """Build the client (defaults: 3 attempts, 0.25 s base, 2 s cap)."""
        return StockClient(
            base_url="http://stock.test", transport=httpx.MockTransport(handler or fixture_handler()),
            sleep=sleeps.append, **kwargs,
        )

    return factory


@pytest.fixture
def api(runtime: Runtime, make_stock_client: Callable[..., StockClient]) -> Iterator[TestClient]:
    """TestClient over the app with the fake stock API attached."""
    runtime.extras["stock_client"] = make_stock_client()
    with TestClient(create_app(runtime=runtime)) as client:
        yield client


__all__ = ["attach_stock_client", "fixture_handler"]


@pytest.fixture
def make_runtime(settings: Settings, tmp_path: Path) -> Iterator[Callable[..., Runtime]]:
    """Factory: a Runtime over a COPY of the export with approvers.csv rows changed or the clock moved.

    ``approver_changes`` maps approver_id to the column values to override, e.g.
    ``{"U05": {"out_of_office_from": "2026-10-12", "out_of_office_to": "2026-10-13"}}``.
    """
    import csv
    import shutil

    built: list[Runtime] = []

    def factory(approver_changes: dict[str, dict[str, str]] | None = None, now: str | None = None) -> Runtime:
        """Copy the export, apply changes, build the Runtime."""
        export = tmp_path / f"export_{len(built)}"
        shutil.copytree(DATA_PACK / "reporting_db", export)
        if approver_changes:
            path = export / "approvers.csv"
            rows = list(csv.DictReader(path.open()))
            for row in rows:
                row.update(approver_changes.get(row["approver_id"], {}))
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
        custom = settings.model_copy(update={
            "reporting_export_dir": export,
            "reporting_db_path": tmp_path / f"reporting_{len(built)}.sqlite",
            "app_db_url": f"sqlite:///{tmp_path / f'app_{len(built)}.sqlite'}",
            **({"now": now} if now else {}),
        })
        rt = build_runtime(custom, rebuild_reporting=True)
        built.append(rt)
        return rt

    yield factory
    for rt in built:
        rt.close()
