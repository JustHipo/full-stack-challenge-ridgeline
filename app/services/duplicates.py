"""File: app/services/duplicates.py

Duplicate detection (R-15, T-03, D-16, D-21). A draft is a duplicate when an already stored quote has the
same ``rfq_id`` and the same lines, and was received (draft ``created_at``) within the configured window
(24 h) before it. "Same lines" ignores line order and line numbers: it compares part, quantity and unit.
A duplicate creates no quote and no approval request; the original's totals are reported.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import traced
from app.db.app_store import Quote
from app.services.drafts import Draft


@traced("Normalizes a quantity so 30, 30.0 and 30.00 compare equal", level=logging.DEBUG)
def normalize_quantity(quantity: Decimal) -> str:
    """Return the quantity without trailing zeros, in plain notation."""
    return format(quantity.normalize(), "f")


@traced("Builds the order-independent signature of a draft's lines")
def lines_signature(draft: Draft) -> str:
    """JSON of sorted (part_number, quantity, unit) triples."""
    triples = sorted(
        (ln.part_number.strip().upper(), normalize_quantity(ln.quantity), ln.unit.strip().upper()) for ln in draft.lines
    )
    return json.dumps(triples)


@traced("Looks for a stored quote with the same RFQ and lines inside the duplicate window")
def find_duplicate(session: Session, draft: Draft, window_hours: Decimal) -> Quote | None:
    """Return the original quote, or None. Only quotes received before this draft count."""
    earliest = draft.created_at - timedelta(hours=float(window_hours))
    signature = lines_signature(draft)
    candidates = session.scalars(
        select(Quote).where(Quote.rfq_id == draft.rfq_id, Quote.draft_id != draft.draft_id)
    ).all()
    matches = [
        q for q in candidates
        if q.lines_signature == signature and earliest <= q.draft_created_at <= draft.created_at
    ]
    return min(matches, key=lambda q: q.draft_created_at) if matches else None
