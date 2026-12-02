"""File: app/api/system.py

System endpoints: liveness and a snapshot of how the service is configured (rules, clock, export age).
Useful in Swagger to confirm which rules file and which clock a run is using before testing anything else.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import get_runtime
from app.core.logging import traced
from app.core.runtime import Runtime

router = APIRouter(tags=["system"])


@router.get("/health", summary="Liveness check")
@traced("Answers the liveness check")
def health() -> dict[str, str]:
    """Return ok when the process is up."""
    return {"status": "ok"}


@router.get("/system/info", summary="Configuration snapshot: clock, rules, reporting export age")
@traced("Reports the processing clock, loaded rules and reporting export freshness")
def system_info(runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """Return non-secret configuration and the export age check (R-14, T-13)."""
    rules, settings = runtime.rules, runtime.settings
    now = runtime.clock.now()
    export = runtime.reporting.export_info(now, float(rules.specialist_review.reporting_export_max_age_hours))
    return {
        "clock": {"now": now.isoformat(), "today": runtime.clock.today().isoformat(),
                  "mode": "fixed" if runtime.clock.is_fixed else "system", "timezone": rules.timezone},
        "rules": {
            "source": rules.source_path,
            "version": rules.version,
            "tiers": [
                {"name": t.name, "approver_role": t.approver_role, "match_customer_region": t.match_customer_region,
                 "when_any": [c.describe() for c in t.when_any] or ["default"]}
                for t in rules.tiers
            ],
            "specialist_review": rules.specialist_review.model_dump(mode="json"),
            "duplicates": rules.duplicates.model_dump(mode="json"),
            "backups": rules.backups.model_dump(mode="json"),
        },
        "reporting_export": {
            "source": export.source, "exported_at": export.exported_at.isoformat(),
            "age_hours": export.age_hours, "max_age_hours": export.max_age_hours, "stale": export.stale,
            "database": str(settings.reporting_db_path), "read_only": True,
        },
        "stock_api": {
            "url": settings.stock_api_url, "timeout_s": settings.stock_timeout_s,
            "max_attempts": settings.stock_max_attempts, "backoff_base_s": settings.stock_backoff_base_s,
            "backoff_max_s": settings.stock_backoff_max_s,
        },
    }
