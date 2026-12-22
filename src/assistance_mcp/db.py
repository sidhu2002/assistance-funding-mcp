"""SQLite connection, schema and transaction helper."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DB_PATH = "data/assistance.db"

SCHEMA = """
CREATE TABLE nonprofits (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE staff (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    name         TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('case_worker', 'program_manager', 'finance'))
);

CREATE TABLE participants (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    full_name    TEXT NOT NULL,
    UNIQUE (id, nonprofit_id)
);

CREATE TABLE funds (
    id               TEXT PRIMARY KEY,
    nonprofit_id     TEXT NOT NULL REFERENCES nonprofits(id),
    name             TEXT NOT NULL,
    allocation_cents INTEGER NOT NULL CHECK (allocation_cents >= 0),
    committed_cents  INTEGER NOT NULL DEFAULT 0 CHECK (committed_cents >= 0),
    paid_cents       INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    UNIQUE (id, nonprofit_id),
    CHECK (committed_cents + paid_cents <= allocation_cents)
);

CREATE TABLE requests (
    id              TEXT PRIMARY KEY,
    nonprofit_id    TEXT NOT NULL REFERENCES nonprofits(id),
    participant_id  TEXT NOT NULL,
    fund_id         TEXT NOT NULL,
    purpose         TEXT NOT NULL,
    amount_cents    INTEGER NOT NULL CHECK (amount_cents > 0),
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'rejected', 'paid')),
    idempotency_key TEXT NOT NULL,
    created_by      TEXT NOT NULL REFERENCES staff(id),
    created_at      TEXT NOT NULL,
    decided_by      TEXT REFERENCES staff(id),
    decided_at      TEXT,
    decision_reason TEXT,
    UNIQUE (created_by, idempotency_key),
    FOREIGN KEY (participant_id, nonprofit_id) REFERENCES participants(id, nonprofit_id),
    FOREIGN KEY (fund_id, nonprofit_id) REFERENCES funds(id, nonprofit_id)
);

CREATE TABLE payments (
    id           TEXT PRIMARY KEY,
    request_id   TEXT NOT NULL UNIQUE REFERENCES requests(id),
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    fund_id      TEXT NOT NULL REFERENCES funds(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    recorded_by  TEXT NOT NULL REFERENCES staff(id),
    recorded_at  TEXT NOT NULL
);

CREATE INDEX requests_by_nonprofit ON requests (nonprofit_id, created_at);
"""


def db_path() -> Path:
    return Path(os.environ.get("ASSISTANCE_DB_PATH", DEFAULT_DB_PATH))


def connect(path: Path | str) -> sqlite3.Connection:
    # isolation_level=None: we open and close transactions ourselves.
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def write_transaction(conn: sqlite3.Connection):
    """Take SQLite's write lock before any read, so check-then-update cannot interleave."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
