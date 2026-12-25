"""Ingestion layer: local inputs only.

Supported sources:
  * ``synthetic``    - mock snapshots for seeding and tests
  * ``manual``       - CSV import of observed shelf prices
  * ``crowdsourced`` - user-submitted in-store scans / receipts

This module deliberately makes no network requests. Do not add scraping,
proxy rotation, or WAF/CAPTCHA bypass code here.
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import catalog
from .db import parse_ts, to_iso, utc_now

VALID_SOURCES = ("synthetic", "manual", "crowdsourced")
VALID_METHODS = ("scan", "receipt")


class IngestError(ValueError):
    pass


def _check_price(price_cents: object) -> int:
    if isinstance(price_cents, bool) or not isinstance(price_cents, int):
        raise IngestError(f"price_cents must be an integer number of cents, got {price_cents!r}")
    if price_cents <= 0:
        raise IngestError(f"price_cents must be positive, got {price_cents}")
    return price_cents


def record_snapshot(
    conn: sqlite3.Connection,
    *,
    store_id: str,
    sku: str,
    price_cents: int,
    source: str,
    observed_at: datetime | None = None,
    available_online: bool = True,
    note: str | None = None,
) -> int:
    """Append one price observation and return its row id."""
    _check_price(price_cents)
    if source not in VALID_SOURCES:
        raise IngestError(f"unknown source {source!r}; expected one of {VALID_SOURCES}")
    if catalog.get_store(conn, store_id) is None:
        raise IngestError(f"unknown store {store_id!r}")
    if catalog.get_item(conn, sku) is None:
        raise IngestError(f"unknown SKU {sku!r}")
    cur = conn.execute(
        """INSERT INTO price_snapshots
               (store_id, sku, price_cents, observed_at, source, available_online, note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (store_id, sku, price_cents, to_iso(observed_at or utc_now()), source,
         1 if available_online else 0, note),
    )
    return cur.lastrowid


def load_mock_history(
    conn: sqlite3.Connection,
    *,
    store_id: str,
    sku: str,
    history: list[tuple],
    now: datetime | None = None,
) -> int:
    """Append synthetic snapshots from ``(weeks_ago, price_cents[, available_online])`` tuples."""
    now = now or utc_now()
    for entry in history:
        weeks_ago, price_cents = entry[0], entry[1]
        online = entry[2] if len(entry) > 2 else True
        record_snapshot(
            conn,
            store_id=store_id,
            sku=sku,
            price_cents=price_cents,
            source="synthetic",
            observed_at=now - timedelta(weeks=weeks_ago, hours=1),
            available_online=online,
        )
    return len(history)


@dataclass
class ImportResult:
    imported: int = 0
    errors: list[str] = field(default_factory=list)


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None or value.strip() == "":
        return default
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y"):
        return True
    if v in ("0", "false", "no", "n"):
        return False
    raise IngestError(f"invalid boolean {value!r}")


def import_csv(
    conn: sqlite3.Connection,
    path: str,
    *,
    store_id: str = catalog.STORE_ID,
    source: str = "manual",
    require_timestamp: bool = False,
) -> ImportResult:
    """Import observed prices from a local CSV file.

    Required columns: ``sku``, ``price_cents``. Optional: ``observed_at``
    (ISO-8601, UTC assumed if no offset; defaults to now), ``name``,
    ``category``, ``upc``, ``regular_price_cents``, ``available_online``,
    ``model`` (manufacturer model number), ``image_url`` (http/https),
    ``aisle``, ``bay``, ``verified`` (1 = a
    register scan or receipt you made yourself; recorded as crowdsourced).
    ``require_timestamp`` rejects rows without ``observed_at``, for files that
    are re-imported on every site build.
    Unknown SKUs are added to the catalog. Bad rows are skipped and reported.
    """
    result = ImportResult()
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = {"sku", "price_cents"} - set(reader.fieldnames or [])
        if missing:
            raise IngestError(f"CSV is missing required column(s): {', '.join(sorted(missing))}")
        for line_no, row in enumerate(reader, start=2):
            try:
                sku = (row.get("sku") or "").strip()
                if not sku:
                    raise IngestError("missing sku")
                try:
                    price_cents = int((row.get("price_cents") or "").strip())
                except ValueError:
                    raise IngestError(
                        f"price_cents must be whole cents, got {row.get('price_cents')!r}"
                    ) from None
                _check_price(price_cents)
                raw_ts = (row.get("observed_at") or "").strip()
                try:
                    observed_at = parse_ts(raw_ts) if raw_ts else None
                except ValueError:
                    raise IngestError(f"invalid observed_at {raw_ts!r}") from None
                if require_timestamp and observed_at is None:
                    raise IngestError("observed_at is required")
                verified = _parse_bool(row.get("verified"), default=False)
                raw_regular = (row.get("regular_price_cents") or "").strip()
                try:
                    regular = _check_price(int(raw_regular)) if raw_regular else None
                except ValueError:
                    raise IngestError(f"invalid regular_price_cents {raw_regular!r}") from None
                online = _parse_bool(row.get("available_online"))
                image_url = (row.get("image_url") or "").strip() or None
                if image_url and not image_url.lower().startswith(("http://", "https://")):
                    raise IngestError(f"image_url must be an http(s) URL, got {image_url!r}")
                aisle = (row.get("aisle") or "").strip() or None
                bay = (row.get("bay") or "").strip() or None
                catalog.upsert_item(
                    conn,
                    sku,
                    name=(row.get("name") or "").strip() or None,
                    category=(row.get("category") or "").strip() or None,
                    upc=(row.get("upc") or "").strip() or None,
                    regular_price_cents=regular,
                    image_url=image_url,
                    model_number=(row.get("model") or row.get("model_number") or "").strip()
                    or None,
                )
                if verified:
                    submit_scan(conn, sku=sku, price_cents=price_cents, store_id=store_id,
                                observed_at=observed_at)
                else:
                    record_snapshot(
                        conn,
                        store_id=store_id,
                        sku=sku,
                        price_cents=price_cents,
                        source=source,
                        observed_at=observed_at,
                        available_online=online,
                    )
                if aisle or bay:
                    catalog.set_location(conn, store_id, sku, aisle, bay)
                result.imported += 1
            except IngestError as exc:
                result.errors.append(f"line {line_no}: {exc}")
    conn.commit()
    return result


def submit_scan(
    conn: sqlite3.Connection,
    *,
    sku: str,
    price_cents: int,
    store_id: str = catalog.STORE_ID,
    method: str = "scan",
    observed_at: datetime | None = None,
    note: str | None = None,
    aisle: str | None = None,
    bay: str | None = None,
) -> int:
    """Log a user-verified register scan or receipt.

    Appends a ``crowdsourced`` snapshot plus a ``receipt_verifications`` row.
    A verification at 1 cent is what upgrades a penny from estimated to verified.
    """
    if method not in VALID_METHODS:
        raise IngestError(f"unknown method {method!r}; expected one of {VALID_METHODS}")
    observed_at = observed_at or utc_now()
    snapshot_id = record_snapshot(
        conn,
        store_id=store_id,
        sku=sku,
        price_cents=price_cents,
        source="crowdsourced",
        observed_at=observed_at,
        note=note,
    )
    cur = conn.execute(
        """INSERT INTO receipt_verifications
               (store_id, sku, price_cents, method, verified_at, snapshot_id, note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (store_id, sku, price_cents, method, to_iso(observed_at), snapshot_id, note),
    )
    if aisle or bay:
        catalog.set_location(conn, store_id, sku, aisle, bay)
    conn.commit()
    return cur.lastrowid
