"""File: app/db/reporting_loader.py

Builds ``reporting.sqlite`` from the nightly CSV export (D-04). This stands in for Ridgeline's read-only
reporting database: it is rebuilt from the export, never edited by the service, and the service opens it
read-only (``app/db/reporting.py``). Values are stored as TEXT so prices keep their exact decimals.
"""
from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

from app.core.logging import get_logger, traced

TABLES: dict[str, list[str]] = {
    "products": ["part_number", "description", "category", "unit", "list_price", "status", "replaced_by", "primary_warehouse"],
    "customers": ["customer_id", "name", "region", "pricing_tier"],
    "contract_prices": ["customer_id", "part_number", "contract_price", "valid_from", "valid_to"],
    "approvers": ["approver_id", "name", "role", "region", "backup_approver_id", "out_of_office_from", "out_of_office_to"],
}

INDEXES = [
    "CREATE UNIQUE INDEX ix_products_pn ON products(part_number)",
    "CREATE UNIQUE INDEX ix_customers_id ON customers(customer_id)",
    "CREATE INDEX ix_contract_cust_part ON contract_prices(customer_id, part_number)",
    "CREATE UNIQUE INDEX ix_approvers_id ON approvers(approver_id)",
]


@traced("Reads one export CSV and checks it has the expected columns")
def read_csv(path: Path, columns: list[str]) -> list[dict[str, str]]:
    """Return the rows of ``path``; raises ValueError if a column is missing."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name} is missing columns {missing}")
        return [{c: (row.get(c) or "").strip() for c in columns} for row in reader]


@traced("Builds the read-only reporting SQLite file from the CSV export")
def build_reporting_db(export_dir: Path, db_path: Path) -> dict[str, int]:
    """Create ``db_path`` from ``export_dir`` (replacing any previous build) and return row counts."""
    export_dir, db_path = Path(export_dir), Path(db_path)
    metadata = json.loads((export_dir / "export_metadata.json").read_text(encoding="utf-8"))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_suffix(".building")
    tmp_path.unlink(missing_ok=True)
    counts: dict[str, int] = {}
    conn = sqlite3.connect(tmp_path)
    try:
        for table, columns in TABLES.items():
            rows = read_csv(export_dir / f"{table}.csv", columns)
            conn.execute(f"CREATE TABLE {table} ({', '.join(c + ' TEXT' for c in columns)})")
            placeholders = ", ".join("?" for _ in columns)
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                [tuple(r[c] or None for c in columns) for r in rows],
            )
            counts[table] = len(rows)
        for statement in INDEXES:
            conn.execute(statement)
        conn.execute("CREATE TABLE export_metadata (key TEXT PRIMARY KEY, value TEXT)")
        conn.executemany(
            "INSERT INTO export_metadata (key, value) VALUES (?, ?)",
            [("source", metadata.get("source", "")), ("exported_at", metadata["exported_at"]),
             ("note", metadata.get("note", "")), ("export_dir", str(export_dir))],
        )
        conn.commit()
    finally:
        conn.close()
    tmp_path.replace(db_path)
    get_logger().info("[app/db/reporting_loader.py] build_reporting_db: loaded %s into %s", counts, db_path)
    return counts
