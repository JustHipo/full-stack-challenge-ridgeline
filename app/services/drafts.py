"""File: app/services/drafts.py

Draft intake (stub). The extraction team's service is not available, so drafts are read from
``draft_quotes.json`` and validated with the same schema a production webhook or queue consumer would use.
Unknown fields (like ``note``) are kept so nothing the extraction team sends is lost.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.logging import traced


class DraftLine(BaseModel):
    """One extracted line."""

    model_config = ConfigDict(extra="allow")

    line: int = Field(ge=1)
    part_number: str = Field(min_length=1)
    description: str = ""
    quantity: Decimal = Field(gt=0)
    unit: str = ""
    extraction_confidence: Decimal = Field(ge=0, le=1)


class Draft(BaseModel):
    """One draft quote as produced by the extraction team."""

    model_config = ConfigDict(extra="allow")

    draft_id: str = Field(min_length=1)
    rfq_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    created_at: datetime
    prepared_by: str
    proposed_discount_pct: Decimal = Field(ge=0, lt=100)
    lines: list[DraftLine] = Field(min_length=1)
    note: str | None = None

    @field_validator("created_at")
    @classmethod
    @traced("Validates the draft timestamp carries a timezone", level=logging.DEBUG)
    def _aware(cls, value: datetime) -> datetime:
        """Refuse timestamps without a timezone (T-16)."""
        if value.tzinfo is None:
            raise ValueError("created_at must include a timezone offset")
        return value

    @field_validator("lines")
    @classmethod
    @traced("Validates line numbers are unique inside a draft", level=logging.DEBUG)
    def _unique_line_numbers(cls, lines: list[DraftLine]) -> list[DraftLine]:
        """Line numbers must be unique inside a draft (flags point at them)."""
        numbers = [ln.line for ln in lines]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"duplicate line numbers: {numbers}")
        return lines


@traced("Loads and validates every draft from the sample JSON file")
def load_drafts(path: Path) -> list[Draft]:
    """Return the drafts in file order (the order routing_results.json must keep)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw["drafts"] if isinstance(raw, dict) else raw
    return [Draft.model_validate(item) for item in items]


@traced("Finds one draft by id in the sample JSON file", level=logging.DEBUG)
def get_draft(path: Path, draft_id: str) -> Draft | None:
    """Return the draft with ``draft_id`` or None."""
    return next((d for d in load_drafts(path) if d.draft_id == draft_id), None)
