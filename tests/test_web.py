import json
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from src import catalog, cli, ingest, web
from src.db import connect, init_db

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PENNYBOT_IMAGES", str(tmp_path / "images"))
    c = connect(":memory:")
    catalog.upsert_store(c)
    yield c
    c.close()


def add_item(conn, sku, name, history, regular=5000, category="tools"):
    catalog.upsert_item(conn, sku, name=name, category=category, regular_price_cents=regular)
    for weeks_ago, price in history:
        ingest.record_snapshot(
            conn, store_id=catalog.STORE_ID, sku=sku, price_cents=price,
            source="synthetic", observed_at=NOW - timedelta(weeks=weeks_ago),
        )


def test_rows_sorted_by_likelihood_with_details(conn):
    add_item(conn, "A", "Early", [(2, 5000), (1, 3706)])
    add_item(conn, "B", "Penny", [(9, 5000), (8, 3706), (0, 1)])
    add_item(conn, "C", "Late", [(12, 5000), (10, 2504), (1, 1203)])
    add_item(conn, "D", "Regular", [(1, 5000)])
    catalog.set_location(conn, catalog.STORE_ID, "C", "12", "004")
    rows = web.dashboard_rows(conn, as_of=NOW)
    assert [r["sku"] for r in rows] == ["B", "C", "A", "D"]
    likelihoods = [r["penny_likelihood"] for r in rows]
    assert likelihoods == sorted(likelihoods, reverse=True)
    late = rows[1]
    assert (late["aisle"], late["bay"]) == ("12", "004")
    assert late["regular_price_cents"] == 5000
    assert late["percent_off"] == 76
    assert rows[0]["penny_status"] == "estimated"
    assert rows[3]["percent_off"] is None and rows[3]["aisle"] is None


def test_page_shows_description_retail_price_and_location(conn):
    add_item(conn, "C", "Late <b>Item</b>", [(10, 2504), (1, 1203)])
    catalog.set_location(conn, catalog.STORE_ID, "C", "12", "004")
    add_item(conn, "D", "No Location", [(1, 3706)])
    html = web.render_page(web.dashboard_rows(conn, as_of=NOW), catalog.get_store(conn, catalog.STORE_ID))
    assert "Late &lt;b&gt;Item&lt;/b&gt;" in html and "<b>Item</b>" not in html
    assert "Retail <s>$50.00</s>" in html
    assert "Aisle 12 · Bay 004" in html
    assert "Aisle/bay not recorded" in html
    assert "22901" in html
    assert html.index("Late &lt;b&gt;") < html.index("No Location")


def test_image_sources(conn, tmp_path):
    add_item(conn, "A", "Url", [(1, 3706)])
    add_item(conn, "B", "Local", [(1, 3706)])
    add_item(conn, "C", "None", [(1, 3706)])
    catalog.upsert_item(conn, "A", image_url="https://example.com/a.jpg")
    catalog.upsert_item(conn, "C", image_url="javascript:alert(1)")
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "B.png").write_bytes(b"png")
    images = {r["sku"]: r["image"] for r in web.dashboard_rows(conn, as_of=NOW)}
    assert images == {"A": "https://example.com/a.jpg", "B": "/images/B", "C": None}
    assert web.find_local_image("../B") is None


def test_location_partial_update_keeps_other_field(conn):
    add_item(conn, "A", "Thing", [(1, 3706)])
    catalog.set_location(conn, catalog.STORE_ID, "A", "12", "004")
    catalog.set_location(conn, catalog.STORE_ID, "A", bay="009")
    loc = catalog.get_location(conn, catalog.STORE_ID, "A")
    assert (loc["aisle"], loc["bay"]) == ("12", "009")


def test_import_csv_with_location_and_image(conn, tmp_path):
    path = tmp_path / "in.csv"
    path.write_text(
        "sku,price_cents,name,aisle,bay,image_url\n"
        "777,1203,Thing,14,002,https://example.com/t.jpg\n"
        "888,1203,Bad,,,ftp://example.com/t.jpg\n"
    )
    result = ingest.import_csv(conn, str(path))
    assert result.imported == 1 and len(result.errors) == 1
    loc = catalog.get_location(conn, catalog.STORE_ID, "777")
    assert (loc["aisle"], loc["bay"]) == ("14", "002")
    assert catalog.get_item(conn, "777")["image_url"] == "https://example.com/t.jpg"


def test_old_database_gets_image_column():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE items (sku TEXT PRIMARY KEY, upc TEXT, name TEXT NOT NULL, "
              "category TEXT, regular_price_cents INTEGER)")
    init_db(c)
    assert "image_url" in {row[1] for row in c.execute("PRAGMA table_info(items)")}


def test_server_serves_page_api_and_images(tmp_path, monkeypatch, capsys):
    images = tmp_path / "images"
    images.mkdir()
    (images / "1004571.jpg").write_bytes(b"jpegbytes")
    monkeypatch.setenv("PENNYBOT_IMAGES", str(images))
    db = str(tmp_path / "t.db")
    assert cli.main(["--db", db, "seed"]) == 0
    assert cli.main(["--db", db, "set-location", "--sku", "1003390", "--aisle", "10", "--bay", "021"]) == 0
    assert cli.main(["--db", db, "set-location", "--sku", "nope", "--aisle", "1"]) == 2
    server = web.make_server(db, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "Items to check for penny prices" in page
        assert "Glacier Bay Single-Handle Kitchen Faucet" in page
        assert 'src="/images/1004571"' in page
        items = json.loads(urllib.request.urlopen(base + "/api/items").read())
        assert len(items) == 10
        assert items[0]["penny_likelihood"] == 100
        bulbs = next(i for i in items if i["sku"] == "1003390")
        assert (bulbs["aisle"], bulbs["bay"]) == ("10", "021")
        assert json.loads(urllib.request.urlopen(base + "/api/items?zip=99999").read()) == []
        with urllib.request.urlopen(base + "/images/1004571") as resp:
            assert resp.headers["Content-Type"] == "image/jpeg"
            assert resp.read() == b"jpegbytes"
        with urllib.request.urlopen(base + "/logo.png") as resp:
            assert resp.headers["Content-Type"] == "image/png"
            assert resp.read()[:8] == b"\x89PNG\r\n\x1a\n"
        assert 'src="logo.png"' in page
        for bad in ("/images/..%2F..%2Fetc%2Fpasswd", "/images/nope", "/other"):
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(base + bad)
            assert err.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_build_site_sample_fallback_and_static_images(tmp_path, monkeypatch, capsys):
    images = tmp_path / "images"
    images.mkdir()
    (images / "1004571.jpg").write_bytes(b"jpegbytes")
    monkeypatch.setenv("PENNYBOT_IMAGES", str(images))
    empty = tmp_path / "obs"
    empty.mkdir()
    out = tmp_path / "site"
    assert cli.main(["--db", str(tmp_path / "a.db"), "build-site", "--out", str(out),
                     "--from-csv", str(empty)]) == 0
    page = (out / "index.html").read_text()
    assert "Sample data:" in page and "Updated 20" in page
    assert 'src="images/1004571.jpg"' in page
    assert (out / "images" / "1004571.jpg").read_bytes() == b"jpegbytes"
    assert (out / ".nojekyll").exists()
    assert (out / "logo.png").read_bytes()[:4] == b"\x89PNG"
    assert len(json.loads((out / "items.json").read_text())) == 10


def test_build_site_from_csv(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PENNYBOT_IMAGES", str(tmp_path / "none"))
    obs = tmp_path / "obs"
    obs.mkdir()
    (obs / "mine.csv").write_text(
        "sku,price_cents,observed_at,name,regular_price_cents,aisle,bay,verified\n"
        "555,2206,2026-01-01T16:00:00Z,My Light,2998,12,004,\n"
        "555,502,2026-02-01T16:00:00Z,,,,,\n"
        "555,1,2026-03-01T16:00:00Z,,,,,1\n"
    )
    out = tmp_path / "site"
    assert cli.main(["--db", str(tmp_path / "b.db"), "build-site", "--out", str(out),
                     "--from-csv", str(obs)]) == 0
    items = json.loads((out / "items.json").read_text())
    assert [(i["sku"], i["penny_status"], i["aisle"], i["regular_price_cents"]) for i in items] == [
        ("555", "verified", "12", 2998)
    ]
    page = (out / "index.html").read_text()
    assert "My Light" in page and "Sample data:" not in page

    (obs / "bad.csv").write_text("sku,price_cents\n555,1203\n")  # no observed_at
    assert cli.main(["--db", str(tmp_path / "c.db"), "build-site", "--out", str(tmp_path / "s2"),
                     "--from-csv", str(obs)]) == 1
    assert "observed_at is required" in capsys.readouterr().err


def test_model_number_shown_searchable_and_linked(conn, tmp_path):
    add_item(conn, "A", "Faucet", [(1, 3706)])
    add_item(conn, "B", "No Model", [(1, 3706)])
    catalog.upsert_item(conn, "A", model_number="HD67726W-1208D2")
    rows = web.dashboard_rows(conn, as_of=NOW)
    assert {r["sku"]: r["model_number"] for r in rows} == {"A": "HD67726W-1208D2", "B": None}
    html = web.render_page(rows)
    assert html.count("Model# ") == 1
    assert "Model# HD67726W-1208D2" in html
    assert 'href="https://www.homedepot.com/s/HD67726W-1208D2"' in html
    assert "hd67726w-1208d2" in html  # in the card's search text

    path = tmp_path / "m.csv"
    path.write_text("sku,price_cents,model\nC,2206,ABC 12/3\n")
    assert ingest.import_csv(conn, str(path)).imported == 1
    assert catalog.get_item(conn, "C")["model_number"] == "ABC 12/3"
    assert "/s/ABC%2012%2F3" in web.render_page(web.dashboard_rows(conn, as_of=NOW))


def test_set_model_via_cli(tmp_path, capsys):
    db = str(tmp_path / "t.db")
    assert cli.main(["--db", db, "seed"]) == 0
    assert cli.main(["--db", db, "set-location", "--sku", "1007725", "--model", "X-1"]) == 0
    c = connect(db)
    assert catalog.get_item(c, "1007725")["model_number"] == "X-1"
    c.close()
