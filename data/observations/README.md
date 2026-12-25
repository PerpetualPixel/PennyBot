# Your observations (source for the hosted dashboard)

Every `*.csv` file in this folder is loaded each time the site is built. Add a row each
time you see a price in the store, commit, and the dashboard rebuilds itself.
Until a CSV exists here, the site shows sample data.

Required columns: `sku`, `price_cents`, `observed_at` (UTC, e.g. `2026-12-20T15:30:00Z`).
Optional: `model` (manufacturer model number, shown with a look-up link), `name`, `category`, `upc`, `regular_price_cents`, `aisle`, `bay`, `image_url`,
`available_online` (1/0), `verified` (1 = you scanned it at the register or have the receipt).

```csv
sku,price_cents,observed_at,name,category,regular_price_cents,aisle,bay,verified
1234567,2206,2026-11-01T16:00:00Z,Example Work Light,lighting,2998,12,004,
1234567,1403,2026-12-06T16:00:00Z,,,,,,
1234567,1,2026-12-20T16:00:00Z,,,,,,1
```

Name, category, retail price and location only need to appear once per SKU.
