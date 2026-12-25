"""State-diff engine for the clearance markdown ladder.

Stages are derived from the price ending:

    0 regular | 1 ``.06`` | 2 ``.04`` | 3 ``.03`` | 4 ``.02`` | 5 ``$0.01``

The latest snapshot of each (store, SKU) is compared with the most recent
earlier snapshot at a *different* price, so repeat observations of the same
price never hide or re-trigger a drop. Alerts are deduplicated in the
database by ``(store_id, sku, alert_type, stage)``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from .db import parse_ts, to_iso, utc_now

PENNY_STAGE = 5
LADDER_ENDINGS = {6: 1, 4: 2, 3: 3, 2: 4}
STAGE_LABELS = {0: "regular", 1: ".06", 2: ".04", 3: ".03", 4: ".02", 5: "$0.01"}

STAGE_DROP = "STAGE_DROP"
PENNY_LIKELY = "PENNY_LIKELY"
PENNY_ESTIMATED = "PENNY_ESTIMATED"
PENNY_VERIFIED = "PENNY_VERIFIED"

LIKELY_THRESHOLD = 70
LONG_CLEARANCE_WEEKS = 14
_STAGE_BASE = {0: 0, 1: 10, 2: 25, 3: 50, 4: 60}


def classify_stage(price_cents: int) -> int:
    """Map a price in cents to its markdown-ladder stage (0 = not on clearance)."""
    if price_cents == 1:
        return PENNY_STAGE
    return LADDER_ENDINGS.get(price_cents % 100, 0)


def penny_likelihood(stage: int, weeks_on_clearance: int, went_offline: bool) -> int:
    """Heuristic 0-100 score for how close an item is to pennying out."""
    if stage == PENNY_STAGE:
        return 100
    if stage == 0:
        return 0
    score = _STAGE_BASE[stage] + 2 * min(weeks_on_clearance, LONG_CLEARANCE_WEEKS)
    if weeks_on_clearance >= LONG_CLEARANCE_WEEKS:
        score += 10
    if went_offline and stage >= 3:
        score += 20
    return min(score, 95)


@dataclass(frozen=True)
class Snapshot:
    price_cents: int
    observed_at: datetime
    source: str = "synthetic"
    available_online: bool = True


@dataclass
class Alert:
    store_id: str
    sku: str
    alert_type: str
    stage: int
    status: str  # observed | estimated | verified
    price_cents: int
    prev_price_cents: int | None
    days_on_clearance: int
    penny_likelihood: int
    item_name: str = ""
    zip_code: str = ""

    @property
    def weeks_on_clearance(self) -> int:
        return self.days_on_clearance // 7


@dataclass
class ItemState:
    stage: int
    prev_stage: int
    price_cents: int
    prev_price_cents: int | None
    days_on_clearance: int
    penny_likelihood: int
    verified_penny: bool
    last_observed_at: datetime | None = None
    available_online: bool = True
    alerts: list[Alert] = field(default_factory=list)

    @property
    def weeks_on_clearance(self) -> int:
        return self.days_on_clearance // 7


def evaluate_item(
    store_id: str,
    sku: str,
    history: list[Snapshot],
    *,
    verified_penny: bool = False,
    as_of: datetime | None = None,
) -> ItemState:
    """Evaluate one item's snapshot history (oldest first) and derive alerts."""
    if not history:
        raise ValueError("history must contain at least one snapshot")
    as_of = as_of or utc_now()
    latest = history[-1]
    stage = classify_stage(latest.price_cents)

    prev = next(
        (s for s in reversed(history[:-1]) if s.price_cents != latest.price_cents), None
    )
    prev_stage = classify_stage(prev.price_cents) if prev else 0

    # Clearance start = first snapshot of the current unbroken clearance run.
    start = None
    for snap in reversed(history):
        if classify_stage(snap.price_cents) == 0:
            break
        start = snap.observed_at
    days = max((as_of - start).days, 0) if start else 0
    weeks = days // 7

    went_offline = stage in (3, 4) and not latest.available_online
    likelihood = penny_likelihood(stage, weeks, went_offline)
    is_verified = verified_penny and stage == PENNY_STAGE

    state = ItemState(
        stage=stage,
        prev_stage=prev_stage,
        price_cents=latest.price_cents,
        prev_price_cents=prev.price_cents if prev else None,
        days_on_clearance=days,
        penny_likelihood=likelihood,
        verified_penny=is_verified,
        last_observed_at=latest.observed_at,
        available_online=latest.available_online,
    )

    def add(alert_type: str, status: str) -> None:
        state.alerts.append(
            Alert(
                store_id=store_id,
                sku=sku,
                alert_type=alert_type,
                stage=stage,
                status=status,
                price_cents=latest.price_cents,
                prev_price_cents=state.prev_price_cents,
                days_on_clearance=days,
                penny_likelihood=likelihood,
            )
        )

    if stage == PENNY_STAGE:
        if is_verified:
            add(PENNY_VERIFIED, "verified")
        else:
            add(PENNY_ESTIMATED, "estimated")
    else:
        if stage > prev_stage:
            add(STAGE_DROP, "observed")
        if stage >= 1 and likelihood >= LIKELY_THRESHOLD:
            add(PENNY_LIKELY, "estimated")
    return state


def load_history(conn: sqlite3.Connection, store_id: str, sku: str) -> list[Snapshot]:
    rows = conn.execute(
        """SELECT price_cents, observed_at, source, available_online
           FROM price_snapshots WHERE store_id = ? AND sku = ?
           ORDER BY observed_at, id""",
        (store_id, sku),
    ).fetchall()
    return [
        Snapshot(r["price_cents"], parse_ts(r["observed_at"]), r["source"],
                 bool(r["available_online"]))
        for r in rows
    ]


def has_verified_penny(conn: sqlite3.Connection, store_id: str, sku: str) -> bool:
    row = conn.execute(
        """SELECT 1 FROM receipt_verifications
           WHERE store_id = ? AND sku = ? AND price_cents = 1 LIMIT 1""",
        (store_id, sku),
    ).fetchone()
    return row is not None


def tracked_items(
    conn: sqlite3.Connection,
    *,
    store_id: str | None = None,
    zip_code: str | None = None,
    sku: str | None = None,
) -> list[sqlite3.Row]:
    """(store, SKU) pairs that have at least one snapshot, with optional filters."""
    query = """SELECT DISTINCT ps.store_id, ps.sku, i.name, i.category, s.zip_code,
                      i.upc, i.model_number, i.regular_price_cents, i.image_url,
                      loc.aisle, loc.bay
               FROM price_snapshots ps
               JOIN items i ON i.sku = ps.sku
               JOIN stores s ON s.store_id = ps.store_id
               LEFT JOIN item_locations loc
                      ON loc.store_id = ps.store_id AND loc.sku = ps.sku
               WHERE 1 = 1"""
    params: list[str] = []
    for column, value in (("ps.store_id", store_id), ("s.zip_code", zip_code), ("ps.sku", sku)):
        if value is not None:
            query += f" AND {column} = ?"
            params.append(value)
    query += " ORDER BY ps.store_id, i.category, ps.sku"
    return conn.execute(query, params).fetchall()


def evaluate_tracked(
    conn: sqlite3.Connection, row: sqlite3.Row, as_of: datetime | None = None
) -> ItemState:
    return evaluate_item(
        row["store_id"],
        row["sku"],
        load_history(conn, row["store_id"], row["sku"]),
        verified_penny=has_verified_penny(conn, row["store_id"], row["sku"]),
        as_of=as_of,
    )


def run_diff(
    conn: sqlite3.Connection,
    *,
    store_id: str | None = None,
    zip_code: str | None = None,
    sku: str | None = None,
    as_of: datetime | None = None,
) -> list[Alert]:
    """Evaluate tracked items and persist alerts. Returns only newly created alerts."""
    as_of = as_of or utc_now()
    new_alerts: list[Alert] = []
    for row in tracked_items(conn, store_id=store_id, zip_code=zip_code, sku=sku):
        state = evaluate_tracked(conn, row, as_of)
        for alert in state.alerts:
            cur = conn.execute(
                """INSERT OR IGNORE INTO alerts
                       (store_id, sku, alert_type, stage, status, price_cents,
                        prev_price_cents, days_on_clearance, penny_likelihood, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (alert.store_id, alert.sku, alert.alert_type, alert.stage, alert.status,
                 alert.price_cents, alert.prev_price_cents, alert.days_on_clearance,
                 alert.penny_likelihood, to_iso(as_of)),
            )
            if cur.rowcount == 1:
                alert.item_name = row["name"]
                alert.zip_code = row["zip_code"]
                new_alerts.append(alert)
    conn.commit()
    return new_alerts
