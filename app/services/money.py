"""File: app/services/money.py

Exact money helpers (D-06, T-12). All arithmetic uses ``Decimal`` at full precision. Values shown to
people (deliverables, ``*_display`` API fields) are TRUNCATED, never rounded: 1409.856 -> 1409.85 and
15.3765 -> 15.37. Truncating only at the edge means totals never drift.
"""
from __future__ import annotations

import logging
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext
from typing import Union

from app.core.logging import traced

Number = Union[Decimal, int, str, float]
HUNDRED = Decimal("100")
ZERO = Decimal("0")


@traced("Converts a number to an exact Decimal (floats go through str)", level=logging.DEBUG)
def to_decimal(value: Number) -> Decimal:
    """Return ``value`` as Decimal; raises ValueError for anything that is not a number."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise ValueError(f"Not a valid number: {value!r}")
    try:
        return Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Not a valid number: {value!r}") from exc


@traced("Truncates a Decimal to N decimals (toward zero, never rounds up)", level=logging.DEBUG)
def truncate(value: Decimal, places: int = 2) -> Decimal:
    """Return ``value`` cut to ``places`` decimals."""
    quantum = Decimal(1).scaleb(-places)
    with localcontext() as ctx:
        ctx.prec = 60
        return value.quantize(quantum, rounding=ROUND_DOWN)


@traced("Formats a Decimal for people: truncated, as a string", level=logging.DEBUG)
def display(value: Decimal | None, places: int = 2) -> str | None:
    """Return the truncated value as text (e.g. '1409.85'), or None."""
    return None if value is None else str(truncate(value, places))


@traced("Converts a truncated Decimal to float for JSON deliverables", level=logging.DEBUG)
def deliverable_number(value: Decimal | None, places: int = 2) -> float | None:
    """Return the truncated value as a JSON number (routing_results.json wants numbers)."""
    return None if value is None else float(truncate(value, places))


@traced("Applies a percentage discount to an amount", level=logging.DEBUG)
def apply_discount(amount: Decimal, discount_pct: Decimal) -> Decimal:
    """Return amount * (1 - pct/100), exact (R-05)."""
    return amount * (Decimal(1) - discount_pct / HUNDRED)


@traced("Computes the effective discount percentage against list price", level=logging.DEBUG)
def effective_discount_pct(net_total: Decimal, list_total: Decimal) -> Decimal:
    """R-06: (1 - net / list) * 100. A zero list total gives 0 (nothing to discount)."""
    if list_total == ZERO:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 60
        return (Decimal(1) - net_total / list_total) * HUNDRED
