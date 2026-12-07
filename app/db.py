"""SQLite 数据层：端子分组、实测通断读数、验收单三张表。"""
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
