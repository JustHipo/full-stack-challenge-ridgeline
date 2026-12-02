"""File: app/services/flags.py

Specialist review flags (R-04, R-11 to R-14, T-08 to T-11, T-13, T-14). A flag never blocks a quote:
it tells the specialist what to confirm before the quote moves on. ``line`` is None when the flag is
about the whole quote (export too old, stock API unavailable after retries, approver out with no backup).
The wording of ``reason`` is what appears in ``routing_results.json``.
"""
from __future__ import annotations

import logging
from decimal import Decimal

from app.core.logging import traced
from app.core.rules import ApprovalRules
from app.db.reporting import ExportInfo
from app.services.pricing import LineFlag, PricedDraft
from app.services.stock_client import StockCheck, StockLookup


@traced("Flags lines whose extraction confidence is below the configured minimum", level=logging.DEBUG)
def confidence_flags(priced: PricedDraft, minimum: Decimal) -> list[LineFlag]:
    """R-11: strictly below the minimum (0.85 itself is fine)."""
    return [
        LineFlag(ln.line, "low_extraction_confidence", f"extraction confidence {ln.extraction_confidence}")
        for ln in priced.lines if ln.extraction_confidence < minimum
    ]


@traced("Flags stock problems: unavailable after retries, not found, out everywhere, stale", level=logging.DEBUG)
def stock_flags(lookup: StockLookup, checks: dict[int, StockCheck], max_age_hours: Decimal) -> list[LineFlag]:
    """R-12, R-13, R-17. Unavailability is ONE whole-quote flag, not one per line."""
    flags: list[LineFlag] = []
    if lookup.unavailable:
        detail = (f"{lookup.attempts} attempts" if lookup.attempts
                  else "stock API circuit open after repeated failures, call skipped")
        flags.append(LineFlag(None, "stock_unavailable", f"stock unavailable after retries ({detail})"))
    for line, check in sorted(checks.items()):
        if check.status == "not_found":
            flags.append(LineFlag(line, "stock_not_found", f"part {check.part_number} not found in stock API"))
        elif check.status == "out_of_stock_everywhere":
            flags.append(LineFlag(line, "out_of_stock", f"part {check.part_number} out of stock in all warehouses"))
        if check.stale:
            flags.append(LineFlag(line, "stock_stale",
                                  f"stock reading {check.age_hours}h old (as of {check.as_of}), over {max_age_hours}h"))
    return flags


@traced("Flags the whole quote when the reporting export is older than allowed", level=logging.DEBUG)
def export_flags(export: ExportInfo) -> list[LineFlag]:
    """R-14 / T-13: prices must be confirmed when the nightly export is stale."""
    if not export.stale:
        return []
    return [LineFlag(None, "reporting_export_stale",
                     f"reporting export {export.age_hours}h old (exported {export.exported_at.isoformat()}), "
                     f"over {export.max_age_hours:g}h; prices must be confirmed")]


@traced("Collects every specialist review flag for a quote in a stable order")
def collect_flags(
    priced: PricedDraft, lookup: StockLookup, checks: dict[int, StockCheck], export: ExportInfo,
    routing_flags: list[LineFlag], rules: ApprovalRules,
) -> list[LineFlag]:
    """Whole-quote flags first, then by line; pricing, confidence and stock flags together."""
    review = rules.specialist_review
    flags = (
        export_flags(export)
        + routing_flags
        + priced.flags
        + confidence_flags(priced, review.min_extraction_confidence)
        + stock_flags(lookup, checks, review.stock_max_age_hours)
    )
    order = {"reporting_export_stale": 0, "stock_unavailable": 1}
    return sorted(flags, key=lambda f: (f.line is not None, f.line or 0, order.get(f.code, 9)))
