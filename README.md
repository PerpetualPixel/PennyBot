# PennyBot

Local-first tracker for clearance markdown stages (`.06` -> `.04` -> `.03` -> `.02` -> `$0.01`)
at a single test store (Charlottesville, VA, ZIP 22901). Data comes only from local CSV
imports, manual scans and mock snapshots; nothing is fetched from retailer sites.

```
python -m src.cli seed
python -m src.cli run-diff
python -m src.cli import-csv data/sample_import.csv
python -m src.cli submit-scan --sku 1003456 --price-cents 1
python -m src.cli status
pytest
```

See `CLAUDE.md` for architecture and data conventions.
