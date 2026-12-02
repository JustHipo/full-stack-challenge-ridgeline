"""File: app/services/stock_client.py

Client for Ridgeline's stock API (R-17, T-08 to T-11, D-07 to D-10).

- Uses the batch endpoint ``GET /v1/stock?part_numbers=...`` (max 50 per call): one call per draft.
- Every call has a timeout. 503 / other 5xx / timeouts / connection errors are retried with exponential
  backoff; a 503's ``retry_after_seconds`` is honoured but capped so a quote never waits long.
- When the attempts run out, the parts are marked ``unavailable``: the quote is never blocked and stock is
  never guessed. The flags service turns that into "stock unavailable after retries".
- A part missing from the answer is ``not_found`` (an answer, not an error: never retried).
- Each reading keeps its ``as_of`` so staleness (> 24 h by default) is judged against the processing clock.

The same contract works against the real API: only ``RQA_STOCK_API_URL`` changes.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable

import httpx

from app.core.clock import hours_between, parse_datetime
from app.core.logging import get_logger, traced

BATCH_LIMIT = 50


@dataclass
class StockReading:
    """One part's reading as returned by the API."""

    part_number: str
    warehouses: dict[str, int]
    as_of: datetime


@dataclass
class StockLookup:
    """Result of asking the API about a set of parts."""

    available: bool
    attempts: int
    readings: dict[str, StockReading] = field(default_factory=dict)
    not_found: list[str] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class StockCheck:
    """A part's stock judged for a quote line (what the flags service needs)."""

    part_number: str
    status: str  # in_stock | out_of_stock_everywhere | not_found | unavailable
    warehouses: dict[str, int] | None
    total: int | None
    as_of: str | None
    age_hours: float | None
    stale: bool
    quantity: Decimal | None = None
    covers_quantity_total: bool | None = None
    covers_quantity_single_warehouse: bool | None = None

    @traced("Converts a stock check to a JSON-ready dict", level=logging.DEBUG)
    def to_dict(self) -> dict[str, Any]:
        """Return the check as plain JSON types."""
        return {
            "part_number": self.part_number, "status": self.status, "warehouses": self.warehouses,
            "total": self.total, "as_of": self.as_of, "age_hours": self.age_hours, "stale": self.stale,
            "quantity": None if self.quantity is None else str(self.quantity),
            "covers_quantity_total": self.covers_quantity_total,
            "covers_quantity_single_warehouse": self.covers_quantity_single_warehouse,
        }


class RetryableStockError(Exception):
    """A failure worth retrying (503, 5xx, timeout, connection error)."""

    @traced("Builds a retryable stock error with an optional server-suggested wait", level=logging.DEBUG)
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        """Keep the message and the server's retry_after_seconds, if any."""
        super().__init__(message)
        self.retry_after = retry_after


class StockClient:
    """HTTP client with timeout, exponential backoff and bounded retries."""

    @traced("Creates the stock API client with its retry policy")
    def __init__(
        self, base_url: str, timeout_s: float = 2.0, max_attempts: int = 3, backoff_base_s: float = 0.25,
        backoff_max_s: float = 2.0, transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """``transport`` and ``sleep`` are injectable so tests run instantly and deterministically."""
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_attempts = max(1, max_attempts)
        self.backoff_base_s = backoff_base_s
        self.backoff_max_s = backoff_max_s
        self._sleep = sleep
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout_s, transport=transport)
        self.log = get_logger()

    @traced("Closes the underlying HTTP connection pool")
    def close(self) -> None:
        """Release the HTTP client."""
        self._http.close()

    @traced("Computes how long to wait before the next attempt", level=logging.DEBUG)
    def backoff_delay(self, attempt: int, retry_after: float | None) -> float:
        """Exponential backoff (base * 2^(attempt-1)), raised to the server's retry_after, capped at max."""
        delay = self.backoff_base_s * (2 ** (attempt - 1))
        if retry_after is not None:
            delay = max(delay, retry_after)
        return min(delay, self.backoff_max_s)

    @traced("Makes one HTTP call to the batch stock endpoint and classifies the outcome", level=logging.DEBUG)
    def _call_batch(self, part_numbers: list[str]) -> dict[str, Any]:
        """Return the 200 body; raise RetryableStockError for retryable failures, ValueError otherwise."""
        try:
            response = self._http.get("/v1/stock", params={"part_numbers": ",".join(part_numbers)})
        except httpx.TimeoutException as exc:
            raise RetryableStockError(f"timeout after {self.timeout_s}s") from exc
        except httpx.TransportError as exc:
            raise RetryableStockError(f"connection error: {exc.__class__.__name__}") from exc
        if response.status_code == 200:
            return response.json()
        if response.status_code >= 500:
            retry_after = None
            try:
                retry_after = float(response.json().get("retry_after_seconds"))
            except (ValueError, TypeError, AttributeError):
                retry_after = None
            raise RetryableStockError(f"HTTP {response.status_code}", retry_after)
        raise ValueError(f"HTTP {response.status_code}: {response.text[:200]}")

    @traced("Fetches one chunk of parts with timeout, backoff and retries")
    def _fetch_chunk(self, part_numbers: list[str]) -> StockLookup:
        """Try up to ``max_attempts`` times; on exhaustion mark every part in the chunk unavailable."""
        errors: list[str] = []
        for attempt in range(1, self.max_attempts + 1):
            try:
                body = self._call_batch(part_numbers)
            except RetryableStockError as exc:
                errors.append(f"attempt {attempt}: {exc}")
                if attempt < self.max_attempts:
                    delay = self.backoff_delay(attempt, exc.retry_after)
                    self.log.warning(
                        "[app/services/stock_client.py] _fetch_chunk: attempt %d/%d failed (%s), retrying in %.2fs",
                        attempt, self.max_attempts, exc, delay,
                    )
                    self._sleep(delay)
                continue
            except ValueError as exc:
                errors.append(f"attempt {attempt}: {exc} (not retried)")
                break
            readings = {}
            for item in body.get("items", []):
                readings[item["part_number"]] = StockReading(
                    part_number=item["part_number"],
                    warehouses={k: int(v) for k, v in item.get("warehouses", {}).items()},
                    as_of=parse_datetime(item["as_of"]),
                )
            answered = set(readings) | set(body.get("not_found", []))
            not_found = list(body.get("not_found", [])) + [p for p in part_numbers if p not in answered]
            return StockLookup(available=True, attempts=attempt, readings=readings, not_found=not_found, errors=errors)
        self.log.error(
            "[app/services/stock_client.py] _fetch_chunk: stock unavailable after %d attempts for %s",
            len(errors), part_numbers,
        )
        return StockLookup(available=False, attempts=len(errors), unavailable=list(part_numbers), errors=errors)

    @traced("Fetches stock for a set of parts in batches of 50")
    def fetch(self, part_numbers: list[str]) -> StockLookup:
        """Return readings for every part (deduplicated, order kept); never raises for API failures."""
        unique = list(dict.fromkeys(p.strip() for p in part_numbers if p and p.strip()))
        result = StockLookup(available=True, attempts=0)
        for start in range(0, len(unique), BATCH_LIMIT):
            chunk = self._fetch_chunk(unique[start:start + BATCH_LIMIT])
            result.available = result.available and chunk.available
            result.attempts += chunk.attempts
            result.readings.update(chunk.readings)
            result.not_found.extend(chunk.not_found)
            result.unavailable.extend(chunk.unavailable)
            result.errors.extend(chunk.errors)
        return result

    @traced("Checks the stock API health endpoint once (no retries)")
    def health(self) -> dict[str, Any]:
        """Return {'reachable': bool, 'detail': ...} for the system page."""
        try:
            response = self._http.get("/v1/health")
            return {"reachable": response.status_code == 200, "status_code": response.status_code}
        except httpx.HTTPError as exc:
            return {"reachable": False, "detail": exc.__class__.__name__}


@traced("Judges one part's stock for a quote line: found, out everywhere, stale, quantity coverage")
def evaluate_stock(
    lookup: StockLookup, part_number: str, now: datetime, max_age_hours: Decimal | float,
    quantity: Decimal | None = None,
) -> StockCheck:
    """Turn the raw lookup into a StockCheck (R-12, R-13, T-17)."""
    if part_number in lookup.unavailable:
        return StockCheck(part_number, "unavailable", None, None, None, None, False, quantity)
    reading = lookup.readings.get(part_number)
    if reading is None:
        return StockCheck(part_number, "not_found", None, None, None, None, False, quantity)
    total = sum(reading.warehouses.values())
    age = hours_between(reading.as_of, now)
    covers_total = covers_single = None
    if quantity is not None:
        covers_total = Decimal(total) >= quantity
        covers_single = any(Decimal(v) >= quantity for v in reading.warehouses.values())
    return StockCheck(
        part_number=part_number,
        status="in_stock" if total > 0 else "out_of_stock_everywhere",
        warehouses=dict(reading.warehouses), total=total, as_of=reading.as_of.isoformat(),
        age_hours=round(age, 2), stale=age > float(max_age_hours), quantity=quantity,
        covers_quantity_total=covers_total, covers_quantity_single_warehouse=covers_single,
    )
