"""SQLite schema and connection helpers.

Workbook-sourced tables are read-only at runtime except `inventory`, which is the *simulated* distributor stock
and is decremented inside the order-commit transaction. Drafts, orders and service tasks are separate tables.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SOURCE_TABLES = ("retailers", "products", "purchase_history", "inventory", "preferences", "test_scenarios")
RUNTIME_TABLES = ("call_sessions", "transcript", "draft_versions", "orders", "order_lines", "callbacks", "handoffs",
                  "opt_outs", "demand_signals", "call_attempts", "action_log", "events", "turn_requests")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS retailers (
  retailer_id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, state TEXT NOT NULL,
  preferred_language TEXT NOT NULL, outlet_type TEXT NOT NULL, segment TEXT NOT NULL,
  distributor_id TEXT NOT NULL, contact_id TEXT NOT NULL, est_monthly_sales_inr INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS products (
  sku_id TEXT PRIMARY KEY, brand TEXT NOT NULL, product_name TEXT NOT NULL, pack_size TEXT NOT NULL,
  category TEXT NOT NULL, mrp_paise INTEGER NOT NULL CHECK (mrp_paise > 0),
  billing_price_paise INTEGER NOT NULL CHECK (billing_price_paise > 0),
  selling_unit TEXT NOT NULL, moq_units INTEGER NOT NULL CHECK (moq_units >= 1));

CREATE TABLE IF NOT EXISTS purchase_history (
  transaction_id TEXT PRIMARY KEY, retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
  sku_id TEXT NOT NULL REFERENCES products(sku_id), order_date TEXT NOT NULL,
  last_qty INTEGER NOT NULL, prev_qty INTEGER NOT NULL, avg_monthly_qty INTEGER NOT NULL,
  days_since_last_order INTEGER NOT NULL, UNIQUE (retailer_id, sku_id));

CREATE TABLE IF NOT EXISTS inventory (
  distributor_id TEXT NOT NULL, sku_id TEXT NOT NULL REFERENCES products(sku_id),
  available_units INTEGER NOT NULL CHECK (available_units >= 0), stock_status TEXT NOT NULL,
  last_updated TEXT NOT NULL, PRIMARY KEY (distributor_id, sku_id));

CREATE TABLE IF NOT EXISTS preferences (
  retailer_id TEXT PRIMARY KEY REFERENCES retailers(retailer_id), calling_window TEXT NOT NULL,
  preferred_language TEXT NOT NULL, preferred_brands TEXT NOT NULL, purchase_frequency_days INTEGER NOT NULL,
  typical_order_value_inr INTEGER NOT NULL, cross_sell_opportunity TEXT NOT NULL,
  do_not_call INTEGER NOT NULL CHECK (do_not_call IN (0, 1)));

-- Scenario fixtures: used by tests and docs only. No runtime module reads this table.
CREATE TABLE IF NOT EXISTS test_scenarios (
  scenario_id TEXT PRIMARY KEY, name TEXT NOT NULL, setup TEXT NOT NULL, expected TEXT NOT NULL, pass_criteria TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS call_sessions (
  session_id TEXT PRIMARY KEY, retailer_id TEXT NOT NULL, distributor_id TEXT NOT NULL,
  started_at TEXT NOT NULL, ended_at TEXT, outcome TEXT, language TEXT NOT NULL,
  channel TEXT NOT NULL, state_json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS transcript (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, ts TEXT NOT NULL,
  speaker TEXT NOT NULL CHECK (speaker IN ('agent', 'retailer', 'system')), text TEXT NOT NULL,
  language TEXT, meta_json TEXT);

CREATE TABLE IF NOT EXISTS draft_versions (
  session_id TEXT NOT NULL, version INTEGER NOT NULL, lines_json TEXT NOT NULL, reason TEXT NOT NULL,
  created_at TEXT NOT NULL, PRIMARY KEY (session_id, version));

CREATE TABLE IF NOT EXISTS orders (
  order_id TEXT PRIMARY KEY, session_id TEXT NOT NULL UNIQUE, idempotency_key TEXT NOT NULL UNIQUE,
  retailer_id TEXT NOT NULL, distributor_id TEXT NOT NULL, confirmation_status TEXT NOT NULL,
  confirmed_at TEXT NOT NULL, currency TEXT NOT NULL, total_paise INTEGER NOT NULL CHECK (total_paise > 0),
  basket_version INTEGER NOT NULL, readback_hash TEXT NOT NULL, oms_status TEXT NOT NULL, payload_json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS order_lines (
  order_id TEXT NOT NULL REFERENCES orders(order_id), line_no INTEGER NOT NULL, sku_id TEXT NOT NULL,
  product_name TEXT NOT NULL, pack_size TEXT NOT NULL, selling_unit TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK (quantity > 0), unit_billing_price_paise INTEGER NOT NULL,
  line_value_paise INTEGER NOT NULL, PRIMARY KEY (order_id, line_no));

CREATE TABLE IF NOT EXISTS callbacks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, retailer_id TEXT NOT NULL,
  requested_text TEXT NOT NULL, scheduled_at TEXT NOT NULL, consent INTEGER NOT NULL CHECK (consent IN (0, 1)),
  status TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS handoffs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, retailer_id TEXT NOT NULL,
  kind TEXT NOT NULL, summary TEXT NOT NULL, priority TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
  details_json TEXT);

CREATE TABLE IF NOT EXISTS opt_outs (
  retailer_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, source_text TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS demand_signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, retailer_id TEXT NOT NULL,
  kind TEXT NOT NULL, sku_id TEXT, detail TEXT NOT NULL, created_at TEXT NOT NULL,
  distributor_id TEXT, requested_qty INTEGER, available_units INTEGER, unit_price_paise INTEGER,
  outcome TEXT, mentions INTEGER NOT NULL DEFAULT 1, updated_at TEXT);

CREATE TABLE IF NOT EXISTS call_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, retailer_id TEXT NOT NULL, attempted_at TEXT NOT NULL,
  result TEXT NOT NULL, session_id TEXT);

-- Evaluator decision trail: plain facts and rule outcomes, never model reasoning.
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL,
  basket_version INTEGER, summary TEXT NOT NULL, detail_json TEXT, at_utc TEXT);

-- Idempotent turn submission: a repeated client_turn_id returns the stored response and changes nothing.
CREATE TABLE IF NOT EXISTS turn_requests (
  session_id TEXT NOT NULL, client_turn_id TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY (session_id, client_turn_id));

CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, ts TEXT NOT NULL, action TEXT NOT NULL,
  args_json TEXT NOT NULL, result_json TEXT NOT NULL);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    """Autocommit connection; transactions are opened explicitly with BEGIN IMMEDIATE where atomicity matters."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # A database created by an earlier build keeps its tables; add the column introduced later.
    if "at_utc" not in {r["name"] for r in conn.execute("PRAGMA table_info(events)")}:
        conn.execute("ALTER TABLE events ADD COLUMN at_utc TEXT")


def drop_all(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    for table in RUNTIME_TABLES + SOURCE_TABLES + ("settings",):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute("PRAGMA foreign_keys = ON")
