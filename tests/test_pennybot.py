import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from src import alerts, catalog, cli, diff_engine, ingest
from src.db import connect
from src.diff_engine import (
    PENNY_ESTIMATED,
    PENNY_LIKELY,
    PENNY_VERIFIED,
    STAGE_DROP,
    Snapshot,
    classify_stage,
    evaluate_item,
    penny_likelihood,
)

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def hist(*entries):
    """Build history from (weeks_ago, price_cents[, online]) tuples."""
    return [
        Snapshot(e[1], NOW - timedelta(weeks=e[0]), "synthetic", e[2] if len(e) > 2 else True)
        for e in entries
    ]


def evaluate(*entries, verified=False):
    return evaluate_item("S", "1", hist(*entries), verified_penny=verified, as_of=NOW)


def types(state):
    return [a.alert_type for a in state.alerts]


@pytest.fixture
def conn():
    c = connect(":memory:")
    catalog.upsert_store(c)
    catalog.upsert_item(c, "111", name="Test Widget", category="tools")
    c.commit()
    yield c
    c.close()


def add(conn, weeks_ago, price_cents, online=True, sku="111"):
    ingest.record_snapshot(
        conn, store_id=catalog.STORE_ID, sku=sku, price_cents=price_cents,
        source="synthetic", observed_at=NOW - timedelta(weeks=weeks_ago),
        available_online=online,
    )


# --- markdown ladder -------------------------------------------------------

@pytest.mark.parametrize(
    "price_cents,stage",
    [(12900, 0), (9706, 1), (6404, 2), (3203, 3), (1302, 4), (1, 5),
     (6, 1), (501, 0), (101, 0), (1999, 0), (2497, 0)],
)
def test_classify_stage(price_cents, stage):
    assert classify_stage(price_cents) == stage


def test_full_ladder_emits_a_drop_at_every_step():
    ladder = [(10, 5000), (8, 3706), (6, 2504), (4, 1203), (2, 502), (0, 1)]
    seen = []
    for i in range(2, len(ladder) + 1):
        state = evaluate(*ladder[:i])
        seen.append((state.prev_stage, state.stage, types(state)[0]))
    assert seen == [
        (0, 1, STAGE_DROP), (1, 2, STAGE_DROP), (2, 3, STAGE_DROP),
        (3, 4, STAGE_DROP), (4, 5, PENNY_ESTIMATED),
    ]


def test_skipped_stage_still_counts_as_drop():
    state = evaluate((3, 5000), (2, 3706), (0, 1203))
    assert (state.prev_stage, state.stage) == (1, 3)
    assert STAGE_DROP in types(state)


def test_regular_price_and_price_increase_do_not_alert():
    assert evaluate((2, 5000), (0, 4500)).alerts == []
    assert evaluate((2, 1203), (0, 2504)).alerts == []  # .03 back up to .04


def test_repeat_observation_compares_against_last_different_price():
    state = evaluate((4, 2504), (2, 1203), (1, 1203), (0, 1203))
    assert state.prev_price_cents == 2504
    assert types(state) == [STAGE_DROP]


def test_first_observation_already_on_clearance_alerts():
    state = evaluate((0, 3706))
    assert types(state) == [STAGE_DROP]
    assert state.alerts[0].prev_price_cents is None


# --- weeks on clearance / likelihood --------------------------------------

def test_weeks_on_clearance_counts_from_first_clearance_tag():
    state = evaluate((12, 5000), (10, 3706), (5, 2504), (1, 1203))
    assert state.days_on_clearance == 70
    assert state.weeks_on_clearance == 10


def test_clearance_clock_restarts_after_return_to_regular_price():
    state = evaluate((20, 3706), (10, 5000), (3, 3706))
    assert state.weeks_on_clearance == 3


def test_penny_likelihood_scoring():
    assert penny_likelihood(0, 30, False) == 0
    assert penny_likelihood(5, 0, False) == 100
    assert penny_likelihood(1, 2, False) < penny_likelihood(3, 2, False)
    assert penny_likelihood(3, 13, False) < penny_likelihood(3, 14, False)
    assert penny_likelihood(3, 4, True) > penny_likelihood(3, 4, False)
    assert penny_likelihood(1, 4, True) == penny_likelihood(1, 4, False)
    assert penny_likelihood(4, 20, True) <= 95


def test_penny_likely_when_final_stage_goes_offline():
    online = evaluate((6, 2504), (2, 1203))
    offline = evaluate((6, 2504), (2, 1203), (0, 1203, False))
    assert PENNY_LIKELY not in types(online)
    assert PENNY_LIKELY in types(offline)
    assert [a.status for a in offline.alerts if a.alert_type == PENNY_LIKELY] == ["estimated"]


# --- estimated vs verified -------------------------------------------------

def test_penny_is_estimated_without_a_verification():
    state = evaluate((2, 502), (0, 1))
    assert types(state) == [PENNY_ESTIMATED]
    assert state.alerts[0].status == "estimated"
    assert not state.verified_penny


def test_penny_is_verified_with_a_verification():
    state = evaluate((2, 502), (0, 1), verified=True)
    assert types(state) == [PENNY_VERIFIED]
    assert state.alerts[0].status == "verified"


def test_verification_flag_ignored_when_not_at_penny_price():
    state = evaluate((2, 1203), (0, 502), verified=True)
    assert types(state) == [STAGE_DROP]
    assert not state.verified_penny


def test_non_penny_scan_does_not_verify_penny(conn):
    add(conn, 2, 502)
    ingest.submit_scan(conn, sku="111", price_cents=502, observed_at=NOW - timedelta(weeks=1))
    add(conn, 0, 1)
    assert [a.alert_type for a in diff_engine.run_diff(conn, as_of=NOW)] == [PENNY_ESTIMATED]


# --- run_diff + deduplication ---------------------------------------------

def test_run_diff_deduplicates_alerts(conn):
    add(conn, 4, 5000)
    add(conn, 2, 3706)
    first = diff_engine.run_diff(conn, as_of=NOW)
    assert [(a.alert_type, a.stage) for a in first] == [(STAGE_DROP, 1)]
    assert diff_engine.run_diff(conn, as_of=NOW) == []
    add(conn, 1, 3706)  # same price observed again
    assert diff_engine.run_diff(conn, as_of=NOW) == []
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_run_diff_alerts_once_per_new_stage(conn):
    add(conn, 6, 5000)
    add(conn, 5, 3706)
    diff_engine.run_diff(conn, as_of=NOW)
    add(conn, 3, 2504)
    assert [(a.alert_type, a.stage) for a in diff_engine.run_diff(conn, as_of=NOW)] == [
        (STAGE_DROP, 2)
    ]
    assert diff_engine.run_diff(conn, as_of=NOW) == []


def test_estimated_then_verified_penny(conn):
    add(conn, 3, 502)
    add(conn, 1, 1)
    first = diff_engine.run_diff(conn, as_of=NOW)
    assert [(a.alert_type, a.status) for a in first] == [(PENNY_ESTIMATED, "estimated")]
    ingest.submit_scan(conn, sku="111", price_cents=1, observed_at=NOW)
    second = diff_engine.run_diff(conn, as_of=NOW)
    assert [(a.alert_type, a.status) for a in second] == [(PENNY_VERIFIED, "verified")]
    assert diff_engine.run_diff(conn, as_of=NOW) == []


def test_run_diff_filters_by_zip_and_store(conn):
    catalog.upsert_store(conn, "OTHER", "Other", "Richmond", "VA", "23220")
    add(conn, 1, 3706)
    ingest.record_snapshot(conn, store_id="OTHER", sku="111", price_cents=2504,
                           source="manual", observed_at=NOW)
    assert diff_engine.run_diff(conn, zip_code="99999", as_of=NOW) == []
    cville = diff_engine.run_diff(conn, zip_code="22901", as_of=NOW)
    assert [a.store_id for a in cville] == [catalog.STORE_ID]
    other = diff_engine.run_diff(conn, store_id="OTHER", as_of=NOW)
    assert [(a.store_id, a.stage) for a in other] == [("OTHER", 2)]


def test_alert_formatting(conn):
    add(conn, 3, 2504)
    add(conn, 0, 1203)
    (alert,) = diff_engine.run_diff(conn, as_of=NOW)
    text = alerts.format_alert(alert)
    assert "[STAGE DROP]" in text
    assert "SKU 111 Test Widget" in text
    assert "$25.04 -> $12.03" in text
    assert "stage .04 -> .03" in text
    assert "(22901)" in text
    assert alerts.format_cents(1) == "$0.01"


# --- db + ingest -----------------------------------------------------------

def test_price_snapshots_are_append_only(conn):
    add(conn, 0, 3706)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE price_snapshots SET price_cents = 1")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM price_snapshots")


@pytest.mark.parametrize("bad", [0, -5, 1.5, "100", True])
def test_record_snapshot_rejects_non_integer_cents(conn, bad):
    with pytest.raises(ingest.IngestError):
        ingest.record_snapshot(conn, store_id=catalog.STORE_ID, sku="111",
                               price_cents=bad, source="manual")


def test_record_snapshot_rejects_unknown_source_and_sku(conn):
    with pytest.raises(ingest.IngestError):
        ingest.record_snapshot(conn, store_id=catalog.STORE_ID, sku="111",
                               price_cents=100, source="scraper")
    with pytest.raises(ingest.IngestError):
        ingest.record_snapshot(conn, store_id=catalog.STORE_ID, sku="nope",
                               price_cents=100, source="manual")


def test_timestamps_stored_as_utc_iso(conn):
    eastern = datetime(2026, 6, 1, 8, 0, tzinfo=timezone(timedelta(hours=-4)))
    ingest.record_snapshot(conn, store_id=catalog.STORE_ID, sku="111", price_cents=100,
                           source="manual", observed_at=eastern)
    assert conn.execute("SELECT observed_at FROM price_snapshots").fetchone()[0] == (
        "2026-06-01T12:00:00Z"
    )


def test_import_csv(conn, tmp_path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "sku,price_cents,observed_at,name,category,available_online\n"
        "111,2504,2026-05-25T10:00:00Z,,,1\n"
        "222,1203,2026-05-25T10:00:00,New Item,plumbing,0\n"
        "333,12.03,,,,\n"
        ",500,,,,\n"
        "111,900,not-a-date,,,\n"
    )
    result = ingest.import_csv(conn, str(path))
    assert result.imported == 2
    assert [e.split(":")[0] for e in result.errors] == ["line 4", "line 5", "line 6"]
    assert catalog.get_item(conn, "222")["name"] == "New Item"
    assert catalog.get_item(conn, "111")["name"] == "Test Widget"  # not overwritten
    assert catalog.get_item(conn, "333") is None
    rows = conn.execute(
        "SELECT sku, source, available_online FROM price_snapshots ORDER BY sku"
    ).fetchall()
    assert [tuple(r) for r in rows] == [("111", "manual", 1), ("222", "manual", 0)]


def test_import_csv_requires_columns(conn, tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("sku,price\n111,5.00\n")
    with pytest.raises(ingest.IngestError, match="price_cents"):
        ingest.import_csv(conn, str(path))


# --- CLI -------------------------------------------------------------------

def test_cli_round_trip(tmp_path, capsys):
    db = str(tmp_path / "t.db")
    assert cli.main(["--db", db, "seed"]) == 0
    out = capsys.readouterr().out
    assert "22901" in out and "Seeded 10 SKUs" in out

    assert cli.main(["--db", db, "seed"]) == 0  # idempotent
    assert "Seeded 0 SKUs" in capsys.readouterr().out

    assert cli.main(["--db", db, "run-diff"]) == 0
    out = capsys.readouterr().out
    assert "[PENNY (VERIFIED)] | SKU 1007725" in out
    assert "[PENNY (ESTIMATED)] | SKU 1003456" in out
    assert "1009051" not in out  # control item never on clearance

    assert cli.main(["--db", db, "run-diff"]) == 0
    assert capsys.readouterr().out.strip() == "No new alerts."

    assert cli.main(["--db", db, "submit-scan", "--sku", "1003456", "--price-cents", "1"]) == 0
    assert "[PENNY (VERIFIED)] | SKU 1003456" in capsys.readouterr().out

    assert cli.main(["--db", db, "submit-scan", "--sku", "nope", "--price-cents", "1"]) == 2

    csv_path = tmp_path / "in.csv"
    csv_path.write_text("sku,price_cents\n1003390,604\n")
    assert cli.main(["--db", db, "import-csv", str(csv_path)]) == 0
    capsys.readouterr()
    assert cli.main(["--db", db, "run-diff"]) == 0
    assert "stage .06 -> .04" in capsys.readouterr().out
