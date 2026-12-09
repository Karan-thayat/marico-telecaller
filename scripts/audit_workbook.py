"""Read-only audit of the synthetic workbook: counts, keys, joins, units, stock, windows, languages, DNC flags.

Usage:  python scripts/audit_workbook.py [path-to-xlsx]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, importer  # noqa: E402


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else config.WORKBOOK_PATH
    before = importer.sha256_of(path)
    sheets, readme, structural = importer.read_sheets(path)
    report = importer.ImportReport(source=str(path), source_sha256=before, errors=list(structural))
    if not structural:
        importer.validate(sheets, readme, report)
    report.counts = {name: len(rows) for name, rows in sheets.items()}
    out = report.as_dict()
    if not structural:
        prefs, inv = sheets["Retailer_Preferences"], sheets["Distributor_Inventory"]
        out["calling_windows"] = dict(Counter(r["Preferred_Calling_Window"] for r in prefs))
        out["stock_status"] = dict(Counter(r["Stock_Status"] for r in inv))
        out["cross_sell_hints"] = dict(Counter(r["Cross_Sell_Opportunity"] for r in prefs))
        out["purchase_frequency_days"] = {"min": min(r["Purchase_Frequency_Days"] for r in prefs), "max": max(r["Purchase_Frequency_Days"] for r in prefs)}
        out["distributors"] = dict(Counter(r["Distributor_ID"] for r in sheets["Retailer_Master"]))
    out["source_unchanged"] = importer.sha256_of(path) == before
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
