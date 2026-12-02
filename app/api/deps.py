"""File: app/api/deps.py

FastAPI dependencies: give each request the process Runtime and a database session.
"""
from __future__ import annotations

import logging
from typing import Iterator

from fastapi import Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.logging import traced
from app.core.identity import Identity, ReportingIdentityProvider
from app.core.runtime import Runtime


@traced("Returns the process Runtime stored on app.state", level=logging.DEBUG)
def get_runtime(request: Request) -> Runtime:
    """Dependency: the Runtime built at startup."""
    return request.app.state.runtime


@traced("Opens an app store session for one request", level=logging.DEBUG)
def get_session(request: Request) -> Iterator[Session]:
    """Dependency: a session closed when the request ends."""
    runtime: Runtime = request.app.state.runtime
    session = runtime.session_factory()
    try:
        yield session
    finally:
        session.close()


@traced("Identifies the caller from the X-User-Id header (stub for SSO)")
def get_identity(
    request: Request,
    x_user_id: str | None = Header(default=None, description="User id from approvers.csv, e.g. S02, U01, U04, U05"),
) -> Identity:
    """401 without the header, 403 for an id that is not in approvers.csv (D-13)."""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="X-User-Id header required")
    runtime: Runtime = request.app.state.runtime
    provider = runtime.extras.get("identity_provider") or ReportingIdentityProvider(runtime.reporting)
    identity = provider.resolve(x_user_id)
    if identity is None:
        raise HTTPException(status_code=403, detail=f"unknown user {x_user_id}")
    return identity
