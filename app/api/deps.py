"""File: app/api/deps.py

FastAPI dependencies: give each request the process Runtime and a database session.
"""
from __future__ import annotations

import logging
from typing import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.logging import traced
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
