"""Milestone A: workbook import, validation, joins, demo clock and call eligibility."""
from __future__ import annotations

import shutil

import openpyxl
import pytest

from app import clock, config, db, eligibility, importer
from tests.conftest import count


def test_import_counts_and_source_untouched(conn):
    before = importer.sha256_of(config.WORKBOOK_PATH)
    report = importer.import_workbook(conn)
    assert report.ok and report.errors == []
    assert report.counts == {"Retailer_Master": 100, "Product_Master": 20, "Purchase_History": 1000,
                             "Distributor_Inventory": 200, "Retailer_Preferences": 100, "Call_Scenarios": 19}
    assert importer.sha256_of(config.WORKBOOK_PATH) == before == report.source_sha256
    for table, n in (("retailers", 100), ("products", 20), ("purchase_history", 1000), ("inventory", 200), ("preferences", 100), ("test_scenarios", 19)):
        assert count(conn, table) == n


def test_known_discrepancies_are_reported(conn):
    report = importer.import_workbook(conn)
    text = " | ".join(report.discrepancies)
    assert "README claims 100 inventory rows; sheet has 200" in text
    assert "README claims 20 scenarios; sheet has 19" in text
    assert "Saffola Gold" in text and "5 litre" in text
    assert report.facts["do_not_call_retailers"] == ["R001", "R025", "R082"]
    assert report.facts["stock_snapshot_dates"] == ["2026-11-20"]
    assert report.facts["history_reference_dates"] == ["2026-11-20"]
    assert report.facts["out_of_stock_pairs"] == 16


def test_joins_are_complete(conn):
    assert count(conn, "purchase_history h LEFT JOIN retailers r USING (retailer_id)", "r.retailer_id IS NULL") == 0
    assert count(conn, "purchase_history h LEFT JOIN products p USING (sku_id)", "p.sku_id IS NULL") == 0
    # every history row can be stock-checked at the retailer's own mapped distributor
    missing = conn.execute(
        "SELECT COUNT(*) FROM purchase_history h JOIN retailers r USING (retailer_id) "
        "LEFT JOIN inventory i ON i.distributor_id = r.distributor_id AND i.sku_id = h.sku_id WHERE i.sku_id IS NULL").fetchone()[0]
    assert missing == 0
    assert conn.execute("SELECT billing_price_paise, mrp_paise FROM products WHERE sku_id = 'P001'").fetchone()[:] == (17600, 22000)


def test_invalid_workbook_is_rejected_and_database_untouched(conn, tmp_path):
    bad = tmp_path / "bad.xlsx"
    shutil.copyfile(config.WORKBOOK_PATH, bad)
    wb = openpyxl.load_workbook(bad)
    wb["Distributor_Inventory"]["C2"] = -5                       # negative stock
    wb["Purchase_History"]["C2"] = "P999"                        # orphan SKU
    wb["Retailer_Master"]["A3"] = wb["Retailer_Master"]["A2"].value  # duplicate key
    wb.save(bad)
    report = importer.import_workbook(conn, bad)
    assert not report.ok
    joined = " | ".join(report.errors)
    assert "non-negative integer" in joined and "unknown SKU P999" in joined and "duplicate keys" in joined
    assert count(conn, "retailers") == 100  # previous good import still in place


def test_scenarios_are_not_runtime_context():
    """No runtime module may read the scenario fixtures."""
    for path in (config.ROOT / "app").rglob("*.py"):
        if path.name in ("importer.py", "db.py"):
            continue
        assert "test_scenarios" not in path.read_text(encoding="utf-8"), path


def test_demo_clock_is_kolkata_and_configurable(conn):
    now = clock.get_now(conn)
    assert now.isoformat() == "2026-11-20T11:00:00+05:30"
    assert clock.set_now(conn, "2026-11-21T17:30:00").isoformat() == "2026-11-21T17:30:00+05:30"


@pytest.mark.parametrize("rid", ["R001", "R025", "R082"])
def test_do_not_call_always_wins(conn, rid):
    for when in ("2026-11-20T10:30:00", "2026-11-20T16:00:00", "2026-11-20T18:00:00"):
        clock.set_now(conn, when)
        for override in (False, True):
            e = eligibility.evaluate(conn, rid, demo_override=override)
            assert not e.eligible and e.blocked_by == "do_not_call"
    # even a consented callback cannot unblock a DNC retailer
    conn.execute("INSERT INTO callbacks(session_id, retailer_id, requested_text, scheduled_at, consent, status, created_at) "
                 "VALUES ('s', ?, 'x', '2026-11-20T16:00:00+05:30', 1, 'scheduled', '2026-11-20T10:00:00+05:30')", (rid,))
    clock.set_now(conn, "2026-11-20T16:05:00")
    assert eligibility.evaluate(conn, rid, demo_override=True).blocked_by == "do_not_call"


def test_calling_window_in_local_time(conn):
    # R064 window 10:00-12:00
    clock.set_now(conn, "2026-11-20T11:00:00")
    assert eligibility.evaluate(conn, "R064").eligible
    clock.set_now(conn, "2026-11-20T12:00:00")
    e = eligibility.evaluate(conn, "R064")
    assert not e.eligible and e.blocked_by == "outside_window"
    clock.set_now(conn, "2026-11-20T09:59:00")
    assert eligibility.evaluate(conn, "R064").blocked_by == "outside_window"
    clock.set_now(conn, "2026-11-20T08:00:00")
    assert eligibility.evaluate(conn, "R064", demo_override=True).blocked_by == "outside_global_hours"


def test_cadence_uses_clock_not_stale_column(conn):
    # Make every SKU for R064 freshly ordered relative to a custom clock -> not due.
    conn.execute("UPDATE purchase_history SET order_date = '2026-11-19' WHERE retailer_id = 'R064'")
    e = eligibility.evaluate(conn, "R064")
    assert not e.eligible and e.blocked_by == "not_due" and e.due_skus == 0
    clock.set_now(conn, "2026-12-05T11:00:00")  # 16 days later, frequency is 15
    e = eligibility.evaluate(conn, "R064")
    assert e.eligible and e.due_skus == 10


def test_retry_limits(conn):
    eligibility.record_attempt(conn, "R064", "no_answer", None, clock.parse_local("2026-11-20T10:05:00"))
    clock.set_now(conn, "2026-11-20T11:00:00")
    assert eligibility.evaluate(conn, "R064").blocked_by == "retry_gap"
    eligibility.record_attempt(conn, "R064", "no_answer", None, clock.parse_local("2026-11-20T10:30:00"))
    assert eligibility.evaluate(conn, "R064").blocked_by == "retry_limit_day"
    assert eligibility.evaluate(conn, "R064", demo_override=True).eligible


def test_consented_callback_overrides_window_but_not_early(conn):
    # R064 window is 10:00-12:00; callback agreed for 17:00.
    conn.execute("INSERT INTO callbacks(session_id, retailer_id, requested_text, scheduled_at, consent, status, created_at) "
                 "VALUES ('s', 'R064', 'after 5', '2026-11-20T17:00:00+05:30', 1, 'scheduled', '2026-11-20T11:00:00+05:30')")
    clock.set_now(conn, "2026-11-20T11:30:00")
    assert eligibility.evaluate(conn, "R064").blocked_by == "callback_pending"
    clock.set_now(conn, "2026-11-20T17:10:00")
    e = eligibility.evaluate(conn, "R064")
    assert e.eligible and e.callback_due
    # an unconsented callback row never makes a retailer eligible
    conn.execute("UPDATE callbacks SET consent = 0")
    assert eligibility.evaluate(conn, "R064").blocked_by == "outside_window"


def test_missing_stock_row_is_unverified_not_available(conn):
    from app import actions
    conn.execute("DELETE FROM inventory WHERE distributor_id = 'D007' AND sku_id = 'P001'")
    s = actions.check_stock(conn, "R064", "P001")
    assert s.status == "unverified" and s.available_units is None


def test_fixture_expectations_match_workbook(conn):
    def row(sql, *p):
        return conn.execute(sql, p).fetchone()
    assert row("SELECT name, city, preferred_language, distributor_id FROM retailers WHERE retailer_id='R064'")[:] == ("Mahalaxmi Agency", "Indore", "Hindi", "D007")
    assert row("SELECT calling_window, purchase_frequency_days, do_not_call FROM preferences WHERE retailer_id='R064'")[:] == ("10:00-12:00", 15, 0)
    assert row("SELECT available_units FROM inventory WHERE distributor_id='D007' AND sku_id='P001'")[0] == 26
    assert row("SELECT available_units FROM inventory WHERE distributor_id='D007' AND sku_id='P006'")[0] == 19
    assert row("SELECT available_units FROM inventory WHERE distributor_id='D007' AND sku_id='P002'")[0] == 0
    assert 10 * 17600 + 10 * 16800 == 344000
    assert row("SELECT name, distributor_id FROM retailers WHERE retailer_id='R023'")[:] == ("Patel Agency", "D003")
    assert row("SELECT available_units FROM inventory WHERE distributor_id='D003' AND sku_id='P002'")[0] == 134
    assert row("SELECT available_units FROM inventory WHERE distributor_id='D003' AND sku_id='P006'")[0] == 167
    assert 6 * 8400 + 12 * 16800 == 252000
