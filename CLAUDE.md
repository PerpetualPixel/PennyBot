# CLAUDE.md — Local Clearance & Penny Tracker (Charlottesville Test)

## Goal
Build a small, local-first MVP that tracks Home Depot clearance price transitions (e.g., `.06` -> `.04` -> `.03` -> `.02` -> `$0.01`) for a single store location (Charlottesville, VA) and fires local alerts when a SKU drops stages or gets verified at `$0.01`.

## Architecture
- **Stack:** Python 3.12+ CLI (stdlib only at runtime) + SQLite for local dev, easily portable to Postgres later.
- **Core modules:**
  1. `src/catalog.py` — Master SKU/UPC list and store config (`STORE_ID`, `ZIP_CODE=22901`).
  2. `src/ingest.py` — Compliant ingestion layer supporting:
     - Synthetic/mock price snapshots for testing state transitions.
     - Manual CSV import of SKUs and observed shelf prices.
     - User-submitted scan/receipt records (`source="crowdsourced"`).
     - Strict rule: **do not** implement WAF/CAPTCHA bypasses, proxy rotation, or aggressive scraping against retailer endpoints. Only query authorized/public APIs or local fixtures, respecting rate limits. The current code makes no retailer network requests at all.
  3. `src/db.py` — SQLite schema for `items`, `stores`, `price_snapshots` (append-only time-series), `alerts`, and `receipt_verifications`.
  4. `src/diff_engine.py` — Compares latest snapshot against prior state:
     - Flags markdown-ladder drops (`.06`, `.04`, `.03`, `.02`, `$0.01`).
     - Tracks days/weeks elapsed since first clearance tag date.
     - Scores "penny likelihood" (e.g., `>= 14 weeks` on clearance or `.03/.02` going offline).
  5. `src/alerts.py` — Console + optional webhook formatter (Discord) for state-change alerts filtered by store/ZIP. The webhook is only used when `PENNYBOT_WEBHOOK_URL` is set.
  6. `src/web.py` — Local dashboard (stdlib `http.server`, bound to 127.0.0.1): tracked items sorted by penny likelihood with description, picture, retail price and aisle/bay. Also serves `/api/items` as JSON.
  7. `src/seed_data.py` — Placeholder Charlottesville store and sample SKUs (not real store data).

## Data Conventions
- Always store prices in integer cents (`price_cents`) to avoid float rounding bugs.
- Keep `price_snapshots` append-only (enforced by triggers) with UTC ISO-8601 timestamps.
- Distinguish `estimated` (ladder/history-based) vs. `verified` (confirmed `$0.01` register scan/receipt) statuses explicitly. Plain stage drops carry status `observed`.
- Alerts are deduplicated by `(store_id, sku, alert_type, stage)`.
- Aisle/bay is per store (`item_locations`) and user-entered: `set-location`, `submit-scan --aisle/--bay`, or CSV `aisle`/`bay` columns. Seeded locations are placeholders.
- Pictures are user-supplied: a file named `<sku>.jpg|jpeg|png|webp|gif` in `data/images/` (or `PENNYBOT_IMAGES`), or an http(s) `image_url` on the item. Nothing is downloaded from retailer sites.
- Hosted dashboard: `.github/workflows/pages.yml` publishes a static build to GitHub Pages on every push to `main` and once a day. Its only data source is the CSVs in `data/observations/` (rows need `observed_at`; `verified=1` marks a register scan/receipt). With no CSV there it shows sample data. The local SQLite file is never published.
- Items carry an optional manufacturer `model_number` (CSV column `model`, or `set-location --model`). The dashboard shows it with a plain link to a homedepot.com search for the user to click; the app itself never requests that page.
- The database path is `PENNYBOT_DB` or `--db`, defaulting to `./pennybot.db`.

## Commands
- `pytest` — Run unit tests for diff logic, markdown detection, and alert deduplication.
- `python -m src.cli seed` — Load sample Charlottesville test SKUs and multi-week price history.
- `python -m src.cli run-diff` — Evaluate latest snapshots and print newly triggered alerts.
- `python -m src.cli import-csv <file>` — Import observed shelf prices (`sku,price_cents` required; see `data/sample_import.csv`).
- `python -m src.cli submit-scan --sku <SKU> --price-cents 1` — Log a verified in-store scan.
- `python -m src.cli serve` — Open the dashboard at http://127.0.0.1:8765 (`--port` to change).
- `python -m src.cli set-location --sku <SKU> --aisle 12 --bay 004` — Record where an item is shelved (`--image-url` sets its picture, `--model` its model number).
- `python -m src.cli --db /tmp/build.db build-site --out _site --from-csv data/observations` — Build the static site exactly as CI does.
- `python -m src.cli status` — Show the current stage of every tracked SKU.
