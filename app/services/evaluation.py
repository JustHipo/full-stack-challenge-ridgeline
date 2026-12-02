"""File: app/services/evaluation.py

Evaluates one draft end to end WITHOUT storing anything: pricing, one stock lookup, export age, routing
and flags. The pipeline (phase 4) stores this result; the preview endpoint shows it as-is.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.core.logging import traced
from app.core.runtime import Runtime
from app.db.reporting import ExportInfo
from app.services.drafts import Draft
from app.services.flags import collect_flags
from app.services.money import display
from app.services.pricing import LineFlag, PricedDraft, price_draft, priced_draft_to_dict
from app.services.routing import RoutingDecision, route_quote
from app.services.stock_client import StockCheck, StockClient, StockLookup, evaluate_stock


@dataclass
class QuoteEvaluation:
    """Everything decided about one draft."""

    draft: Draft
    priced: PricedDraft
    lookup: StockLookup
    stock: dict[int, StockCheck]
    export: ExportInfo
    routing: RoutingDecision
    flags: list[LineFlag]

    @property
    @traced("Returns the routing status (specialist_only or approver_required)", level=logging.DEBUG)
    def status(self) -> str:
        """specialist_only | approver_required."""
        return self.routing.routing_status

    @traced("Converts the evaluation to a JSON-ready preview", level=logging.DEBUG)
    def to_dict(self, places: int = 2) -> dict[str, Any]:
        """Return pricing, stock, routing and flags for the API."""
        return {
            "draft_id": self.draft.draft_id,
            "status": self.status,
            "net_total": display(self.priced.net_total, places),
            "effective_discount_pct": display(self.priced.effective_discount_pct, places),
            "approver_id": self.routing.approver_id,
            "specialist_review_flags": [{"line": f.line, "code": f.code, "reason": f.reason} for f in self.flags],
            "routing": self.routing.to_dict(),
            "stock": {"api_available": self.lookup.available, "attempts": self.lookup.attempts,
                      "errors": self.lookup.errors,
                      "lines": [{"line": n, **c.to_dict()} for n, c in sorted(self.stock.items())]},
            "reporting_export": {"exported_at": self.export.exported_at.isoformat(),
                                 "age_hours": self.export.age_hours, "stale": self.export.stale},
            "pricing": priced_draft_to_dict(self.priced, places),
        }


@traced("Evaluates a draft: price, check stock, check export age, route and flag")
def evaluate_draft(runtime: Runtime, draft: Draft, stock_client: StockClient) -> QuoteEvaluation:
    """Return the full evaluation; raises PricingError only when the draft cannot be priced at all."""
    rules, clock, repo = runtime.rules, runtime.clock, runtime.reporting
    now, today = clock.now(), clock.today()
    priced = price_draft(repo, draft, today, rules.specialist_review.flag_expired_contract)
    lookup = stock_client.fetch([ln.part_number for ln in draft.lines])
    max_age = rules.specialist_review.stock_max_age_hours
    stock = {ln.line: evaluate_stock(lookup, ln.part_number, now, max_age, ln.quantity) for ln in draft.lines}
    export = repo.export_info(now, float(rules.specialist_review.reporting_export_max_age_hours))
    routing = route_quote(
        repo, rules, effective_discount_pct=priced.effective_discount_pct, net_total=priced.net_total,
        customer_region=priced.customer.region, prepared_by=draft.prepared_by, today=today,
    )
    flags = collect_flags(priced, lookup, stock, export, routing.flags, rules)
    return QuoteEvaluation(draft=draft, priced=priced, lookup=lookup, stock=stock, export=export,
                           routing=routing, flags=flags)
