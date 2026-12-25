"""SQLite schema and connection helpers.

Conventions: prices are integer cents, timestamps are UTC ISO-8601 strings
(``YYYY-MM-DDTHH:MM:SSZ``), and ``price_snapshots`` is append-only.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

DEFAULT_DB_PATH = "pennybot.db"
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

SCHEMA = """
CREATE TABLE IF NOT EXISTS stores (
    store_id  TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    city      TEXT NOT NULL,
    state     TEXT NOT NULL,
    zip_code  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    sku                  TEXT PRIMARY KEY,
    upc                  TEXT,
    name                 TEXT NOT NULL,
    category             TEXT,
    regular_price_cents  INTEGER CHECK (regular_price_cents IS NULL OR regular_price_cents > 0),
    image_url            TEXT,
    model_number         TEXT
);

-- Where an item sits in a given store. User-entered; never fetched.
CREATE TABLE IF NOT EXISTS item_locations (
    store_id    TEXT NOT NULL REFERENCES stores(store_id),
    sku         TEXT NOT NULL REFERENCES items(sku),
    aisle       TEXT,
    bay         TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (store_id, sku)
);

CREATE TABLE IF NOT EXISTS price_snapshots (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id          TEXT NOT NULL REFERENCES stores(store_id),
    sku               TEXT NOT NULL REFERENCES items(sku),
    price_cents       INTEGER NOT NULL CHECK (price_cents > 0),
    observed_at       TEXT NOT NULL,
    source            TEXT NOT NULL CHECK (source IN ('synthetic', 'manual', 'crowdsourced')),
    available_online  INTEGER NOT NULL DEFAULT 1 CHECK (available_online IN (0, 1)),
    note              TEXT
);
CREATE INDEX IF NOT EXISTS idx_snapshots_item_time
    ON price_snapshots (store_id, sku, observed_at, id);

CREATE TRIGGER IF NOT EXISTS price_snapshots_no_update
BEFORE UPDATE ON price_snapshots
BEGIN
    SELECT RAISE(ABORT, 'price_snapshots is append-only');
END;

CREATE TRIGGER IF NOT EXISTS price_snapshots_no_delete
BEFORE DELETE ON price_snapshots
BEGIN
    SELECT RAISE(ABORT, 'price_snapshots is append-only');
END;

CREATE TABLE IF NOT EXISTS receipt_verifications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id     TEXT NOT NULL REFERENCES stores(store_id),
    sku          TEXT NOT NULL REFERENCES items(sku),
    price_cents  INTEGER NOT NULL CHECK (price_cents > 0),
    method       TEXT NOT NULL CHECK (method IN ('scan', 'receipt')),
    verified_at  TEXT NOT NULL,
    snapshot_id  INTEGER REFERENCES price_snapshots(id),
    note         TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id            TEXT NOT NULL REFERENCES stores(store_id),
    sku                 TEXT NOT NULL REFERENCES items(sku),
    alert_type          TEXT NOT NULL CHECK (alert_type IN
                            ('STAGE_DROP', 'PENNY_LIKELY', 'PENNY_ESTIMATED', 'PENNY_VERIFIED')),
    stage               INTEGER NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('observed', 'estimated', 'verified')),
    price_cents         INTEGER NOT NULL,
    prev_price_cents    INTEGER,
    days_on_clearance   INTEGER NOT NULL,
    penny_likelihood    INTEGER NOT NULL,
    created_at          TEXT NOT NULL,
    UNIQUE (store_id, sku, alert_type, stage)
);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(dt: datetime) -> str:
    """Format a datetime as UTC ISO-8601. Naive datetimes are taken as UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(TS_FORMAT)


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into an aware UTC datetime."""
    dt = datetime.fromisoformat(value.strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # Databases created before these columns existed need them added.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(items)")}
    for column in ("image_url", "model_number"):
        if column not in columns:
            conn.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")
    conn.commit()


def connect(path: str | None = None) -> sqlite3.Connection:
    """Open (and initialise if needed) the database."""
    path = path or os.environ.get("PENNYBOT_DB") or DEFAULT_DB_PATH
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn
