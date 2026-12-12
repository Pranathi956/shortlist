"""Tiny storage layer: SQLite on your laptop, Postgres when DATABASE_URL is set."""
import os
import sqlite3
from contextlib import contextmanager

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
SQLITE_PATH = os.environ.get("SQLITE_PATH", "shortlist.db")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL, mcp_key TEXT UNIQUE NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tests (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL,
        role TEXT NOT NULL, intro TEXT NOT NULL, time_limit INTEGER NOT NULL,
        status TEXT NOT NULL, slug TEXT UNIQUE NOT NULL,
        questions TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS submissions (
        id TEXT PRIMARY KEY, test_id TEXT NOT NULL, name TEXT NOT NULL,
        email TEXT NOT NULL, started_at DOUBLE PRECISION NOT NULL,
        submitted_at DOUBLE PRECISION, answers TEXT NOT NULL,
        grades TEXT NOT NULL, summary TEXT NOT NULL,
        UNIQUE (test_id, email))""",
]


@contextmanager
def _connect():
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(DATABASE_URL, row_factory=dict_row) as con:
            yield con
    else:
        con = sqlite3.connect(SQLITE_PATH, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()


def _sql(q):
    return q.replace("?", "%s") if DATABASE_URL else q


def run(q, *args):
    with _connect() as con:
        con.execute(_sql(q), args)


def one(q, *args):
    with _connect() as con:
        row = con.execute(_sql(q), args).fetchone()
        return dict(row) if row else None


def many(q, *args):
    with _connect() as con:
        return [dict(r) for r in con.execute(_sql(q), args).fetchall()]


def init():
    for statement in SCHEMA:
        run(statement)
