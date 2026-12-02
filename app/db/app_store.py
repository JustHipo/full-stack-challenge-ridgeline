"""File: app/db/app_store.py

The service's own data store (D-03): quotes, their lines and flags, approval steps and the audit log.
SQLite for the demo through SQLAlchemy, so production only changes ``RQA_APP_DB_URL`` to Postgres.
Money and percentages are stored as TEXT through ``DecimalText`` so no float ever touches them (D-06).
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from sqlalchemy.types import TypeDecorator

from app.core.logging import traced


class DecimalText(TypeDecorator):
    """Stores Decimal as TEXT and gives Decimal back (exact, database-agnostic)."""

    impl = String(64)
    cache_ok = True

    @traced("Serializes a Decimal to TEXT for the app store", level=logging.DEBUG)
    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        """Decimal -> str on the way in."""
        return None if value is None else str(Decimal(value))

    @traced("Reads TEXT back as an exact Decimal", level=logging.DEBUG)
    def process_result_value(self, value: Any, dialect: Any) -> Decimal | None:
        """str -> Decimal on the way out."""
        return None if value is None else Decimal(value)


class AwareDateTime(TypeDecorator):
    """Stores timezone-aware datetimes as ISO 8601 TEXT (SQLite has no timezone type)."""

    impl = String(40)
    cache_ok = True

    @traced("Serializes an aware datetime to ISO TEXT", level=logging.DEBUG)
    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        """datetime -> ISO string; naive datetimes are refused."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused by the app store")
        return value.isoformat()

    @traced("Reads ISO TEXT back as an aware datetime", level=logging.DEBUG)
    def process_result_value(self, value: Any, dialect: Any) -> datetime | None:
        """ISO string -> aware datetime."""
        return None if value is None else datetime.fromisoformat(value)


class Base(DeclarativeBase):
    """Declarative base for the app store."""


class Quote(Base):
    """One processed draft quote (duplicates are NOT stored as quotes, D-16)."""

    __tablename__ = "quotes"

    draft_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    rfq_id: Mapped[str] = mapped_column(String(32), index=True)
    customer_id: Mapped[str] = mapped_column(String(32))
    prepared_by: Mapped[str] = mapped_column(String(32))
    draft_created_at: Mapped[datetime] = mapped_column(AwareDateTime())
    processed_at: Mapped[datetime] = mapped_column(AwareDateTime())
    status: Mapped[str] = mapped_column(String(40), index=True)
    routing_status: Mapped[str] = mapped_column(String(40))
    tier: Mapped[str] = mapped_column(String(40))
    proposed_discount_pct: Mapped[Decimal] = mapped_column(DecimalText())
    list_total: Mapped[Decimal] = mapped_column(DecimalText())
    net_total: Mapped[Decimal] = mapped_column(DecimalText())
    effective_discount_pct: Mapped[Decimal] = mapped_column(DecimalText())
    approver_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lines_signature: Mapped[str] = mapped_column(Text)
    routing_explanation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)

    # Optimistic locking (D-31): every UPDATE of a quote says "WHERE version = <the version I read>".
    # If someone else changed the quote in between, 0 rows match and SQLAlchemy raises StaleDataError,
    # which the review service turns into 409. The service sets the new version itself (+1 per change).
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    lines: Mapped[list["QuoteLine"]] = relationship(back_populates="quote", cascade="all, delete-orphan", order_by="QuoteLine.line")
    flags: Mapped[list["QuoteFlag"]] = relationship(back_populates="quote", cascade="all, delete-orphan")
    steps: Mapped[list["ApprovalStep"]] = relationship(back_populates="quote", cascade="all, delete-orphan", order_by="ApprovalStep.sequence")


class QuoteLine(Base):
    """A priced line of a quote, with the stock reading used."""

    __tablename__ = "quote_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("quotes.draft_id"), index=True)
    line: Mapped[int] = mapped_column(Integer)
    part_number: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(DecimalText())
    unit: Mapped[str] = mapped_column(String(8))
    extraction_confidence: Mapped[Decimal] = mapped_column(DecimalText())
    price_source: Mapped[str] = mapped_column(String(24))
    list_price: Mapped[Decimal | None] = mapped_column(DecimalText(), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(DecimalText(), nullable=True)
    net_unit_price: Mapped[Decimal | None] = mapped_column(DecimalText(), nullable=True)
    line_list_total: Mapped[Decimal | None] = mapped_column(DecimalText(), nullable=True)
    line_net_total: Mapped[Decimal | None] = mapped_column(DecimalText(), nullable=True)
    stock: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    quote: Mapped[Quote] = relationship(back_populates="lines")


class QuoteFlag(Base):
    """A specialist review flag; ``line`` is None when it applies to the whole quote."""

    __tablename__ = "quote_flags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("quotes.draft_id"), index=True)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)

    quote: Mapped[Quote] = relationship(back_populates="flags")


class ApprovalStep(Base):
    """One human decision the quote needs: specialist sign-off, then the routed approver if any."""

    __tablename__ = "approval_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("quotes.draft_id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(24))  # specialist | approver
    required_role: Mapped[str] = mapped_column(String(40))
    assigned_to: Mapped[str | None] = mapped_column(String(32), nullable=True)
    original_assignee: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending")  # pending | approved | rejected
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    quote: Mapped[Quote] = relationship(back_populates="steps")


class AuditEvent(Base):
    """Append-only audit log (R-16): who, what, when, before and after."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(AwareDateTime(), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


@traced("Creates the app store engine (and the SQLite folder when needed)")
def make_engine(url: str) -> Engine:
    """Return an Engine for ``url``; SQLite gets foreign keys on and a thread-safe connection."""
    connect_args: dict[str, Any] = {}
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 15  # wait for a concurrent writer instead of failing with "database is locked"
    engine = create_engine(url, connect_args=connect_args, future=True)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        @traced("Turns on SQLite foreign keys for a new connection", level=logging.DEBUG)
        def _fk_on(dbapi_conn: Any, _record: Any) -> None:
            """Enable foreign keys on every SQLite connection."""
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


@traced("Creates the app store tables if they do not exist")
def init_db(engine: Engine) -> None:
    """Create all tables (demo; production would run Alembic migrations)."""
    Base.metadata.create_all(engine)


@traced("Builds a session factory bound to the app store engine", level=logging.DEBUG)
def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a sessionmaker that keeps objects usable after commit."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
