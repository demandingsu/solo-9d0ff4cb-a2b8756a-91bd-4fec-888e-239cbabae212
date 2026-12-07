"""SQLite 数据层：端子分组、实测通断读数、验收单，以及转接板排线五张表。"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "data", "harness.db"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_terminals (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    terminal TEXT NOT NULL,
    PRIMARY KEY (group_id, terminal)
);
-- 同一端子只能属于一个组（否则两组实为同一网络）
CREATE UNIQUE INDEX IF NOT EXISTS uq_terminal_owner ON group_terminals(terminal);

CREATE TABLE IF NOT EXISTS readings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    terminal_a TEXT NOT NULL,
    terminal_b TEXT NOT NULL,
    result     TEXT NOT NULL CHECK (result IN ('connected', 'disconnected')),
    status     TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'voided')),
    note       TEXT,
    created_at TEXT NOT NULL,
    voided_at  TEXT
);

CREATE TABLE IF NOT EXISTS certificates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    number        TEXT NOT NULL UNIQUE,
    status        TEXT NOT NULL DEFAULT 'valid' CHECK (status IN ('valid', 'revoked')),
    issued_at     TEXT NOT NULL,
    revoked_at    TEXT,
    revoke_reason TEXT,
    snapshot      TEXT NOT NULL
);

-- 转接板：夹具测孔（要测的端子组）、可用中转孔、跳线能接的孔对（含成品标记）
CREATE TABLE IF NOT EXISTS adapter_test_points (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    group_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adapter_relay_holes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adapter_jumpers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    hole_a     TEXT NOT NULL,
    hole_b     TEXT NOT NULL,
    in_stock   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (hole_a, hole_b)
);

-- 现场实报已压接的跳线（排不全也保留）
CREATE TABLE IF NOT EXISTS adapter_crimp_reports (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    hole_a     TEXT NOT NULL,
    hole_b     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (hole_a, hole_b)
);

-- 接线图：active=现用，superseded=被新图取代，disabled=排不全被停用
CREATE TABLE IF NOT EXISTS adapter_plans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    status          TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'superseded', 'disabled')),
    reason          TEXT,
    relays_snapshot TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT NOT NULL,
    closed_at       TEXT
);

CREATE TABLE IF NOT EXISTS adapter_plan_routes (
    plan_id    INTEGER NOT NULL REFERENCES adapter_plans(id) ON DELETE CASCADE,
    test_point TEXT NOT NULL,
    group_name TEXT NOT NULL,
    pin        TEXT NOT NULL,
    relay      TEXT
);

CREATE TABLE IF NOT EXISTS adapter_plan_jumpers (
    plan_id         INTEGER NOT NULL REFERENCES adapter_plans(id) ON DELETE CASCADE,
    hole_a          TEXT NOT NULL,
    hole_b          TEXT NOT NULL,
    in_stock        INTEGER NOT NULL,
    already_crimped INTEGER NOT NULL
);
"""


def db_path() -> str:
    """每次连接时读取环境变量，便于测试切换数据库文件。"""
    return os.environ.get("HARNESS_DB_PATH", DEFAULT_DB_PATH)


@contextmanager
def connect():
    path = db_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
