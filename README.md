# <img src="src/static/logo.png" alt="" width="40" align="top"> PennyBot

Local-first tracker for clearance markdown stages (`.06` -> `.04` -> `.03` -> `.02` -> `$0.01`)
at a single test store (Charlottesville, VA, ZIP 22901). Data comes only from local CSV
imports, manual scans and mock snapshots; nothing is fetched from retailer sites.

```
python -m src.cli seed
python -m src.cli run-diff
python -m src.cli import-csv data/sample_import.csv
python -m src.cli submit-scan --sku 1003456 --price-cents 1
python -m src.cli status
python -m src.cli serve          # dashboard at http://127.0.0.1:8765
python -m src.cli set-location --sku 1003456 --aisle 01 --bay 012
pytest
```

Product photos: drop `<sku>.jpg` into `data/images/`, or set an image URL with
`set-location --image-url` or a CSV `image_url` column.

Hosted dashboard: enable GitHub Pages (Settings -> Pages -> Source: GitHub Actions). It
rebuilds on every push to `main` and daily, from the CSVs in `data/observations/`.

See `CLAUDE.md` for architecture and data conventions.
