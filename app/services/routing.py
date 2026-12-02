"""File: app/services/routing.py

Approval routing (R-07 to R-10, T-01, T-02, T-07, T-15, D-15, D-20).

1. The tier comes from ``config/approval_rules.yaml`` using the EFFECTIVE discount and the net total.
2. The approver is the person with the tier's role (and the customer's region when the tier says so).
3. If that person is out of office today, follow ``backup_approver_id`` while the backup is also out,
   up to ``backups.max_hops``. Roles listed in ``roles_without_backup`` (the VP) never hand off: the quote
   stays with them and gets a flag so the specialist sees it is waiting.
4. Every quote also needs the specialist sign-off (R-01) from a specialist who did NOT prepare it (D-20).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.logging import traced
from app.core.rules import ApprovalRules
from app.db.reporting import Approver, ReportingRepository
from app.services.pricing import LineFlag


@dataclass
class BackupHop:
    """One hand-off from an out-of-office approver to their backup."""

    from_id: str
    to_id: str | None
    reason: str


@dataclass
class RoutingDecision:
    """Who must approve after the specialist, and why."""

    tier: str
    routing_status: str  # specialist_only | approver_required
    required_role: str | None
    matched_conditions: list[str]
    original_approver_id: str | None
    approver_id: str | None
    hops: list[BackupHop] = field(default_factory=list)
    flags: list[LineFlag] = field(default_factory=list)
    eligible_specialists: list[str] = field(default_factory=list)
    rules: dict[str, Any] = field(default_factory=dict)

    @traced("Converts a routing decision to a JSON-ready explanation", level=logging.DEBUG)
    def to_dict(self) -> dict[str, Any]:
        """Return the decision as plain JSON types (stored on the quote as its routing explanation)."""
        return {
            "tier": self.tier, "routing_status": self.routing_status, "required_role": self.required_role,
            "matched_conditions": self.matched_conditions, "original_approver_id": self.original_approver_id,
            "approver_id": self.approver_id,
            "backup_hops": [{"from": h.from_id, "to": h.to_id, "reason": h.reason} for h in self.hops],
            "eligible_specialists": self.eligible_specialists,
            "rules": self.rules,
            "flags": [{"line": f.line, "code": f.code, "reason": f.reason} for f in self.flags],
        }


@traced("Finds the approver for a role (and region when the tier requires it)", level=logging.DEBUG)
def find_primary_approver(repo: ReportingRepository, role: str, region: str | None) -> Approver | None:
    """Prefer an exact region match; fall back to a person of that role whose region is ALL."""
    candidates = repo.find_approvers(role, region)
    return candidates[0] if candidates else None


@traced("Follows the backup chain while the approver is out of office today")
def apply_backups(
    repo: ReportingRepository, rules: ApprovalRules, approver: Approver, today: date,
) -> tuple[Approver, list[BackupHop], list[LineFlag]]:
    """Return the approver who will actually decide, the hand-offs made and any routing flag (R-10, T-02)."""
    hops: list[BackupHop] = []
    flags: list[LineFlag] = []
    current = approver
    seen = {current.approver_id}
    for _ in range(rules.backups.max_hops):
        if not current.is_out_of_office(today):
            return current, hops, flags
        ooo = f"{current.approver_id} out of office {current.out_of_office_from} to {current.out_of_office_to}"
        if current.role in rules.backups.roles_without_backup or not current.backup_approver_id:
            flags.append(LineFlag(None, "approver_out_no_backup",
                                  f"approver {ooo}; no backup for role {current.role}, quote waits for them"))
            return current, hops, flags
        backup = repo.get_approver(current.backup_approver_id)
        if backup is None or backup.approver_id in seen:
            flags.append(LineFlag(None, "backup_chain_broken",
                                  f"approver {ooo}; backup {current.backup_approver_id} unusable, quote waits"))
            return current, hops, flags
        hops.append(BackupHop(current.approver_id, backup.approver_id, ooo))
        seen.add(backup.approver_id)
        current = backup
    if current.is_out_of_office(today):
        flags.append(LineFlag(None, "backup_chain_exhausted",
                              f"every approver within {rules.backups.max_hops} backup hops is out of office"))
    return current, hops, flags


@traced("Lists the specialists who can sign off: role quote_specialist, in office, not the preparer")
def eligible_specialists(repo: ReportingRepository, rules: ApprovalRules, prepared_by: str, today: date) -> list[str]:
    """R-01 + D-20 (four-eyes): every specialist except the preparer and anyone out of office today."""
    return [
        a.approver_id for a in repo.find_approvers(rules.specialist.role)
        if a.approver_id != prepared_by and not a.is_out_of_office(today)
    ]


@traced("Routes a priced quote: tier, approver, backups and specialist pool")
def route_quote(
    repo: ReportingRepository, rules: ApprovalRules, *, effective_discount_pct: Decimal, net_total: Decimal,
    customer_region: str, prepared_by: str, today: date,
) -> RoutingDecision:
    """Return the routing decision for one quote."""
    tier, matched = rules.select_tier(effective_discount_pct, net_total)
    stamp = {"version": rules.version, "source": rules.source_path}
    specialists = eligible_specialists(repo, rules, prepared_by, today)
    flags: list[LineFlag] = []
    if not specialists:
        flags.append(LineFlag(None, "no_specialist_available", "no quote specialist other than the preparer is in office"))

    if tier.approver_role is None:
        return RoutingDecision(
            tier=tier.name, routing_status="specialist_only", required_role=None, matched_conditions=matched,
            original_approver_id=None, approver_id=None, flags=flags, eligible_specialists=specialists, rules=stamp,
        )

    region = customer_region if tier.match_customer_region else None
    primary = find_primary_approver(repo, tier.approver_role, region)
    if primary is None:
        flags.append(LineFlag(None, "no_approver_configured",
                              f"no {tier.approver_role} found for region {region or 'ALL'}; needs manual routing"))
        return RoutingDecision(
            tier=tier.name, routing_status="approver_required", required_role=tier.approver_role,
            matched_conditions=matched, original_approver_id=None, approver_id=None, flags=flags,
            eligible_specialists=specialists, rules=stamp,
        )
    final, hops, backup_flags = apply_backups(repo, rules, primary, today)
    return RoutingDecision(
        tier=tier.name, routing_status="approver_required", required_role=tier.approver_role,
        matched_conditions=matched, original_approver_id=primary.approver_id, approver_id=final.approver_id,
        hops=hops, flags=flags + backup_flags, eligible_specialists=specialists, rules=stamp,
    )
