"""File: app/api/reference.py

Read-only views of the reporting export (customers, products, contract prices, approvers, export age),
so Swagger can confirm the data the pricing and routing use. Nothing here can write.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_runtime
from app.core.logging import traced
from app.core.runtime import Runtime

router = APIRouter(prefix="/reference", tags=["reference data (read-only)"])


@router.get("/customers", summary="List customers")
@traced("Lists customers from the reporting export")
def list_customers(runtime: Runtime = Depends(get_runtime)) -> list[dict[str, Any]]:
    """Return every customer with region and pricing tier."""
    return [c.__dict__ for c in runtime.reporting.list_customers()]


@router.get("/products/{part_number}", summary="Get a product and the customer's contract prices")
@traced("Returns a product and, optionally, a customer's contract rows for it")
def get_product(part_number: str, customer_id: str | None = None, runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """404 when the part is not in the reporting DB. With ``customer_id``, also list its contract rows."""
    product = runtime.reporting.get_product(part_number)
    if product is None:
        raise HTTPException(status_code=404, detail=f"part {part_number} not found in the reporting database")
    result: dict[str, Any] = {**product.__dict__, "list_price": str(product.list_price)}
    if customer_id:
        today = runtime.clock.today()
        result["contract_prices"] = [
            {"contract_price": str(r.contract_price), "valid_from": r.valid_from.isoformat(),
             "valid_to": r.valid_to.isoformat(), "valid_today": r.is_valid_on(today)}
            for r in runtime.reporting.get_contract_prices(customer_id, part_number)
        ]
    return result


@router.get("/approvers", summary="List approvers, specialists and who is out of office today")
@traced("Lists approvers with their backup and today's out-of-office status")
def list_approvers(runtime: Runtime = Depends(get_runtime)) -> list[dict[str, Any]]:
    """Return approvers.csv plus ``out_of_office_today`` (T-01)."""
    today = runtime.clock.today()
    return [
        {
            "approver_id": a.approver_id, "name": a.name, "role": a.role, "region": a.region,
            "backup_approver_id": a.backup_approver_id,
            "out_of_office_from": a.out_of_office_from.isoformat() if a.out_of_office_from else None,
            "out_of_office_to": a.out_of_office_to.isoformat() if a.out_of_office_to else None,
            "out_of_office_today": a.is_out_of_office(today),
        }
        for a in runtime.reporting.list_approvers()
    ]


@router.get("/export", summary="Reporting export timestamp, age and staleness")
@traced("Reports the reporting export age against the configured limit")
def export_status(runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """R-14 / T-13: age in hours vs the 36 h limit."""
    info = runtime.reporting.export_info(
        runtime.clock.now(), float(runtime.rules.specialist_review.reporting_export_max_age_hours)
    )
    return {"source": info.source, "exported_at": info.exported_at.isoformat(), "age_hours": info.age_hours,
            "max_age_hours": info.max_age_hours, "stale": info.stale}
