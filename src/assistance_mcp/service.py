"""Business operations. Every query is scoped to the caller's nonprofit."""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from . import schemas as s
from .db import write_transaction
from .errors import (
    IdempotencyConflict,
    InsufficientFunds,
    InvalidTransition,
    NotFound,
    Unauthenticated,
)
from .money import format_usd, parse_usd


@dataclass(frozen=True)
class Caller:
    staff_id: str
    name: str
    role: str
    nonprofit_id: str


def authenticate(conn: sqlite3.Connection, staff_id: str | None) -> Caller:
    if not staff_id:
        raise Unauthenticated("No staff identity is configured for this server.")
    row = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
    if row is None:
        raise Unauthenticated("The configured staff identity is not recognised.")
    return Caller(row["id"], row["name"], row["role"], row["nonprofit_id"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _money(prefix: str, cents: int) -> dict:
    return {f"{prefix}_cents": cents, prefix: format_usd(cents)}


def _fund_dict(row: sqlite3.Row) -> dict:
    available = row["allocation_cents"] - row["committed_cents"] - row["paid_cents"]
    return {
        "id": row["id"],
        "name": row["name"],
        **_money("allocation", row["allocation_cents"]),
        **_money("committed", row["committed_cents"]),
        **_money("paid", row["paid_cents"]),
        **_money("available", available),
    }


_REQUEST_SELECT = """
    SELECT r.*, p.full_name AS participant_name, f.name AS fund_name,
           pay.recorded_at AS paid_at
    FROM requests r
    JOIN participants p ON p.id = r.participant_id
    JOIN funds f ON f.id = r.fund_id
    LEFT JOIN payments pay ON pay.request_id = r.id
    WHERE r.nonprofit_id = ?
"""


def _request_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "participant_id": row["participant_id"],
        "participant_name": row["participant_name"],
        "fund_id": row["fund_id"],
        "fund_name": row["fund_name"],
        "purpose": row["purpose"],
        "amount_cents": row["amount_cents"],
        "amount": format_usd(row["amount_cents"]),
        "status": row["status"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "decided_by": row["decided_by"],
        "decided_at": row["decided_at"],
        "decision_reason": row["decision_reason"],
        "paid_at": row["paid_at"],
    }


def _load_request(conn: sqlite3.Connection, caller: Caller, request_id: str) -> dict:
    row = conn.execute(
        _REQUEST_SELECT + " AND r.id = ?", (caller.nonprofit_id, request_id)
    ).fetchone()
    if row is None:
        raise NotFound("Request not found.", request_id=request_id)
    return _request_dict(row)


def _load_fund(conn: sqlite3.Connection, caller: Caller, fund_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM funds WHERE id = ? AND nonprofit_id = ?", (fund_id, caller.nonprofit_id)
    ).fetchone()
    if row is None:
        raise NotFound("Fund not found.", fund_id=fund_id)
    return _fund_dict(row)


def _require_participant(conn: sqlite3.Connection, caller: Caller, participant_id: str) -> None:
    row = conn.execute(
        "SELECT 1 FROM participants WHERE id = ? AND nonprofit_id = ?",
        (participant_id, caller.nonprofit_id),
    ).fetchone()
    if row is None:
        raise NotFound("Participant not found.", participant_id=participant_id)


def list_participants(conn, caller: Caller, params: s.ListParticipantsInput) -> dict:
    sql = "SELECT id, full_name FROM participants WHERE nonprofit_id = ?"
    args: list = [caller.nonprofit_id]
    if params.query:
        sql += " AND instr(lower(full_name), lower(?)) > 0"
        args.append(params.query)
    rows = conn.execute(sql + " ORDER BY full_name", args).fetchall()
    return {"participants": [dict(row) for row in rows]}


def list_funds(conn, caller: Caller, params: s.NoInput) -> dict:
    rows = conn.execute(
        "SELECT * FROM funds WHERE nonprofit_id = ? ORDER BY name", (caller.nonprofit_id,)
    ).fetchall()
    return {"funds": [_fund_dict(row) for row in rows]}


def create_request(conn, caller: Caller, params: s.CreateRequestInput) -> dict:
    amount_cents = parse_usd(params.amount)
    with write_transaction(conn):
        existing = conn.execute(
            "SELECT * FROM requests WHERE created_by = ? AND idempotency_key = ?",
            (caller.staff_id, params.idempotency_key),
        ).fetchone()
        if existing is not None:
            same = (
                existing["participant_id"] == params.participant_id
                and existing["fund_id"] == params.fund_id
                and existing["purpose"] == params.purpose
                and existing["amount_cents"] == amount_cents
            )
            if not same:
                raise IdempotencyConflict(
                    "This idempotency key was already used with different arguments.",
                    request_id=existing["id"],
                )
            return {"request": _load_request(conn, caller, existing["id"]), "replayed": True}

        _require_participant(conn, caller, params.participant_id)
        _load_fund(conn, caller, params.fund_id)
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        conn.execute(
            """INSERT INTO requests (id, nonprofit_id, participant_id, fund_id, purpose,
                                     amount_cents, idempotency_key, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (request_id, caller.nonprofit_id, params.participant_id, params.fund_id,
             params.purpose, amount_cents, params.idempotency_key, caller.staff_id, _now()),
        )
        return {"request": _load_request(conn, caller, request_id), "replayed": False}


def approve_request(conn, caller: Caller, params: s.RequestIdInput) -> dict:
    with write_transaction(conn):
        request = _load_request(conn, caller, params.request_id)
        if request["status"] == "approved":
            return {"request": request, "fund": _load_fund(conn, caller, request["fund_id"]),
                    "changed": False}
        if request["status"] != "pending":
            raise InvalidTransition(
                f"A {request['status']} request cannot be approved.", status=request["status"]
            )
        amount = request["amount_cents"]
        reserved = conn.execute(
            """UPDATE funds SET committed_cents = committed_cents + ?
               WHERE id = ? AND nonprofit_id = ?
                 AND allocation_cents - committed_cents - paid_cents >= ?""",
            (amount, request["fund_id"], caller.nonprofit_id, amount),
        )
        if reserved.rowcount != 1:
            fund = _load_fund(conn, caller, request["fund_id"])
            raise InsufficientFunds(
                "The fund does not have enough available funding for this request.",
                requested=format_usd(amount),
                available=fund["available"],
            )
        conn.execute(
            """UPDATE requests SET status = 'approved', decided_by = ?, decided_at = ?
               WHERE id = ? AND status = 'pending'""",
            (caller.staff_id, _now(), request["id"]),
        )
        return {"request": _load_request(conn, caller, request["id"]),
                "fund": _load_fund(conn, caller, request["fund_id"]), "changed": True}


def reject_request(conn, caller: Caller, params: s.RejectRequestInput) -> dict:
    with write_transaction(conn):
        request = _load_request(conn, caller, params.request_id)
        if request["status"] == "rejected":
            return {"request": request, "changed": False}
        if request["status"] != "pending":
            raise InvalidTransition(
                f"A {request['status']} request cannot be rejected.", status=request["status"]
            )
        conn.execute(
            """UPDATE requests SET status = 'rejected', decided_by = ?, decided_at = ?,
                                   decision_reason = ?
               WHERE id = ? AND status = 'pending'""",
            (caller.staff_id, _now(), params.reason, request["id"]),
        )
        return {"request": _load_request(conn, caller, request["id"]), "changed": True}


def _load_payment(conn, request_id: str) -> dict:
    row = conn.execute("SELECT * FROM payments WHERE request_id = ?", (request_id,)).fetchone()
    return {
        "id": row["id"],
        "request_id": row["request_id"],
        "amount_cents": row["amount_cents"],
        "amount": format_usd(row["amount_cents"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["recorded_at"],
    }


def record_payment(conn, caller: Caller, params: s.RequestIdInput) -> dict:
    with write_transaction(conn):
        request = _load_request(conn, caller, params.request_id)
        changed = request["status"] != "paid"
        if changed:
            if request["status"] != "approved":
                raise InvalidTransition(
                    f"A {request['status']} request cannot be paid.", status=request["status"]
                )
            amount = request["amount_cents"]
            conn.execute(
                """UPDATE funds SET committed_cents = committed_cents - ?,
                                    paid_cents = paid_cents + ?
                   WHERE id = ? AND nonprofit_id = ?""",
                (amount, amount, request["fund_id"], caller.nonprofit_id),
            )
            conn.execute(
                """INSERT INTO payments (id, request_id, nonprofit_id, fund_id, amount_cents,
                                         recorded_by, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (f"pay_{uuid.uuid4().hex[:12]}", request["id"], caller.nonprofit_id,
                 request["fund_id"], amount, caller.staff_id, _now()),
            )
            conn.execute(
                "UPDATE requests SET status = 'paid' WHERE id = ? AND status = 'approved'",
                (request["id"],),
            )
        return {
            "request": _load_request(conn, caller, request["id"]),
            "payment": _load_payment(conn, request["id"]),
            "fund": _load_fund(conn, caller, request["fund_id"]),
            "changed": changed,
        }


def get_request(conn, caller: Caller, params: s.RequestIdInput) -> dict:
    return {"request": _load_request(conn, caller, params.request_id)}


def list_requests(conn, caller: Caller, params: s.ListRequestsInput) -> dict:
    sql = _REQUEST_SELECT
    args: list = [caller.nonprofit_id]
    for column, value in (
        ("r.status", params.status),
        ("r.fund_id", params.fund_id),
        ("r.participant_id", params.participant_id),
    ):
        if value is not None:
            sql += f" AND {column} = ?"
            args.append(value)
    sql += " ORDER BY r.created_at DESC, r.rowid DESC LIMIT ?"
    rows = conn.execute(sql, [*args, params.limit]).fetchall()
    return {"requests": [_request_dict(row) for row in rows]}


def get_funding_summary(conn, caller: Caller, params: s.FundingSummaryInput) -> dict:
    if params.fund_id is not None:
        funds = [_load_fund(conn, caller, params.fund_id)]
    else:
        funds = list_funds(conn, caller, s.NoInput())["funds"]

    stats: dict[str, dict] = {}
    for row in conn.execute(
        """SELECT fund_id, status, COUNT(*) AS n, SUM(amount_cents) AS total
           FROM requests WHERE nonprofit_id = ? GROUP BY fund_id, status""",
        (caller.nonprofit_id,),
    ):
        stats.setdefault(row["fund_id"], {})[row["status"]] = (row["n"], row["total"])

    summaries = []
    for fund in funds:
        by_status = stats.get(fund["id"], {})
        summaries.append({
            **fund,
            **_money("pending", by_status.get("pending", (0, 0))[1]),
            "request_counts": {
                status: by_status.get(status, (0, 0))[0]
                for status in ("pending", "approved", "rejected", "paid")
            },
        })
    totals: dict = {}
    for key in ("allocation", "committed", "paid", "available"):
        totals.update(_money(key, sum(fund[f"{key}_cents"] for fund in funds)))
    return {"funds": summaries, "totals": totals}
