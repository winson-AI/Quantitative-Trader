"""Single-machine state. Each write commits atomically, including the whole bar series."""

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .catalog import STARTERS

DB = Path(
    os.getenv(
        "QUANTFLOW_DB", Path(__file__).resolve().parents[1] / ".data/quantflow.sqlite3"
    )
)


@contextmanager
def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=10)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS records (area TEXT, key TEXT, value TEXT, PRIMARY KEY(area,key))"
        )
        if not conn.execute("SELECT 1 FROM records WHERE area = 'setup'").fetchone():
            for a in STARTERS:
                conn.execute(
                    "INSERT INTO records VALUES ('watch',?,?)",
                    (a["symbol"], json.dumps(a)),
                )
            conn.execute("INSERT INTO records VALUES ('setup','initialized','true')")


def write(area, key, value):
    write_many([(area, key, value)])


def write_many(rows):
    """Persist a snapshot and its associated journal entries together."""
    with connect() as conn:
        conn.executemany(
            "INSERT INTO records VALUES (?,?,?) ON CONFLICT(area,key) DO UPDATE SET value=excluded.value",
            (
                (
                    area,
                    key,
                    json.dumps(
                        value,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    ),
                )
                for area, key, value in rows
            ),
        )


def delete(area, key):
    with connect() as conn:
        conn.execute("DELETE FROM records WHERE area=? AND key=?", (area, key))


def get(area, key, default=None):
    with connect() as conn:
        row = conn.execute(
            "SELECT value FROM records WHERE area=? AND key=?", (area, key)
        ).fetchone()
    return json.loads(row[0]) if row else default


def items(area):
    with connect() as conn:
        rows = conn.execute(
            "SELECT key,value FROM records WHERE area=? ORDER BY rowid", (area,)
        ).fetchall()
    return {k: json.loads(v) for k, v in rows}


def recent(area, limit):
    with connect() as conn:
        rows = conn.execute(
            "SELECT value FROM records WHERE area=? ORDER BY rowid DESC LIMIT ?",
            (area, limit),
        ).fetchall()
    return [json.loads(row[0]) for row in rows]
