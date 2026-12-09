"""Text replay of a scripted call against a fresh in-memory import. A functional check only - NOT evidence that voice works.

Usage:  python scripts/replay.py R064 "haan boliye" "Parachute ka stock kam hai" ...
        python scripts/replay.py --now 2026-11-20T12:30:00 R023 "haan boliye"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import clock, config, db, importer  # noqa: E402
from app.dialogue import CallBlocked, DialogueManager  # noqa: E402


def main(argv: list[str]) -> int:
    now = None
    if argv and argv[0] == "--now":
        now, argv = argv[1], argv[2:]
    if not argv:
        print(__doc__)
        return 2
    retailer, turns = argv[0], argv[1:]
    conn = db.connect(":memory:")
    config.OMS_OUTBOX = Path("/tmp/marico_replay_outbox")
    assert importer.import_workbook(conn).ok
    if now:
        clock.set_now(conn, now)
    dm = DialogueManager(conn)
    try:
        r = dm.start_call(retailer)
    except CallBlocked as blocked:
        print("CALL BLOCKED:", blocked.eligibility.blocked_by, blocked.eligibility.reasons)
        return 1
    print(f"AGENT   : {r['reply']}")
    for text in turns:
        print(f"RETAILER: {text}")
        r = DialogueManager(conn).handle_turn(r["session_id"], text)
        print(f"AGENT   : {r['reply']}   [{r['phase']}/{r['pending']}] basket={[(l['sku_id'], l['quantity']) for l in r['basket']['lines']]}")
        if r["ended"]:
            break
    if not r["ended"]:
        r = DialogueManager(conn).hangup(r["session_id"])
    print("OUTCOME :", r["outcome"])
    if r["order"]:
        print(json.dumps(r["order"], indent=2, ensure_ascii=False))
    for table in ("orders", "callbacks", "handoffs", "opt_outs", "demand_signals"):
        rows = [dict(x) for x in conn.execute(f"SELECT * FROM {table}")]
        if rows:
            print(table.upper(), json.dumps([{k: v for k, v in x.items() if k != "payload_json"} for x in rows], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
