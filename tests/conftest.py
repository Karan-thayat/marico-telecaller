"""Shared fixtures. Every test gets a fresh database imported from the real workbook into a temp file."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, db, importer  # noqa: E402


@pytest.fixture(autouse=True)
def offline_providers(monkeypatch):
    """The regular suite stays offline even when the demo has live credentials."""
    monkeypatch.setattr(config, "NLU_PROVIDER", "rules")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OMS_OUTBOX", tmp_path / "oms_outbox")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.sqlite")
    c = db.connect(tmp_path / "test.sqlite")
    report = importer.import_workbook(c)
    assert report.ok, report.errors
    yield c
    c.close()


def stock(conn, distributor_id: str, sku_id: str) -> int:
    return conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?",
                        (distributor_id, sku_id)).fetchone()[0]


def count(conn, table: str, where: str = "1=1", params: tuple = ()) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
