"""File: app/services/pricing.py

Pricing engine (R-02 to R-06). Prices come only from the reporting database:

1. Contract price when the customer has one valid today (valid_from <= today <= valid_to), else list price.
2. A contract that exists but has expired: list price and a specialist flag on the line (T-04).
3. The draft's proposed discount is applied on top of the line price (contract or list).
4. Effective discount = 1 - net total / total at list price; routing uses this, never the proposed
   discount (T-06).

Everything stays exact (Decimal); truncation to 2 decimals happens only for display (D-06).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.logging import traced
from app.db.reporting import ContractPrice, Customer, ReportingRepository
from app.services.drafts import Draft, DraftLine
from app.services.money import ZERO, apply_discount, display, effective_discount_pct


class PricingError(ValueError):
    """The draft cannot be priced at all (e.g. unknown customer)."""


@dataclass
class LineFlag:
    """A specialist review reason; ``line`` None means the whole quote."""

    line: int | None
    code: str
    reason: str


@dataclass
class PricedLine:
    """One line after pricing; prices are None when the part is not in the reporting DB."""

    line: int
    part_number: str
    description: str
    quantity: Decimal
    unit: str
    extraction_confidence: Decimal
    product_found: bool
    product_status: str | None
    replaced_by: str | None
    list_price: Decimal | None
    contract_price: Decimal | None
    contract_valid_to: date | None
    price_source: str  # contract | list | list_contract_expired | missing
    unit_price: Decimal | None
    net_unit_price: Decimal | None
    line_list_total: Decimal | None
    line_net_total: Decimal | None
    flags: list[LineFlag] = field(default_factory=list)


@dataclass
class PricedDraft:
    """A draft after pricing, with exact totals."""

    draft_id: str
    rfq_id: str
    customer: Customer
    proposed_discount_pct: Decimal
    pricing_date: date
    lines: list[PricedLine]
    list_total: Decimal
    net_total: Decimal
    effective_discount_pct: Decimal
    flags: list[LineFlag] = field(default_factory=list)


@traced("Chooses the contract row valid today (newest valid_from wins) or reports it expired", level=logging.DEBUG)
def choose_contract(rows: list[ContractPrice], today: date) -> tuple[ContractPrice | None, ContractPrice | None]:
    """Return (valid_row, expired_row). Rows that start in the future are neither (list price, no flag)."""
    valid = [r for r in rows if r.is_valid_on(today)]
    if valid:
        return max(valid, key=lambda r: r.valid_from), None
    expired = [r for r in rows if r.valid_to < today]
    return None, (max(expired, key=lambda r: r.valid_to) if expired else None)


@traced("Prices one draft line from the reporting database", level=logging.DEBUG)
def price_line(
    repo: ReportingRepository, customer_id: str, draft_line: DraftLine, discount_pct: Decimal,
    today: date, flag_expired_contract: bool = True,
) -> PricedLine:
    """Return the priced line with its source (contract or list) and any pricing flag."""
    product = repo.get_product(draft_line.part_number)
    base = dict(
        line=draft_line.line, part_number=draft_line.part_number, description=draft_line.description,
        quantity=draft_line.quantity, unit=draft_line.unit, extraction_confidence=draft_line.extraction_confidence,
    )
    if product is None:
        return PricedLine(
            **base, product_found=False, product_status=None, replaced_by=None, list_price=None,
            contract_price=None, contract_valid_to=None, price_source="missing", unit_price=None,
            net_unit_price=None, line_list_total=None, line_net_total=None,
            flags=[LineFlag(draft_line.line, "part_not_in_reporting_db",
                            f"part {draft_line.part_number} not found in the reporting database; not priced")],
        )

    flags: list[LineFlag] = []
    valid, expired = choose_contract(repo.get_contract_prices(customer_id, draft_line.part_number), today)
    if valid is not None:
        unit_price, source, contract_price, contract_to = valid.contract_price, "contract", valid.contract_price, valid.valid_to
    else:
        unit_price, source, contract_price, contract_to = product.list_price, "list", None, None
        if expired is not None:
            source, contract_price, contract_to = "list_contract_expired", expired.contract_price, expired.valid_to
            if flag_expired_contract:
                flags.append(LineFlag(
                    draft_line.line, "contract_expired",
                    f"contract price {expired.contract_price} expired on {expired.valid_to.isoformat()}; list price used",
                ))
    if product.status != "active":
        replacement = f", replaced by {product.replaced_by}" if product.replaced_by else ""
        flags.append(LineFlag(draft_line.line, "product_not_active", f"product status {product.status}{replacement}"))

    net_unit = apply_discount(unit_price, discount_pct)
    return PricedLine(
        **base, product_found=True, product_status=product.status, replaced_by=product.replaced_by,
        list_price=product.list_price, contract_price=contract_price, contract_valid_to=contract_to,
        price_source=source, unit_price=unit_price, net_unit_price=net_unit,
        line_list_total=product.list_price * draft_line.quantity, line_net_total=net_unit * draft_line.quantity,
        flags=flags,
    )


@traced("Prices a whole draft: contract/list per line, discount, totals and effective discount")
def price_draft(repo: ReportingRepository, draft: Draft, today: date, flag_expired_contract: bool = True) -> PricedDraft:
    """Return the priced draft; raises PricingError when the customer is unknown."""
    customer = repo.get_customer(draft.customer_id)
    if customer is None:
        raise PricingError(f"customer {draft.customer_id} not found in the reporting database")
    lines = [
        price_line(repo, customer.customer_id, ln, draft.proposed_discount_pct, today, flag_expired_contract)
        for ln in draft.lines
    ]
    priced = [ln for ln in lines if ln.product_found]
    list_total = sum((ln.line_list_total for ln in priced), ZERO)  # type: ignore[misc]
    net_total = sum((ln.line_net_total for ln in priced), ZERO)  # type: ignore[misc]
    return PricedDraft(
        draft_id=draft.draft_id, rfq_id=draft.rfq_id, customer=customer,
        proposed_discount_pct=draft.proposed_discount_pct, pricing_date=today, lines=lines,
        list_total=list_total, net_total=net_total,
        effective_discount_pct=effective_discount_pct(net_total, list_total),
        flags=[f for ln in lines for f in ln.flags],
    )


@traced("Builds the exact and truncated display versions of one amount", level=logging.DEBUG)
def money_pair(value: Decimal | None, places: int = 2) -> dict[str, str | None]:
    """Return {'exact': '1409.856', 'display': '1409.85'} (None stays None)."""
    return {"exact": None if value is None else str(value), "display": display(value, places)}


@traced("Serializes a priced draft for the API (exact values plus truncated display values)", level=logging.DEBUG)
def priced_draft_to_dict(priced: PricedDraft, places: int = 2) -> dict:
    """Return a JSON-ready dict; exact values as strings, ``*_display`` truncated (D-06)."""
    money = lambda value: money_pair(value, places)  # noqa: E731
    return {
        "draft_id": priced.draft_id,
        "rfq_id": priced.rfq_id,
        "customer": {"customer_id": priced.customer.customer_id, "name": priced.customer.name,
                     "region": priced.customer.region, "pricing_tier": priced.customer.pricing_tier},
        "pricing_date": priced.pricing_date.isoformat(),
        "proposed_discount_pct": str(priced.proposed_discount_pct),
        "list_total": money(priced.list_total),
        "net_total": money(priced.net_total),
        "effective_discount_pct": money(priced.effective_discount_pct),
        "lines": [
            {
                "line": ln.line, "part_number": ln.part_number, "description": ln.description,
                "quantity": str(ln.quantity), "unit": ln.unit, "extraction_confidence": str(ln.extraction_confidence),
                "product_found": ln.product_found, "product_status": ln.product_status, "replaced_by": ln.replaced_by,
                "price_source": ln.price_source,
                "list_price": money(ln.list_price), "contract_price": money(ln.contract_price),
                "contract_valid_to": ln.contract_valid_to.isoformat() if ln.contract_valid_to else None,
                "unit_price": money(ln.unit_price), "net_unit_price": money(ln.net_unit_price),
                "line_list_total": money(ln.line_list_total), "line_net_total": money(ln.line_net_total),
            }
            for ln in priced.lines
        ],
        "pricing_flags": [{"line": f.line, "code": f.code, "reason": f.reason} for f in priced.flags],
    }
