"""SQLite storage for the plant map.

This database belongs to the plant map app ONLY. It is a copy of readings that
the bridge pushes in. Nothing here is ever written back to CMS, FunnelCloud or
the OPC server: the app has no connection details for those systems at all.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("PLANTMAP_DATA", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "plantmap.db"

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS layout (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    background TEXT,            -- file name inside data/uploads
    width REAL, height REAL,    -- coordinate space of the background
    cad_file TEXT,              -- original DXF, kept so layers can be re-rendered
    updated TEXT
);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,        -- must match the id the bridge sends, e.g. IMM-07
    name TEXT NOT NULL,
    kind TEXT NOT NULL,         -- machine | storage | resin | dunnage | area | poi
    subtype TEXT,               -- IMM, press, robot, rack, silo, gaylord, restroom ...
    polygon TEXT NOT NULL,      -- JSON [[x,y], ...] in background coordinates
    props TEXT NOT NULL DEFAULT '{}'  -- JSON: capacity, tonnage, changeover_min, efficiency, notes ...
);

CREATE TABLE IF NOT EXISTS latest (
    asset TEXT NOT NULL, metric TEXT NOT NULL,
    value TEXT, num REAL, ts TEXT NOT NULL,
    PRIMARY KEY (asset, metric)
);

CREATE TABLE IF NOT EXISTS history (
    asset TEXT NOT NULL, metric TEXT NOT NULL,
    num REAL, value TEXT, ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history_idx ON history(asset, metric, ts);

CREATE TABLE IF NOT EXISTS status_events (
    asset TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    start_ts TEXT NOT NULL, end_ts TEXT
);
CREATE INDEX IF NOT EXISTS status_events_idx ON status_events(asset, start_ts);

CREATE TABLE IF NOT EXISTS inventory (
    part TEXT NOT NULL, location TEXT NOT NULL, qty REAL NOT NULL, ts TEXT NOT NULL,
    PRIMARY KEY (part, location)
);

CREATE TABLE IF NOT EXISTS resin_inventory (
    resin TEXT NOT NULL, location TEXT NOT NULL, kg REAL NOT NULL, ts TEXT NOT NULL,
    PRIMARY KEY (resin, location)
);

CREATE TABLE IF NOT EXISTS parts (
    id TEXT PRIMARY KEY,
    description TEXT,
    resin TEXT,
    part_weight_g REAL DEFAULT 0,
    cavities INTEGER DEFAULT 1,
    cycle_time_s REAL DEFAULT 30,
    mold TEXT,
    min_stock REAL DEFAULT 0,
    machines TEXT NOT NULL DEFAULT '[]'   -- JSON list of machine ids that can run it
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part TEXT NOT NULL,
    qty REAL NOT NULL,
    due TEXT NOT NULL,          -- ISO date or datetime of required delivery
    customer TEXT,
    note TEXT,
    created TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, source TEXT, accepted INTEGER, rejected INTEGER, detail TEXT
);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "uploads").mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


_conn: sqlite3.Connection | None = None


def get() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = connect()
        _conn.executescript(SCHEMA)
    return _conn


def reset_for_tests(path: Path) -> None:
    global _conn, DB_PATH, DATA_DIR
    if _conn is not None:
        _conn.close()
    DATA_DIR = path
    DB_PATH = path / "plantmap.db"
    _conn = None


@contextmanager
def tx():
    conn = get()
    with _lock:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def rows(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in get().execute(sql, args).fetchall()]


def row(sql: str, args: tuple = ()) -> dict | None:
    with _lock:
        r = get().execute(sql, args).fetchone()
        return dict(r) if r else None


def setting(key: str, default):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    with tx() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))
