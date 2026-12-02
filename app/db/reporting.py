"""File: app/db/reporting.py

Read-only access to the reporting database (R-02, R-19). The SQLite file is opened with ``mode=ro`` so
any write raises an error: the service cannot modify Ridgeline's data even by mistake. In production the
same class would point at the reporting replica with a read-only database user.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.core.clock import hours_between, parse_datetime
from app.core.logging import traced


@dataclass(frozen=True)
class Product:
    """A row of products.csv."""

    part_number: str
    description: str
    category: str
    unit: str
    list_price: Decimal
    status: str
    replaced_by: str | None
    primary_warehouse: str | None


@dataclass(frozen=True)
class Customer:
    """A row of customers.csv."""

    customer_id: str
    name: str
    region: str
    pricing_tier: str


@dataclass(frozen=True)
class ContractPrice:
    """A row of contract_prices.csv."""

    customer_id: str
    part_number: str
    contract_price: Decimal
    valid_from: date
    valid_to: date

    @traced("Checks whether a contract price is valid on a given day (inclusive)", level=logging.DEBUG)
    def is_valid_on(self, day: date) -> bool:
        """R-03: valid_from <= day <= valid_to."""
        return self.valid_from <= day <= self.valid_to


@dataclass(frozen=True)
class Approver:
    """A row of approvers.csv (also the user list for the X-User-Id stub, D-13)."""

    approver_id: str
    name: str
    role: str
    region: str
    backup_approver_id: str | None
    out_of_office_from: date | None
    out_of_office_to: date | None

    @traced("Checks whether the approver is out of office on a given day (inclusive range)", level=logging.DEBUG)
    def is_out_of_office(self, day: date) -> bool:
        """True when ``day`` falls inside [out_of_office_from, out_of_office_to]."""
        if self.out_of_office_from is None:
            return False
        end = self.out_of_office_to or self.out_of_office_from
        return self.out_of_office_from <= day <= end


@dataclass(frozen=True)
class ExportInfo:
    """When the nightly export was taken and how old it is."""

    source: str
    exported_at: datetime
    age_hours: float
    max_age_hours: float
    stale: bool


@traced("Parses an optional ISO date from the export", level=logging.DEBUG)
def _opt_date(value: str | None) -> date | None:
    """Parse an optional ISO date ('' or NULL -> None)."""
    return date.fromisoformat(value) if value else None


class ReportingRepository:
    """Read-only queries over reporting.sqlite."""

    @traced("Opens the reporting database in read-only mode")
    def __init__(self, db_path: Path) -> None:
        """Connect with ``mode=ro``; raises if the file does not exist (it is never created here)."""
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"Reporting database not found: {self.db_path}")
        uri = f"file:{self.db_path.resolve().as_posix()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    @traced("Closes the read-only reporting connection", level=logging.DEBUG)
    def close(self) -> None:
        """Close the connection."""
        self._conn.close()

    @traced("Runs a read-only query and returns the first row", level=logging.DEBUG)
    def _one(self, sql: str, *params: str) -> sqlite3.Row | None:
        """Run a query and return the first row, if any."""
        return self._conn.execute(sql, params).fetchone()

    @traced("Runs a read-only query and returns all rows", level=logging.DEBUG)
    def _all(self, sql: str, *params: str) -> list[sqlite3.Row]:
        """Run a query and return all rows."""
        return self._conn.execute(sql, params).fetchall()

    @traced("Looks up a product by part number", level=logging.DEBUG)
    def get_product(self, part_number: str) -> Product | None:
        """Return the product or None."""
        row = self._one("SELECT * FROM products WHERE part_number = ?", part_number)
        if row is None:
            return None
        return Product(
            part_number=row["part_number"], description=row["description"], category=row["category"],
            unit=row["unit"], list_price=Decimal(row["list_price"]), status=row["status"],
            replaced_by=row["replaced_by"], primary_warehouse=row["primary_warehouse"],
        )

    @traced("Looks up a customer by id", level=logging.DEBUG)
    def get_customer(self, customer_id: str) -> Customer | None:
        """Return the customer or None."""
        row = self._one("SELECT * FROM customers WHERE customer_id = ?", customer_id)
        return Customer(**dict(row)) if row else None

    @traced("Lists all customers")
    def list_customers(self) -> list[Customer]:
        """Return every customer ordered by id."""
        return [Customer(**dict(r)) for r in self._all("SELECT * FROM customers ORDER BY customer_id")]

    @traced("Finds every contract price row for a customer and part", level=logging.DEBUG)
    def get_contract_prices(self, customer_id: str, part_number: str) -> list[ContractPrice]:
        """Return all rows (valid, expired or future) for the pair, newest valid_from first."""
        rows = self._all(
            "SELECT * FROM contract_prices WHERE customer_id = ? AND part_number = ? ORDER BY valid_from DESC",
            customer_id, part_number,
        )
        return [
            ContractPrice(
                customer_id=r["customer_id"], part_number=r["part_number"],
                contract_price=Decimal(r["contract_price"]),
                valid_from=date.fromisoformat(r["valid_from"]), valid_to=date.fromisoformat(r["valid_to"]),
            )
            for r in rows
        ]

    @traced("Looks up an approver / user by id", level=logging.DEBUG)
    def get_approver(self, approver_id: str) -> Approver | None:
        """Return the approver or None."""
        row = self._one("SELECT * FROM approvers WHERE approver_id = ?", approver_id)
        return self._to_approver(row) if row else None

    @traced("Lists all approvers and specialists")
    def list_approvers(self) -> list[Approver]:
        """Return every row of approvers.csv ordered by id."""
        return [self._to_approver(r) for r in self._all("SELECT * FROM approvers ORDER BY approver_id")]

    @traced("Finds approvers by role, optionally limited to a region", level=logging.DEBUG)
    def find_approvers(self, role: str, region: str | None = None) -> list[Approver]:
        """Return approvers with ``role``; with ``region``, those of that region or of region ALL."""
        if region is None:
            rows = self._all("SELECT * FROM approvers WHERE role = ? ORDER BY approver_id", role)
        else:
            rows = self._all(
                "SELECT * FROM approvers WHERE role = ? AND (region = ? OR region = 'ALL') "
                "ORDER BY CASE WHEN region = ? THEN 0 ELSE 1 END, approver_id",
                role, region, region,
            )
        return [self._to_approver(r) for r in rows]

    @staticmethod
    @traced("Converts an approvers row into an Approver", level=logging.DEBUG)
    def _to_approver(row: sqlite3.Row) -> Approver:
        """Convert a DB row to an Approver."""
        return Approver(
            approver_id=row["approver_id"], name=row["name"], role=row["role"], region=row["region"],
            backup_approver_id=row["backup_approver_id"] or None,
            out_of_office_from=_opt_date(row["out_of_office_from"]),
            out_of_office_to=_opt_date(row["out_of_office_to"]),
        )

    @traced("Reads the export timestamp and computes its age against the processing clock")
    def export_info(self, now: datetime, max_age_hours: float) -> ExportInfo:
        """R-14 / T-13: return when the export was taken, its age in hours and whether it is stale."""
        meta = {r["key"]: r["value"] for r in self._all("SELECT key, value FROM export_metadata")}
        exported_at = parse_datetime(meta["exported_at"])
        age = hours_between(exported_at, now)
        return ExportInfo(
            source=meta.get("source", ""), exported_at=exported_at, age_hours=round(age, 2),
            max_age_hours=float(max_age_hours), stale=age > float(max_age_hours),
        )
