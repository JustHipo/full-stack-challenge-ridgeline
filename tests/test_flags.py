"""File: tests/test_flags.py

Phase 3: specialist review flags: low confidence (strictly below 0.85), stock not found / out everywhere
/ stale, stock unavailable after retries (one whole-quote flag), stale reporting export, expired contract.
"""
from __future__ import annotations

from app.core.runtime import Runtime
from app.services.drafts import load_drafts
from app.services.evaluation import evaluate_draft
from tests.conftest import fixture_handler


def _flags(runtime: Runtime, client, draft_id: str) -> list[tuple[int | None, str]]:
    """(line, code) pairs for a sample draft."""
    draft = next(d for d in load_drafts(runtime.settings.drafts_path) if d.draft_id == draft_id)
    return [(f.line, f.code) for f in evaluate_draft(runtime, draft, client).flags]


def test_low_confidence_and_stale_stock(runtime: Runtime, make_stock_client) -> None:
    """DQ-24109: line 3 at 0.79 and line 6 stale stock."""
    assert _flags(runtime, make_stock_client(), "DQ-24109") == [(3, "low_extraction_confidence"), (6, "stock_stale")]


def test_confidence_at_088_is_not_flagged(runtime: Runtime, make_stock_client) -> None:
    """T-14: DQ-24103 line 4 is 0.88: no confidence flag; line 3 is missing from the stock API."""
    assert _flags(runtime, make_stock_client(), "DQ-24103") == [(3, "stock_not_found")]


def test_out_of_stock_everywhere(runtime: Runtime, make_stock_client) -> None:
    """T-09: DQ-24108 line 1 (RL110322) is 0/0/0."""
    assert _flags(runtime, make_stock_client(), "DQ-24108") == [(1, "out_of_stock")]


def test_expired_contract_flag(runtime: Runtime, make_stock_client) -> None:
    """T-04: DQ-24107 line 1."""
    assert _flags(runtime, make_stock_client(), "DQ-24107") == [(1, "contract_expired")]


def test_stock_unavailable_is_one_whole_quote_flag(runtime: Runtime, make_stock_client) -> None:
    """R-17: retries exhausted -> {line: null, 'stock unavailable after retries'}; pricing still happens."""
    client = make_stock_client(fixture_handler(fail_first=99))
    draft = next(d for d in load_drafts(runtime.settings.drafts_path) if d.draft_id == "DQ-24101")
    ev = evaluate_draft(runtime, draft, client)
    assert [(f.line, f.code) for f in ev.flags] == [(None, "stock_unavailable")]
    assert ev.flags[0].reason.startswith("stock unavailable after retries")
    assert ev.status == "specialist_only"  # not blocked, not guessed


def test_stale_export_flags_every_quote(make_runtime, make_stock_client) -> None:
    """R-14: at 14:01 the export is 36.02 h old -> whole-quote flag."""
    rt = make_runtime(now="2026-10-12T14:01:00-05:00")
    assert _flags(rt, make_stock_client(), "DQ-24101")[0] == (None, "reporting_export_stale")
