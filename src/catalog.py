"""Store configuration and the master SKU/UPC list."""

from __future__ import annotations

import sqlite3

from .db import to_iso, utc_now

# Placeholder identifiers for the single test location; not a real store number.
STORE_ID = "HD-CVILLE-TEST"
STORE_NAME = "Home Depot - Charlottesville (placeholder)"
CITY = "Charlottesville"
STATE = "VA"
ZIP_CODE = "22901"


def upsert_store(
    conn: sqlite3.Connection,
    store_id: str = STORE_ID,
    name: str = STORE_NAME,
    city: str = CITY,
    state: str = STATE,
    zip_code: str = ZIP_CODE,
) -> None:
    conn.execute(
        """INSERT INTO stores (store_id, name, city, state, zip_code)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(store_id) DO UPDATE SET
               name = excluded.name, city = excluded.city,
               state = excluded.state, zip_code = excluded.zip_code""",
        (store_id, name, city, state, zip_code),
    )


def upsert_item(
    conn: sqlite3.Connection,
    sku: str,
    name: str | None = None,
    category: str | None = None,
    upc: str | None = None,
    regular_price_cents: int | None = None,
    image_url: str | None = None,
    model_number: str | None = None,
) -> None:
    """Insert an item, or fill in fields that are provided for an existing one."""
    conn.execute(
        """INSERT INTO items
               (sku, upc, name, category, regular_price_cents, image_url, model_number)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(sku) DO UPDATE SET
               upc = COALESCE(excluded.upc, items.upc),
               name = COALESCE(?, items.name),
               category = COALESCE(excluded.category, items.category),
               regular_price_cents =
                   COALESCE(excluded.regular_price_cents, items.regular_price_cents),
               image_url = COALESCE(excluded.image_url, items.image_url),
               model_number = COALESCE(excluded.model_number, items.model_number)""",
        (sku, upc, name or f"SKU {sku}", category, regular_price_cents, image_url,
         model_number, name),
    )


def set_location(
    conn: sqlite3.Connection,
    store_id: str,
    sku: str,
    aisle: str | None = None,
    bay: str | None = None,
) -> None:
    """Record where an item is shelved in a store. Omitted fields are kept."""
    conn.execute(
        """INSERT INTO item_locations (store_id, sku, aisle, bay, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(store_id, sku) DO UPDATE SET
               aisle = COALESCE(excluded.aisle, item_locations.aisle),
               bay = COALESCE(excluded.bay, item_locations.bay),
               updated_at = excluded.updated_at""",
        (store_id, sku, aisle, bay, to_iso(utc_now())),
    )


def get_location(conn: sqlite3.Connection, store_id: str, sku: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM item_locations WHERE store_id = ? AND sku = ?", (store_id, sku)
    ).fetchone()


def get_item(conn: sqlite3.Connection, sku: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM items WHERE sku = ?", (sku,)).fetchone()


def get_store(conn: sqlite3.Connection, store_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM stores WHERE store_id = ?", (store_id,)).fetchone()
