"""File: app/services/audit.py

Append-only audit log (R-16): who, what, when, and before/after values. Every state change in the
service goes through ``record``. ``at`` uses the processing clock so the sample run is reproducible; the
real wall-clock time is kept in ``details.wall_clock`` (D-22). Nothing updates or deletes audit rows.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import traced
from app.db.app_store import AuditEvent

SYSTEM_ACTOR = "system:pipeline"


@traced("Appends one audit event (who, what, when, before, after)")
def record(
    session: Session, *, at: datetime, actor: str, action: str, entity_type: str, entity_id: str,
    before: dict[str, Any] | None = None, after: dict[str, Any] | None = None, details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add the event to the session (committed with the change it describes)."""
    event = AuditEvent(
        at=at, actor=actor, action=action, entity_type=entity_type, entity_id=entity_id, before=before,
        after=after, details={**(details or {}), "wall_clock": datetime.now(timezone.utc).isoformat()},
    )
    session.add(event)
    return event


@traced("Lists audit events, optionally for one entity, oldest first")
def list_events(session: Session, entity_id: str | None = None, limit: int = 500) -> list[AuditEvent]:
    """Return audit events in insertion order."""
    query = select(AuditEvent).order_by(AuditEvent.id)
    if entity_id:
        query = query.where(AuditEvent.entity_id == entity_id)
    return list(session.scalars(query.limit(limit)).all())


@traced("Checks whether an audit event with this action already exists for an entity")
def has_event(session: Session, entity_id: str, action: str) -> bool:
    """Used to keep re-runs idempotent (no repeated duplicate-detected events)."""
    return session.scalar(
        select(AuditEvent.id).where(AuditEvent.entity_id == entity_id, AuditEvent.action == action).limit(1)
    ) is not None


@traced("Converts an audit event to a JSON-ready dict")
def event_to_dict(event: AuditEvent) -> dict[str, Any]:
    """Return the event as plain JSON types."""
    return {
        "id": event.id, "at": event.at.isoformat(), "actor": event.actor, "action": event.action,
        "entity_type": event.entity_type, "entity_id": event.entity_id, "before": event.before,
        "after": event.after, "details": event.details,
    }
