"""File: app/services/metrics.py

Operational metrics (Part 4 "what you would monitor"): quotes by status and tier, flagged share, time
from draft to approval (the number the whole project is about: 4 to 6 hour waits today), what is still
waiting and for how long, and stock API health as seen by the pipeline (retries, unavailability).
In production these become Prometheus/OpenTelemetry metrics with alerts; here they are computed on read.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import traced
from app.db.app_store import AuditEvent, Quote


@traced("Computes minutes between two instants")
def minutes(start: datetime, end: datetime) -> float:
    """Return (end - start) in minutes, one decimal."""
    return round((end - start).total_seconds() / 60, 1)


@traced("Summarizes a list of durations (count, average, median, max)")
def describe(values: list[float]) -> dict[str, float | int | None]:
    """Return basic stats, None when there is nothing to describe."""
    if not values:
        return {"count": 0, "avg": None, "median": None, "max": None}
    return {"count": len(values), "avg": round(sum(values) / len(values), 1),
            "median": round(median(values), 1), "max": max(values)}


@traced("Builds the metrics summary from quotes and the audit log")
def summary(session: Session, now: datetime) -> dict[str, Any]:
    """Return counts, draft-to-approval times, waiting ages and stock API stats."""
    quotes = list(session.scalars(select(Quote)).all())
    to_approval, to_specialist, waiting = [], [], []
    for q in quotes:
        decided = [s.decided_at for s in q.steps if s.status == "approved" and s.decided_at]
        if q.status == "approved" and decided:
            to_approval.append(minutes(q.draft_created_at, max(decided)))
        spec = next((s for s in q.steps if s.kind == "specialist" and s.decided_at), None)
        if spec:
            to_specialist.append(minutes(q.draft_created_at, spec.decided_at))
        if q.status in {"pending_specialist", "pending_approver"}:
            waiting.append({"draft_id": q.draft_id, "status": q.status, "waiting_on": q.approver_id
                            if q.status == "pending_approver" else "specialist pool",
                            "minutes_since_draft": minutes(q.draft_created_at, now)})
    created = session.scalars(select(AuditEvent).where(AuditEvent.action == "quote.created")).all()
    attempts = [int((e.details or {}).get("stock_attempts", 0)) for e in created]
    duplicates = session.scalars(select(AuditEvent).where(AuditEvent.action == "draft.duplicate_detected")).all()
    return {
        "as_of": now.isoformat(),
        "quotes_by_status": dict(Counter(q.status for q in quotes)),
        "quotes_by_tier": dict(Counter(q.tier for q in quotes)),
        "quotes_with_specialist_flags": sum(1 for q in quotes if q.flags),
        "duplicates_detected": len(duplicates),
        "minutes_draft_to_final_approval": describe(to_approval),
        "minutes_draft_to_specialist_signoff": describe(to_specialist),
        "waiting_now": sorted(waiting, key=lambda w: -w["minutes_since_draft"]),
        "stock_api": {"calls_needing_retry": sum(1 for a in attempts if a > 1),
                      "quotes_with_stock_unavailable": sum(1 for q in quotes for f in q.flags if f.code == "stock_unavailable"),
                      "total_attempts": sum(attempts)},
    }
