"""File: app/core/rules.py

Loads and validates ``config/approval_rules.yaml`` (D-05). An invalid file stops the service at startup
instead of routing quotes with half-read rules. Tier conditions are data, not code, so Ridgeline can move
thresholds or add a tier without a release (R-07 to R-09).
"""
from __future__ import annotations

import logging
import operator
from decimal import Decimal
from pathlib import Path
from typing import Callable, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.logging import traced

ConditionField = Literal["effective_discount_pct", "net_total"]
ConditionOp = Literal["gt", "gte", "lt", "lte"]

_OPERATORS: dict[str, Callable[[Decimal, Decimal], bool]] = {
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
}


class Condition(BaseModel):
    """One comparison, e.g. effective_discount_pct > 25."""

    field: ConditionField
    op: ConditionOp
    value: Decimal

    @traced("Evaluates one tier condition against the quote's numbers", level=logging.DEBUG)
    def matches(self, values: dict[str, Decimal]) -> bool:
        """Return True when ``values[field] <op> value``."""
        return _OPERATORS[self.op](values[self.field], self.value)

    @traced("Describes a condition in words for routing explanations", level=logging.DEBUG)
    def describe(self) -> str:
        """Return e.g. 'effective_discount_pct > 25'."""
        symbol = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[self.op]
        return f"{self.field} {symbol} {self.value}"


class Tier(BaseModel):
    """An approval tier: who approves and when it applies (any condition true)."""

    name: str
    approver_role: str | None
    match_customer_region: bool = False
    when_any: list[Condition] = Field(default_factory=list)


class SpecialistConfig(BaseModel):
    """R-01: the role that gives the final sign-off on every quote."""

    role: str = "quote_specialist"


class BackupConfig(BaseModel):
    """R-10 / D-15: backup routing when an approver is out of office."""

    max_hops: int = Field(default=3, ge=1)
    roles_without_backup: list[str] = Field(default_factory=list)


class SpecialistReviewConfig(BaseModel):
    """R-04, R-11, R-13, R-14: what sends a quote to a specialist first."""

    min_extraction_confidence: Decimal = Field(default=Decimal("0.85"), ge=0, le=1)
    stock_max_age_hours: Decimal = Field(default=Decimal("24"), gt=0)
    reporting_export_max_age_hours: Decimal = Field(default=Decimal("36"), gt=0)
    flag_expired_contract: bool = True


class DuplicatesConfig(BaseModel):
    """R-15: duplicate detection window."""

    window_hours: Decimal = Field(default=Decimal("24"), gt=0)


class MoneyConfig(BaseModel):
    """D-06: how many decimals people see (truncated)."""

    display_decimals: int = Field(default=2, ge=0, le=6)


class ApprovalRules(BaseModel):
    """The whole rules file, validated."""

    version: int
    timezone: str = "America/Chicago"
    specialist: SpecialistConfig = Field(default_factory=SpecialistConfig)
    tiers: list[Tier]
    backups: BackupConfig = Field(default_factory=BackupConfig)
    specialist_review: SpecialistReviewConfig = Field(default_factory=SpecialistReviewConfig)
    duplicates: DuplicatesConfig = Field(default_factory=DuplicatesConfig)
    money: MoneyConfig = Field(default_factory=MoneyConfig)
    source_path: str | None = None

    @field_validator("tiers")
    @classmethod
    @traced("Validates that the rules file defines at least one tier", level=logging.DEBUG)
    def _tiers_not_empty(cls, tiers: list[Tier]) -> list[Tier]:
        """Reject a file without tiers."""
        if not tiers:
            raise ValueError("at least one tier is required")
        return tiers

    @model_validator(mode="after")
    @traced("Validates tier names are unique and only the last tier is the default", level=logging.DEBUG)
    def _last_tier_is_default(self) -> "ApprovalRules":
        """The last tier must be the unconditional default, and only the last one may be."""
        names = [t.name for t in self.tiers]
        if len(set(names)) != len(names):
            raise ValueError(f"tier names must be unique: {names}")
        if self.tiers[-1].when_any:
            raise ValueError("the last tier must have no conditions (it is the default)")
        for tier in self.tiers[:-1]:
            if not tier.when_any:
                raise ValueError(f"tier '{tier.name}' has no conditions but is not the last tier")
        return self

    @traced("Picks the first tier whose conditions match the quote's totals")
    def select_tier(self, effective_discount_pct: Decimal, net_total: Decimal) -> tuple[Tier, list[str]]:
        """Return the matching tier and the conditions that matched (empty for the default tier)."""
        values = {"effective_discount_pct": effective_discount_pct, "net_total": net_total}
        for tier in self.tiers:
            matched = [c.describe() for c in tier.when_any if c.matches(values)]
            if matched or not tier.when_any:
                return tier, matched
        raise RuntimeError("unreachable: the last tier is the default")


@traced("Loads and validates the approval rules YAML file")
def load_rules(path: Path) -> ApprovalRules:
    """Read ``path`` and return validated rules; raises ValueError with the reason if invalid."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Approval rules file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Approval rules file is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Approval rules file must be a mapping at the top level")
    raw["source_path"] = str(path)
    return ApprovalRules.model_validate(raw)
