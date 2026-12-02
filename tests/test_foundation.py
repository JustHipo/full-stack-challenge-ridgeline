"""File: tests/test_foundation.py

Phase 1: rules config validation and tier boundaries, clock and timezone, read-only reporting DB,
export age (T-13), out-of-office dates (T-01) and the system endpoints.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.core.clock import Clock
from app.core.rules import load_rules
from app.core.runtime import Runtime
from app.core.settings import Settings

D = Decimal


def test_rules_file_loads_with_three_tiers(runtime: Runtime) -> None:
    """The shipped YAML is valid and ordered most senior first."""
    assert [t.name for t in runtime.rules.tiers] == ["vp_sales", "regional_manager", "specialist_only"]
    assert runtime.rules.specialist_review.min_extraction_confidence == D("0.85")


@pytest.mark.parametrize(
    ("discount", "net", "expected"),
    [
        ("15", "24999.99", "specialist_only"),        # 15% or less AND under 25k
        ("15.0001", "100", "regional_manager"),       # just over 15%
        ("8", "25000", "regional_manager"),           # exactly 25k is "25,000 or more"
        ("25", "100", "regional_manager"),            # 25% is "up to 25%"
        ("25.01", "100", "vp_sales"),                 # over 25%
        ("30", "50000", "vp_sales"),                  # VP wins over the amount rule
    ],
)
def test_tier_boundaries(runtime: Runtime, discount: str, net: str, expected: str) -> None:
    """T-15: the policy's 'or less', 'over', 'under' and 'or more' edges."""
    tier, _ = runtime.rules.select_tier(D(discount), D(net))
    assert tier.name == expected


def test_invalid_rules_are_rejected(tmp_path: Path) -> None:
    """A last tier with conditions (no default) refuses to load."""
    raw = yaml.safe_load(Path("config/approval_rules.yaml").read_text())
    raw["tiers"] = raw["tiers"][:2]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError):
        load_rules(bad)


def test_missing_rules_file_is_a_clear_error(tmp_path: Path) -> None:
    """A missing file says so."""
    with pytest.raises(ValueError, match="not found"):
        load_rules(tmp_path / "nope.yaml")


def test_clock_is_central_time() -> None:
    """T-16: 2026-10-13 03:00 UTC is still 2026-10-12 in Chicago."""
    clock = Clock("2026-10-13T03:00:00+00:00", "America/Chicago")
    assert clock.today() == date(2026, 10, 12)
    assert clock.now().utcoffset().total_seconds() == -5 * 3600


def test_naive_clock_is_rejected() -> None:
    """A timestamp without offset is ambiguous."""
    with pytest.raises(ValueError):
        Clock("2026-10-12T09:30:00")


def test_reporting_db_is_read_only(runtime: Runtime) -> None:
    """R-19: the service cannot write to the reporting database."""
    with pytest.raises(sqlite3.OperationalError):
        runtime.reporting._conn.execute("UPDATE products SET list_price = '0'")


def test_reporting_loaded_every_table(runtime: Runtime) -> None:
    """All four tables come through with the expected sizes."""
    assert len(runtime.reporting.list_customers()) == 10
    assert len(runtime.reporting.list_approvers()) == 8
    assert runtime.reporting.get_product("RL171482") is not None


def test_export_age_is_31_5_hours_and_not_stale(runtime: Runtime) -> None:
    """T-13: exported 2026-10-11 02:00 CDT, now 2026-10-12 09:30 CDT."""
    info = runtime.reporting.export_info(runtime.clock.now(), 36)
    assert info.age_hours == 31.5
    assert info.stale is False


def test_export_becomes_stale_after_36_hours(settings: Settings) -> None:
    """Same export, clock moved to 2026-10-12 14:01 Central: 36.02 h, stale."""
    from app.core.runtime import build_runtime

    late = settings.model_copy(update={"now": "2026-10-12T14:01:00-05:00"})
    rt = build_runtime(late, rebuild_reporting=True)
    try:
        assert rt.reporting.export_info(rt.clock.now(), 36).stale is True
    finally:
        rt.close()


def test_tom_becker_is_out_of_office_on_processing_day(runtime: Runtime) -> None:
    """T-01: U02 is out 2026-10-12..16 inclusive; back on the 17th."""
    tom = runtime.reporting.get_approver("U02")
    assert tom.is_out_of_office(date(2026, 10, 12))
    assert tom.is_out_of_office(date(2026, 10, 16))
    assert not tom.is_out_of_office(date(2026, 10, 17))
    assert runtime.reporting.get_approver("U05").backup_approver_id is None


def test_health_and_system_info(api) -> None:
    """System endpoints answer and show the fixed clock and export age."""
    assert api.get("/health").json() == {"status": "ok"}
    info = api.get("/system/info").json()
    assert info["clock"]["now"] == "2026-10-12T09:30:00-05:00"
    assert info["clock"]["mode"] == "fixed"
    assert info["reporting_export"]["age_hours"] == 31.5
    assert info["reporting_export"]["stale"] is False
    assert info["reporting_export"]["read_only"] is True
