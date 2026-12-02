"""File: app/core/clock.py

Processing clock (D-11, T-16). The sample run is pinned to 2026-10-12 09:30 Central so results are
reproducible; ``RQA_NOW=system`` switches to the real clock. "Today" is always computed in the rules'
timezone (America/Chicago), never in the server's local zone.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app.core.logging import traced


class Clock:
    """Gives the current time and date for a configured instant (or the system clock) in a timezone."""

    @traced("Builds the processing clock from an ISO timestamp or 'system'", level=logging.DEBUG)
    def __init__(self, now_setting: str, tz_name: str = "America/Chicago") -> None:
        """Store the timezone and parse the fixed instant, if any."""
        self.tz = ZoneInfo(tz_name)
        self._fixed: datetime | None = None
        if now_setting.strip().lower() != "system":
            self._fixed = parse_datetime(now_setting)

    @property
    @traced("Tells whether the clock is pinned to a configured instant", level=logging.DEBUG)
    def is_fixed(self) -> bool:
        """True when the clock is pinned to a configured instant."""
        return self._fixed is not None

    @traced("Returns the current instant in the rules' timezone", level=logging.DEBUG)
    def now(self) -> datetime:
        """Return now, timezone-aware, expressed in the rules' timezone."""
        instant = self._fixed or datetime.now(timezone.utc)
        return instant.astimezone(self.tz)

    @traced("Returns today's date in the rules' timezone", level=logging.DEBUG)
    def today(self) -> date:
        """Return today's calendar date in the rules' timezone."""
        return self.now().date()


@traced("Parses an ISO 8601 timestamp and requires a timezone offset", level=logging.DEBUG)
def parse_datetime(value: str) -> datetime:
    """Parse ``value``; naive timestamps are rejected because they are ambiguous (T-16)."""
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp without timezone offset: {value!r}")
    return parsed


@traced("Computes the age in hours between two instants", level=logging.DEBUG)
def hours_between(earlier: datetime, later: datetime) -> float:
    """Return ``later - earlier`` in hours (negative if ``earlier`` is in the future)."""
    return (later - earlier).total_seconds() / 3600.0
