"""Setup/reset command: python -m assistance_mcp.reset

Deletes the database file and recreates it with the synthetic seed data.
"""

import sys
from pathlib import Path

from .db import SCHEMA, connect, db_path

NONPROFITS = [("cb", "Community Bridge"), ("hh", "Harbor Hope")]

STAFF = [
    ("cb-caseworker", "cb", "Carla Case", "case_worker"),
    ("cb-manager", "cb", "Marcus Manager", "program_manager"),
    ("cb-finance", "cb", "Fiona Finance", "finance"),
    ("hh-caseworker", "hh", "Hana Case", "case_worker"),
    ("hh-manager", "hh", "Hugo Manager", "program_manager"),
    ("hh-finance", "hh", "Helen Finance", "finance"),
]

PARTICIPANTS = [
    ("cb-p-001", "cb", "Alex Rivera"),
    ("cb-p-002", "cb", "Jordan Lee"),
    ("cb-p-003", "cb", "Sam Patel"),
    ("hh-p-001", "hh", "Taylor Brooks"),
    ("hh-p-002", "hh", "Morgan Diaz"),
]

FUNDS = [
    ("cb-rent", "cb", "Rent Relief", 1_000_000),
    ("cb-utilities", "cb", "Utilities Assistance", 250_000),
    ("cb-transport", "cb", "Transportation Assistance", 300_000),
    ("hh-transport", "hh", "Transportation Fund", 500_000),
    ("hh-rent", "hh", "Housing Stability", 750_000),
]


def reset(path: Path | str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for leftover in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        leftover.unlink(missing_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.execute("BEGIN")
        conn.executemany("INSERT INTO nonprofits VALUES (?, ?)", NONPROFITS)
        conn.executemany("INSERT INTO staff VALUES (?, ?, ?, ?)", STAFF)
        conn.executemany("INSERT INTO participants VALUES (?, ?, ?)", PARTICIPANTS)
        conn.executemany(
            "INSERT INTO funds (id, nonprofit_id, name, allocation_cents) VALUES (?, ?, ?, ?)",
            FUNDS,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def main() -> None:
    path = db_path()
    reset(path)
    print(f"Reset {path}: {len(NONPROFITS)} nonprofits, {len(STAFF)} staff, "
          f"{len(PARTICIPANTS)} participants, {len(FUNDS)} funds.", file=sys.stderr)


if __name__ == "__main__":
    main()
