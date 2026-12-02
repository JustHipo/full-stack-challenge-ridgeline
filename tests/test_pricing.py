"""File: tests/test_pricing.py

Phase 2: pricing engine against the expected values in docs/decisions.md §4, plus the pricing traps
(T-04 expired contract, T-05 late contract row, T-06 effective vs proposed, T-12 truncation).
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.runtime import Runtime
from app.services.drafts import Draft, load_drafts
from app.services.money import display, truncate
from app.services.pricing import PricingError, price_draft

D = Decimal

# draft_id: (net_total display, effective_discount_pct display)  -- docs/decisions.md §4
EXPECTED = {
    "DQ-24101": ("435.23", "8.00"),
    "DQ-24102": ("132.46", "18.00"),
    "DQ-24103": ("728.80", "26.22"),
    "DQ-24104": ("2191.00", "30.00"),
    "DQ-24105": ("471.20", "5.00"),
    "DQ-24106": ("47652.00", "5.00"),
    "DQ-24107": ("456.54", "15.37"),
    "DQ-24108": ("1517.40", "10.00"),
    "DQ-24109": ("1409.85", "18.36"),
    "DQ-24110": ("132.46", "18.00"),
}


@pytest.fixture
def drafts(runtime: Runtime) -> dict[str, Draft]:
    """The 10 sample drafts by id."""
    return {d.draft_id: d for d in load_drafts(runtime.settings.drafts_path)}


@pytest.mark.parametrize("draft_id", list(EXPECTED))
def test_sample_draft_totals(runtime: Runtime, drafts: dict[str, Draft], draft_id: str) -> None:
    """Every sample draft prices to the hand-computed net total and effective discount."""
    priced = price_draft(runtime.reporting, drafts[draft_id], runtime.clock.today())
    assert (display(priced.net_total), display(priced.effective_discount_pct)) == EXPECTED[draft_id]


def test_expired_contract_uses_list_price_and_flags(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """T-04: C1003 / RL171482 contract expired 2025-12-31 -> list price + flag on line 1."""
    priced = price_draft(runtime.reporting, drafts["DQ-24107"], runtime.clock.today())
    line1 = priced.lines[0]
    assert line1.price_source == "list_contract_expired"
    assert line1.unit_price == line1.list_price
    assert [(f.line, f.code) for f in priced.flags] == [(1, "contract_expired")]
    # Other lines of the same draft still use their valid contract (RL159429 at 39.10).
    assert priced.lines[2].price_source == "contract" and priced.lines[2].unit_price == D("39.10")


def test_late_appended_contract_row_is_used(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """T-05: C1007 / RL178907 (9.53) sits near the end of the CSV and still applies."""
    priced = price_draft(runtime.reporting, drafts["DQ-24103"], runtime.clock.today())
    assert priced.lines[0].price_source == "contract"
    assert priced.lines[0].unit_price == D("9.53")


def test_effective_discount_beats_proposed(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """T-06: proposed 22% but contract prices push the effective discount over 25%."""
    priced = price_draft(runtime.reporting, drafts["DQ-24103"], runtime.clock.today())
    assert priced.proposed_discount_pct == D("22")
    assert priced.effective_discount_pct > D("25")


def test_truncation_not_rounding() -> None:
    """T-12: 1409.856 -> 1409.85 and 15.3765 -> 15.37 (rounding would give .86 / .38)."""
    assert truncate(D("1409.856")) == D("1409.85")
    assert truncate(D("15.37652")) == D("15.37")
    assert display(D("2191")) == "2191.00"


def test_exact_values_are_kept(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """Internally the total keeps every decimal (D-06)."""
    priced = price_draft(runtime.reporting, drafts["DQ-24109"], runtime.clock.today())
    assert priced.net_total == D("1409.856")


def test_unknown_customer_cannot_be_priced(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """A draft for a customer missing from the export is refused, not guessed."""
    bad = drafts["DQ-24101"].model_copy(update={"customer_id": "C9999"})
    with pytest.raises(PricingError):
        price_draft(runtime.reporting, bad, runtime.clock.today())


def test_unknown_part_is_flagged_and_left_out_of_totals(runtime: Runtime, drafts: dict[str, Draft]) -> None:
    """A part missing from the reporting DB is flagged for the specialist and not priced."""
    draft = drafts["DQ-24101"]
    lines = [ln.model_copy() for ln in draft.lines]
    lines[0] = lines[0].model_copy(update={"part_number": "RL000000"})
    priced = price_draft(runtime.reporting, draft.model_copy(update={"lines": lines}), runtime.clock.today())
    assert priced.lines[0].price_source == "missing"
    assert [(f.line, f.code) for f in priced.flags] == [(1, "part_not_in_reporting_db")]
    assert priced.list_total == sum(ln.line_list_total for ln in priced.lines[1:])


def test_pricing_endpoint(api) -> None:
    """GET /drafts/{id}/pricing returns exact and display values; 404 for an unknown draft."""
    body = api.get("/drafts/DQ-24107/pricing").json()
    assert D(body["net_total"]["exact"]) == D("456.544")
    assert body["net_total"]["display"] == "456.54"
    assert body["effective_discount_pct"]["display"] == "15.37"
    assert body["pricing_flags"][0]["code"] == "contract_expired"
    assert api.get("/drafts/DQ-00000/pricing").status_code == 404
    assert len(api.get("/drafts").json()) == 10
