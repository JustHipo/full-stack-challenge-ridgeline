"""File: app/core/runtime.py

Builds everything the service needs at startup (settings, rules, clock, reporting repository, app store)
into one ``Runtime`` object. The FastAPI app keeps it on ``app.state``; scripts and tests build their own.
If the reporting SQLite file is missing it is built from the CSV export (D-04).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import Clock
from app.core.logging import get_logger, setup_logging, traced
from app.core.rules import ApprovalRules, load_rules
from app.core.settings import Settings
from app.db.app_store import init_db, make_engine, make_session_factory
from app.db.reporting import ReportingRepository
from app.db.reporting_loader import build_reporting_db


@dataclass
class Runtime:
    """The wired-up service: one per process (or per test)."""

    settings: Settings
    rules: ApprovalRules
    clock: Clock
    reporting: ReportingRepository
    engine: Engine
    session_factory: sessionmaker[Session]
    extras: dict[str, Any] = field(default_factory=dict)

    @traced("Closes the reporting connection and disposes the app store engine")
    def close(self) -> None:
        """Release connections and anything registered in ``extras`` that has a close()."""
        for item in self.extras.values():
            closer = getattr(item, "close", None)
            if callable(closer):
                closer()
        self.reporting.close()
        self.engine.dispose()


@traced("Wires settings, rules, clock, reporting DB and app store into a Runtime")
def build_runtime(settings: Settings, rebuild_reporting: bool = False) -> Runtime:
    """Return a ready Runtime. ``rebuild_reporting`` reloads the CSV export even if the DB exists."""
    setup_logging(settings.log_level)
    rules = load_rules(settings.rules_path)
    clock = Clock(settings.now, rules.timezone)
    if rebuild_reporting or not settings.reporting_db_path.exists():
        build_reporting_db(settings.reporting_export_dir, settings.reporting_db_path)
    reporting = ReportingRepository(settings.reporting_db_path)
    engine = make_engine(settings.app_db_url)
    init_db(engine)
    get_logger().info(
        "[app/core/runtime.py] build_runtime: rules v%s from %s, clock %s (%s)",
        rules.version, rules.source_path, clock.now().isoformat(), "fixed" if clock.is_fixed else "system",
    )
    return Runtime(
        settings=settings, rules=rules, clock=clock, reporting=reporting,
        engine=engine, session_factory=make_session_factory(engine),
    )
