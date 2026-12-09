"""Check local voice step by step and print the exact fix for the first thing that is wrong.

Usage:  python scripts/voice_doctor.py          # settings, packages, model files, then load the models and run a spoken round trip
        python scripts/voice_doctor.py --quick  # settings, packages and files only

This checks the server side (recognition and speech). The microphone and speaker of your computer are checked in the
browser: panel "4 · Test voice" on the evaluator page.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from app.voice.diagnostics import diagnose
    report = diagnose(deep="--quick" not in sys.argv)
    for check in report["checks"]:
        mark = "ok  " if check["ok"] else ("FAIL" if check["required"] else "note")
        print(f"[{mark}] {check['name']}: {check['detail']}")
        if check["fix"]:
            print(f"       fix: {check['fix']}")
    print()
    if report["available"]:
        print("Local voice is ready. Start the server (python -m app.server) and choose 'Local speech' on the page.")
        return 0
    print("Local voice is NOT available:", report["summary"])
    print("Do this:", report["fix"])
    print("Until it is fixed the page offers typed testing only, which is not a voice demo.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
