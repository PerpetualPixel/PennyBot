"""Command-line interface: ``python -m src.cli <command>``."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from . import alerts, catalog, diff_engine, ingest, web
from .db import connect, parse_ts, utc_now
from .seed_data import SAMPLE_ITEMS


def seed(conn: sqlite3.Connection, now=None) -> tuple[int, int]:
    """Load the placeholder store and sample SKUs. Safe to run repeatedly."""
    now = now or utc_now()
    catalog.upsert_store(conn)
    items_added = snapshots_added = 0
    for item in SAMPLE_ITEMS:
        catalog.upsert_item(
            conn, item["sku"], name=item["name"], category=item["category"],
            upc=item["upc"], regular_price_cents=item["regular_price_cents"],
        )
        if catalog.get_location(conn, catalog.STORE_ID, item["sku"]) is None:
            catalog.set_location(conn, catalog.STORE_ID, item["sku"], item["aisle"], item["bay"])
        already = conn.execute(
            "SELECT 1 FROM price_snapshots WHERE store_id = ? AND sku = ? LIMIT 1",
            (catalog.STORE_ID, item["sku"]),
        ).fetchone()
        if already:
            continue
        items_added += 1
        snapshots_added += ingest.load_mock_history(
            conn, store_id=catalog.STORE_ID, sku=item["sku"], history=item["history"], now=now
        )
        if item.get("verified_scan"):
            ingest.submit_scan(
                conn, sku=item["sku"], price_cents=1, observed_at=now,
                note="seed: sample verified register scan",
            )
            snapshots_added += 1
    conn.commit()
    return items_added, snapshots_added


def cmd_seed(conn, args) -> int:
    items_added, snapshots_added = seed(conn)
    store = catalog.get_store(conn, catalog.STORE_ID)
    print(f"Store: {store['store_id']} - {store['name']}, "
          f"{store['city']}, {store['state']} {store['zip_code']}")
    print(f"Seeded {items_added} SKUs with {snapshots_added} price snapshots "
          f"({len(SAMPLE_ITEMS) - items_added} already present).")
    print()
    _print_status(conn, store_id=catalog.STORE_ID)
    return 0


def _print_status(conn, **filters) -> None:
    header = f"{'SKU':<9}{'CATEGORY':<10}{'ITEM':<54}{'PRICE':>9}  {'STAGE':<8}{'WKS':>4}{'LIKELY':>8}  STATUS"
    print(header)
    print("-" * len(header))
    for row in diff_engine.tracked_items(conn, **filters):
        state = diff_engine.evaluate_tracked(conn, row)
        if state.stage == diff_engine.PENNY_STAGE:
            status = "verified" if state.verified_penny else "estimated"
        else:
            status = "-"
        print(f"{row['sku']:<9}{(row['category'] or ''):<10}{row['name'][:52]:<54}"
              f"{alerts.format_cents(state.price_cents):>9}  "
              f"{diff_engine.STAGE_LABELS[state.stage]:<8}{state.weeks_on_clearance:>4}"
              f"{state.penny_likelihood:>7}%  {status}")


def _run_and_report(conn, **filters) -> int:
    new_alerts = diff_engine.run_diff(conn, **filters)
    if not new_alerts:
        print("No new alerts.")
        return 0
    alerts.print_alerts(new_alerts)
    print(f"\n{len(new_alerts)} new alert(s).")
    try:
        if alerts.send_webhook(new_alerts):
            print("Sent to webhook.")
    except OSError as exc:
        print(f"warning: webhook delivery failed: {exc}", file=sys.stderr)
    return 0


def cmd_run_diff(conn, args) -> int:
    return _run_and_report(
        conn, store_id=args.store_id, zip_code=args.zip,
        as_of=parse_ts(args.as_of) if args.as_of else None,
    )


def cmd_import_csv(conn, args) -> int:
    if catalog.get_store(conn, args.store_id) is None:
        print(f"error: unknown store {args.store_id!r} (run `seed` first)", file=sys.stderr)
        return 2
    try:
        result = ingest.import_csv(conn, args.path, store_id=args.store_id)
    except (OSError, ingest.IngestError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Imported {result.imported} snapshot(s) from {args.path}.")
    for error in result.errors:
        print(f"  skipped {error}", file=sys.stderr)
    return 1 if result.errors else 0


def cmd_submit_scan(conn, args) -> int:
    try:
        ingest.submit_scan(
            conn, sku=args.sku, price_cents=args.price_cents, store_id=args.store_id,
            method=args.method, note=args.note, aisle=args.aisle, bay=args.bay,
        )
    except ingest.IngestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Recorded {args.method} for SKU {args.sku} at "
          f"{alerts.format_cents(args.price_cents)} (store {args.store_id}).")
    return _run_and_report(conn, store_id=args.store_id, sku=args.sku)


def cmd_set_location(conn, args) -> int:
    if catalog.get_item(conn, args.sku) is None or catalog.get_store(conn, args.store_id) is None:
        print(f"error: unknown SKU {args.sku!r} or store {args.store_id!r}", file=sys.stderr)
        return 2
    if not (args.aisle or args.bay or args.image_url or args.model):
        print("error: give at least one of --aisle, --bay, --model, --image-url", file=sys.stderr)
        return 2
    if args.image_url:
        if not args.image_url.lower().startswith(("http://", "https://")):
            print("error: --image-url must be an http(s) URL", file=sys.stderr)
            return 2
        catalog.upsert_item(conn, args.sku, image_url=args.image_url)
    if args.model:
        catalog.upsert_item(conn, args.sku, model_number=args.model)
    if args.aisle or args.bay:
        catalog.set_location(conn, args.store_id, args.sku, args.aisle, args.bay)
    conn.commit()
    print(f"Updated SKU {args.sku}.")
    return 0


def cmd_serve(conn, args) -> int:
    web.serve(args.db, host=args.host, port=args.port)
    return 0


def cmd_build_site(conn, args) -> int:
    notice = None
    if args.from_csv is not None:
        files = sorted(Path(args.from_csv).glob("*.csv"))
        if files:
            catalog.upsert_store(conn)
            failed = False
            for path in files:
                result = ingest.import_csv(conn, str(path), require_timestamp=True)
                print(f"Imported {result.imported} snapshot(s) from {path}.")
                for error in result.errors:
                    failed = True
                    print(f"  {path}: {error}", file=sys.stderr)
            if failed:
                print("error: fix the rows above; the site was not built", file=sys.stderr)
                return 1
        else:
            seed(conn)
            notice = (f"Sample data: these items, prices and locations are made up and are "
                      f"not real products or prices at any store. Add a CSV of your own observations to "
                      f"{args.from_csv}/ to replace it.")
    path = web.export_site(conn, args.out, notice=notice)
    print(f"Wrote {path}")
    return 0


def cmd_status(conn, args) -> int:
    _print_status(conn, store_id=args.store_id, zip_code=args.zip)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pennybot", description=__doc__)
    parser.add_argument("--db", help="SQLite path (default: $PENNYBOT_DB or ./pennybot.db)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("seed", help="load the placeholder store and sample SKUs")
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("run-diff", help="evaluate latest snapshots and print new alerts")
    p.add_argument("--store-id")
    p.add_argument("--zip", help="only stores in this ZIP code")
    p.add_argument("--as-of", help="ISO-8601 time to evaluate at (default: now)")
    p.set_defaults(func=cmd_run_diff)

    p = sub.add_parser("import-csv", help="import observed shelf prices from a local CSV")
    p.add_argument("path")
    p.add_argument("--store-id", default=catalog.STORE_ID)
    p.set_defaults(func=cmd_import_csv)

    p = sub.add_parser("submit-scan", help="log a verified in-store scan or receipt")
    p.add_argument("--sku", required=True)
    p.add_argument("--price-cents", required=True, type=int)
    p.add_argument("--store-id", default=catalog.STORE_ID)
    p.add_argument("--method", choices=ingest.VALID_METHODS, default="scan")
    p.add_argument("--note")
    p.add_argument("--aisle", help="aisle where you found it")
    p.add_argument("--bay", help="bay where you found it")
    p.set_defaults(func=cmd_submit_scan)

    p = sub.add_parser("set-location", help="record an item's aisle/bay or picture URL")
    p.add_argument("--sku", required=True)
    p.add_argument("--aisle")
    p.add_argument("--bay")
    p.add_argument("--image-url")
    p.add_argument("--model", help="manufacturer model number, e.g. HD67726W-1208D2")
    p.add_argument("--store-id", default=catalog.STORE_ID)
    p.set_defaults(func=cmd_set_location)

    p = sub.add_parser("serve", help="open the local dashboard (http://127.0.0.1:8765)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("build-site", help="write the dashboard as static files")
    p.add_argument("--out", default="_site")
    p.add_argument("--from-csv", metavar="DIR",
                   help="load every CSV in DIR first (use a fresh --db); sample data if none")
    p.set_defaults(func=cmd_build_site)

    p = sub.add_parser("status", help="show the current stage of every tracked SKU")
    p.add_argument("--store-id")
    p.add_argument("--zip")
    p.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    conn = connect(args.db)
    try:
        return args.func(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
