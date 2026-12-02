"""File: app/api/demo.py

Serves the demo page (``/demo``, plain HTML + JavaScript, no framework, D-02) and the metrics endpoint.
The page only calls the same public API Swagger shows; it holds no business logic.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import get_identity, get_runtime, get_session
from app.core.identity import Identity
from app.core.logging import traced
from app.core.runtime import Runtime
from app.services.metrics import summary

STATIC = Path(__file__).resolve().parents[1] / "static"
router = APIRouter()


@router.get("/", include_in_schema=False)
@traced("Redirects the root URL to the demo page")
def root() -> RedirectResponse:
    """/ -> /demo."""
    return RedirectResponse("/demo")


@router.get("/demo", include_in_schema=False)
@traced("Serves the demo page")
def demo_page() -> FileResponse:
    """Return app/static/demo.html."""
    return FileResponse(STATIC / "demo.html", media_type="text/html")


@router.get("/metrics", tags=["monitoring"], summary="Draft-to-approval times, queues and stock API health")
@traced("Returns the monitoring summary")
def metrics(identity: Identity = Depends(get_identity), runtime: Runtime = Depends(get_runtime),
            session: Session = Depends(get_session)) -> dict[str, Any]:
    """Needs X-User-Id. Computed from quotes and the audit log."""
    return summary(session, runtime.clock.now())
