"""Import the synthetic workbook into SQLite without modifying the source file.

`import_workbook` rebuilds every table from scratch, so it doubles as the safe "reset demo state" action.
It returns a report with row counts, hard validation errors and softer discrepancies (e.g. README claims).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

from . import config, db

REQUIRED_HEADERS = {
    "Retailer_Master": ["Retailer_ID", "Retailer_Name", "City", "State", "Preferred_Language", "Outlet_Type",
                        "Retailer_Segment", "Distributor_ID", "Synthetic_Contact_ID", "Estimated_Monthly_Sales_INR"],
    "Product_Master": ["SKU_ID", "Brand", "Product_Name", "Pack_Size", "Category", "MRP_INR",
                       "Distributor_Billing_Price_INR", "Selling_Unit", "MOQ_Units"],
    "Purchase_History": ["Transaction_ID", "Retailer_ID", "SKU_ID", "Order_Date", "Last_Order_Quantity_Units",
                         "Previous_Order_Quantity_Units", "Average_Monthly_Quantity_Units", "Days_Since_Last_Order"],
    "Distributor_Inventory": ["Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status", "Last_Updated"],
    "Retailer_Preferences": ["Retailer_ID", "Preferred_Calling_Window", "Preferred_Language", "Preferred_Brands",
                             "Purchase_Frequency_Days", "Typical_Order_Value_INR", "Cross_Sell_Opportunity",
                             "Do_Not_Call_Flag"],
    "Call_Scenarios": ["Scenario_ID", "Scenario_Name", "Retailer_Statement_or_Setup", "Expected_Agent_Behaviour",
                       "Pass_Criteria"],
}
WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")


@dataclass
class ImportReport:
    source: str = ""
    source_sha256: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)          # invalid data: import refuses to continue
    discrepancies: list[str] = field(default_factory=list)   # documentation vs data mismatches, kept for the audit
    facts: dict[str, object] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"source": self.source, "source_sha256": self.source_sha256, "counts": self.counts, "ok": self.ok,
                "errors": self.errors, "discrepancies": self.discrepancies, "facts": self.facts}


def sha256_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _to_paise(value) -> int:
    paise = Decimal(str(value)) * 100
    if paise != paise.to_integral_value():
        raise ValueError(f"price {value!r} has sub-paise precision")
    return int(paise)


def _iso_date(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value).strip()).isoformat()


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def read_sheets(path: Path) -> tuple[dict[str, list[dict]], dict[str, str], list[str]]:
    """Read-only load. Returns (rows per sheet, README key/values, structural errors)."""
    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    errors: list[str] = []
    sheets: dict[str, list[dict]] = {}
    for name, required in REQUIRED_HEADERS.items():
        if name not in wb.sheetnames:
            errors.append(f"missing sheet {name}")
            continue
        it = wb[name].iter_rows(values_only=True)
        headers = [str(h).strip() if h is not None else "" for h in next(it)]
        missing = [h for h in required if h not in headers]
        if missing:
            errors.append(f"{name}: missing columns {missing}")
            continue
        sheets[name] = [dict(zip(headers, row)) for row in it if any(cell is not None for cell in row)]
    readme = {}
    if "README" in wb.sheetnames:
        for row in wb["README"].iter_rows(values_only=True):
            if row and row[0] and len(row) > 1 and row[1]:
                readme[str(row[0]).strip()] = str(row[1]).strip()
    wb.close()
    return sheets, readme, errors


def validate(sheets: dict[str, list[dict]], readme: dict[str, str], report: ImportReport) -> None:
    err = report.errors.append
    rm, pm, ph = sheets["Retailer_Master"], sheets["Product_Master"], sheets["Purchase_History"]
    inv, rp, cs = sheets["Distributor_Inventory"], sheets["Retailer_Preferences"], sheets["Call_Scenarios"]

    def unique(rows, keyfn, label):
        seen, dupes = set(), set()
        for r in rows:
            k = keyfn(r)
            (dupes if k in seen else seen).add(k)
        if dupes:
            err(f"{label}: duplicate keys {sorted(map(str, dupes))[:5]}")
        return seen

    for name, rows in sheets.items():
        for i, r in enumerate(rows, start=2):
            blanks = [k for k in REQUIRED_HEADERS[name] if r.get(k) is None or (isinstance(r.get(k), str) and not r[k].strip())]
            if blanks:
                err(f"{name} row {i}: required fields blank {blanks}")

    retailer_ids = unique(rm, lambda r: r["Retailer_ID"], "Retailer_Master.Retailer_ID")
    sku_ids = unique(pm, lambda r: r["SKU_ID"], "Product_Master.SKU_ID")
    unique(ph, lambda r: r["Transaction_ID"], "Purchase_History.Transaction_ID")
    unique(ph, lambda r: (r["Retailer_ID"], r["SKU_ID"]), "Purchase_History.(Retailer_ID, SKU_ID)")
    inv_keys = unique(inv, lambda r: (r["Distributor_ID"], r["SKU_ID"]), "Distributor_Inventory.(Distributor_ID, SKU_ID)")
    pref_ids = unique(rp, lambda r: r["Retailer_ID"], "Retailer_Preferences.Retailer_ID")
    unique(cs, lambda r: r["Scenario_ID"], "Call_Scenarios.Scenario_ID")

    # Joins
    for r in ph:
        if r["Retailer_ID"] not in retailer_ids:
            err(f"Purchase_History {r['Transaction_ID']}: unknown retailer {r['Retailer_ID']}")
        if r["SKU_ID"] not in sku_ids:
            err(f"Purchase_History {r['Transaction_ID']}: unknown SKU {r['SKU_ID']}")
    for r in inv:
        if r["SKU_ID"] not in sku_ids:
            err(f"Distributor_Inventory {r['Distributor_ID']}/{r['SKU_ID']}: unknown SKU")
    if pref_ids != retailer_ids:
        err(f"Retailer_Preferences IDs differ from Retailer_Master: {sorted(pref_ids ^ retailer_ids)[:5]}")
    inv_distributors = {d for d, _ in inv_keys}
    for r in rm:
        if r["Distributor_ID"] not in inv_distributors:
            err(f"Retailer {r['Retailer_ID']}: distributor {r['Distributor_ID']} has no inventory rows")
    missing_pairs = [(d, s) for d in sorted(inv_distributors) for s in sorted(sku_ids) if (d, s) not in inv_keys]
    if missing_pairs:
        report.discrepancies.append(f"{len(missing_pairs)} distributor-SKU pairs have no stock row; treated as unverified, not available")

    # Values
    for r in pm:
        for col in ("MRP_INR", "Distributor_Billing_Price_INR"):
            try:
                if _to_paise(r[col]) <= 0:
                    err(f"Product {r['SKU_ID']}: {col} must be positive")
            except Exception as exc:  # noqa: BLE001
                err(f"Product {r['SKU_ID']}: bad {col}: {exc}")
        if not _is_int(r["MOQ_Units"]) or r["MOQ_Units"] < 1:
            err(f"Product {r['SKU_ID']}: MOQ_Units must be an integer >= 1")
    for r in inv:
        q = r["Available_Stock_Units"]
        if not _is_int(q) or q < 0:
            err(f"Inventory {r['Distributor_ID']}/{r['SKU_ID']}: stock must be a non-negative integer")
        elif (q == 0) != (str(r["Stock_Status"]).strip().lower() == "out of stock"):
            err(f"Inventory {r['Distributor_ID']}/{r['SKU_ID']}: status {r['Stock_Status']!r} contradicts units {q}")
    implied_refs = set()
    for r in ph:
        for col in ("Last_Order_Quantity_Units", "Previous_Order_Quantity_Units", "Average_Monthly_Quantity_Units", "Days_Since_Last_Order"):
            if not _is_int(r[col]) or r[col] < 0:
                err(f"Purchase_History {r['Transaction_ID']}: {col} must be a non-negative integer")
        try:
            d = date.fromisoformat(_iso_date(r["Order_Date"]))
            if _is_int(r["Days_Since_Last_Order"]):
                implied_refs.add(date.fromordinal(d.toordinal() + r["Days_Since_Last_Order"]).isoformat())
        except Exception:  # noqa: BLE001
            err(f"Purchase_History {r['Transaction_ID']}: bad Order_Date {r['Order_Date']!r}")
    lang_by_id = {r["Retailer_ID"]: r["Preferred_Language"] for r in rm}
    for r in rp:
        if not WINDOW_RE.match(str(r["Preferred_Calling_Window"]).strip()):
            err(f"Preferences {r['Retailer_ID']}: bad calling window {r['Preferred_Calling_Window']!r}")
        if str(r["Do_Not_Call_Flag"]).strip() not in ("Yes", "No"):
            err(f"Preferences {r['Retailer_ID']}: Do_Not_Call_Flag must be Yes/No")
        if not _is_int(r["Purchase_Frequency_Days"]) or r["Purchase_Frequency_Days"] < 1:
            err(f"Preferences {r['Retailer_ID']}: Purchase_Frequency_Days must be a positive integer")
        if lang_by_id.get(r["Retailer_ID"]) != r["Preferred_Language"]:
            report.discrepancies.append(f"{r['Retailer_ID']}: language differs between master and preferences; master is used")

    # Facts and documentation discrepancies
    stock_dates = sorted({_iso_date(r["Last_Updated"]) for r in inv})
    dnc = sorted(r["Retailer_ID"] for r in rp if str(r["Do_Not_Call_Flag"]).strip() == "Yes")
    name_counts: dict[str, int] = {}
    for r in rm:
        name_counts[r["Retailer_Name"]] = name_counts.get(r["Retailer_Name"], 0) + 1
    report.facts = {
        "stock_snapshot_dates": stock_dates,
        "history_reference_dates": sorted(implied_refs),
        "do_not_call_retailers": dnc,
        "languages": {lang: sum(1 for r in rm if r["Preferred_Language"] == lang) for lang in sorted({r["Preferred_Language"] for r in rm})},
        "out_of_stock_pairs": sum(1 for r in inv if r["Available_Stock_Units"] == 0),
        "duplicate_retailer_names": sum(1 for c in name_counts.values() if c > 1),
        "selling_units": sorted({r["Selling_Unit"] for r in pm}),
    }
    records = readme.get("Records", "")
    claimed_inv = re.search(r"(\d[\d,]*)\s+distributor-SKU inventory rows", records)
    if claimed_inv and int(claimed_inv.group(1).replace(",", "")) != len(inv):
        report.discrepancies.append(f"README claims {claimed_inv.group(1)} inventory rows; sheet has {len(inv)}")
    claimed_cs = re.search(r"(\d+)\s+test scenarios", records)
    if claimed_cs and int(claimed_cs.group(1)) != len(cs):
        report.discrepancies.append(f"README claims {claimed_cs.group(1)} scenarios; sheet has {len(cs)}")
    gold_packs = sorted(r["Pack_Size"] for r in pm if r["Product_Name"] == "Saffola Gold")
    if len(gold_packs) > 1:
        report.discrepancies.append(f"README says Saffola Gold is 1-litre packs; catalogue has packs {gold_packs}. Litres must be clarified to a pack")
    if len(implied_refs) > 1:
        report.discrepancies.append(f"Purchase history implies several reference dates: {sorted(implied_refs)}")
    if dnc:
        report.discrepancies.append(f"Do-not-call retailers {dnc} can never be dialled (includes the brief's sample 'Sharma' retailer if R001)")
    report.discrepancies.append("No box/carton-to-unit conversion is supplied; box quantities must be clarified")
    report.discrepancies.append("Inventory is distributor stock; retailer shelf stock is not in the data and must be asked")


def import_workbook(conn: sqlite3.Connection, path: Path | None = None, demo_now: str | None = None) -> ImportReport:
    """Validate then rebuild the whole database from the workbook. Nothing is written if validation fails."""
    path = Path(path or config.WORKBOOK_PATH)
    report = ImportReport(source=str(path), source_sha256=sha256_of(path))
    sheets, readme, structural = read_sheets(path)
    report.errors.extend(structural)
    if not report.errors:
        validate(sheets, readme, report)
    report.counts = {name: len(rows) for name, rows in sheets.items()}
    if report.errors:
        return report

    db.drop_all(conn)
    db.init_schema(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("INSERT INTO retailers VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (r["Retailer_ID"], r["Retailer_Name"].strip(), r["City"].strip(), r["State"].strip(), r["Preferred_Language"].strip(),
             r["Outlet_Type"], r["Retailer_Segment"], r["Distributor_ID"], r["Synthetic_Contact_ID"],
             int(r["Estimated_Monthly_Sales_INR"])) for r in sheets["Retailer_Master"]])
        conn.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?)", [
            (r["SKU_ID"], r["Brand"].strip(), r["Product_Name"].strip(), r["Pack_Size"].strip(), r["Category"].strip(),
             _to_paise(r["MRP_INR"]), _to_paise(r["Distributor_Billing_Price_INR"]), r["Selling_Unit"].strip(),
             int(r["MOQ_Units"])) for r in sheets["Product_Master"]])
        conn.executemany("INSERT INTO purchase_history VALUES (?,?,?,?,?,?,?,?)", [
            (r["Transaction_ID"], r["Retailer_ID"], r["SKU_ID"], _iso_date(r["Order_Date"]), r["Last_Order_Quantity_Units"],
             r["Previous_Order_Quantity_Units"], r["Average_Monthly_Quantity_Units"], r["Days_Since_Last_Order"])
            for r in sheets["Purchase_History"]])
        conn.executemany("INSERT INTO inventory VALUES (?,?,?,?,?)", [
            (r["Distributor_ID"], r["SKU_ID"], r["Available_Stock_Units"], r["Stock_Status"].strip(), _iso_date(r["Last_Updated"]))
            for r in sheets["Distributor_Inventory"]])
        conn.executemany("INSERT INTO preferences VALUES (?,?,?,?,?,?,?,?)", [
            (r["Retailer_ID"], r["Preferred_Calling_Window"].strip(), r["Preferred_Language"].strip(), r["Preferred_Brands"].strip(),
             r["Purchase_Frequency_Days"], int(r["Typical_Order_Value_INR"]), r["Cross_Sell_Opportunity"].strip(),
             1 if r["Do_Not_Call_Flag"].strip() == "Yes" else 0) for r in sheets["Retailer_Preferences"]])
        conn.executemany("INSERT INTO test_scenarios VALUES (?,?,?,?,?)", [
            (r["Scenario_ID"], r["Scenario_Name"], r["Retailer_Statement_or_Setup"], r["Expected_Agent_Behaviour"], r["Pass_Criteria"])
            for r in sheets["Call_Scenarios"]])
        conn.execute("INSERT INTO settings(key, value) VALUES ('demo_now', ?)", (demo_now or config.DEFAULT_DEMO_NOW,))
        conn.execute("INSERT INTO settings(key, value) VALUES ('source_sha256', ?)", (report.source_sha256,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    if sha256_of(path) != report.source_sha256:
        report.errors.append("source workbook changed during import")
    return report


def main() -> None:
    import json
    conn = db.connect(config.DB_PATH)
    report = import_workbook(conn)
    print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False))
    for out in config.OMS_OUTBOX.glob("*.json"):
        out.unlink()
    raise SystemExit(0 if report.ok else 1)


if __name__ == "__main__":
    main()
