"""File: app/main.py

FastAPI application factory. Startup builds the Runtime (rules, clock, read-only reporting DB, app store,
stock client); shutdown releases it. Swagger UI is served at ``/docs`` and the demo page at ``/demo``.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.api import demo, pipeline, pricing, reference, review, routing, stock, system
from app.core.logging import traced
from app.core.runtime import Runtime, build_runtime
from app.core.settings import Settings, get_settings
from app.services.stock_client import StockClient


@traced("Creates the stock API client from settings and registers it on the Runtime")
def attach_stock_client(runtime: Runtime) -> StockClient:
    """Build the StockClient (R-17) and keep it in ``runtime.extras`` so it is closed on shutdown."""
    s = runtime.settings
    client = StockClient(
        base_url=s.stock_api_url, timeout_s=s.stock_timeout_s, max_attempts=s.stock_max_attempts,
        backoff_base_s=s.stock_backoff_base_s, backoff_max_s=s.stock_backoff_max_s,
        circuit_failure_threshold=s.stock_circuit_failure_threshold, circuit_cooldown_s=s.stock_circuit_cooldown_s,
    )
    runtime.extras["stock_client"] = client
    return client


@traced("Builds the FastAPI application with its routers and lifecycle")
def create_app(settings: Settings | None = None, runtime: Runtime | None = None) -> FastAPI:
    """Return the app. Tests pass their own ``settings`` or a prebuilt ``runtime``."""

    @asynccontextmanager
    @traced("Starts and stops the service runtime")
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Build the Runtime on startup (unless injected) and close it on shutdown."""
        rt = runtime or build_runtime(settings or get_settings())
        if "stock_client" not in rt.extras:
            attach_stock_client(rt)
        app.state.runtime = rt
        try:
            yield
        finally:
            rt.close()

    app = FastAPI(
        title="Ridgeline Quote Approvals",
        version="0.6.0",
        description=(
            "Prices draft quotes from the read-only reporting export, checks stock through the stock API "
            "and routes every quote for human approval. Rules: config/approval_rules.yaml. "
            "Decisions and traps: docs/decisions.md."
        ),
        lifespan=lifespan,
    )
    app.include_router(system.router)
    app.include_router(reference.router)
    app.include_router(pricing.router)
    app.include_router(stock.router)
    app.include_router(routing.router)
    app.include_router(pipeline.router)
    app.include_router(review.router)
    app.include_router(demo.router)
    return app


app = create_app()
