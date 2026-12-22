"""Failure cases, the role matrix, competing servers and persistence, through real MCP
stdio connections. Each session is its own server process."""

import asyncio
import sqlite3

import pytest
from helpers import error_code, outcome, session_as

from assistance_mcp.reset import reset
from assistance_mcp.tools import TOOLS

STAFF_ROLE = {
    "cb-caseworker": "case_worker", "cb-manager": "program_manager", "cb-finance": "finance",
    "hh-caseworker": "case_worker", "hh-manager": "program_manager", "hh-finance": "finance",
}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "e2e.db"
    reset(path)
    return path


def rows(db, statement):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(statement).fetchall()
    finally:
        conn.close()


def create_args(key, amount="300.00", fund_id="cb-rent"):
    return {"participant_id": "cb-p-001", "fund_id": fund_id, "purpose": "Rent", "amount": amount,
            "idempotency_key": key}


def test_every_error_code_over_mcp(db):
    """R16: each business failure reaches the client as an isError result with its code."""
    async def scenario():
        seen = {}
        async with session_as(db, "cb-caseworker") as cw:
            first = await cw.call_tool("create_request", create_args("a"))
            replay = await cw.call_tool("create_request", create_args("a"))
            seen["IDEMPOTENCY_CONFLICT"] = await cw.call_tool("create_request", create_args("a", "301.00"))
            seen["VALIDATION_ERROR"] = await cw.call_tool("create_request", create_args("b", "-1"))
            seen["NOT_FOUND"] = await cw.call_tool("create_request", {**create_args("c"), "fund_id": "hh-rent"})
            seen["FORBIDDEN"] = await cw.call_tool("record_payment", {"request_id": "anything"})
            too_big = await cw.call_tool("create_request", create_args("d", "2500.01", "cb-utilities"))
            rejected = await cw.call_tool("create_request", create_args("e"))
        request_id = first.structured_content["request"]["id"]
        async with session_as(db, "cb-manager") as pm:
            seen["INSUFFICIENT_FUNDS"] = await pm.call_tool(
                "approve_request", {"request_id": too_big.structured_content["request"]["id"]})
            reject = await pm.call_tool("reject_request", {
                "request_id": rejected.structured_content["request"]["id"], "reason": "Duplicate"})
            seen["INVALID_TRANSITION"] = await pm.call_tool(
                "approve_request", {"request_id": rejected.structured_content["request"]["id"]})
        async with session_as(db, "cb-finance") as fin:
            pay_pending = await fin.call_tool("record_payment", {"request_id": request_id})
            summary = await fin.call_tool("get_funding_summary", {})
        async with session_as(db, None) as nobody:
            seen["UNAUTHENTICATED"] = await nobody.call_tool("list_funds", {})
        return first, replay, reject, pay_pending, summary, seen

    first, replay, reject, pay_pending, summary, seen = asyncio.run(scenario())
    for code, result in seen.items():
        assert error_code(result) == code
    assert replay.structured_content["replayed"] is True
    assert replay.structured_content["request"]["id"] == first.structured_content["request"]["id"]
    assert reject.structured_content["request"]["status"] == "rejected"
    assert error_code(pay_pending) == "INVALID_TRANSITION"
    # After all of those failures no money has moved and only the valid requests exist.
    totals = summary.structured_content["totals"]
    assert (totals["committed_cents"], totals["paid_cents"]) == (0, 0)
    assert rows(db, "SELECT status, COUNT(*) FROM requests GROUP BY status ORDER BY status") == [
        ("pending", 2), ("rejected", 1)]
    assert rows(db, "SELECT COUNT(*) FROM payments") == [(0,)]


def test_role_matrix_over_mcp(db):
    """R10, R11: all six identities against all nine tools, each identity in its own server."""
    async def scenario():
        results = {}
        for staff_id in STAFF_ROLE:
            async with session_as(db, staff_id) as session:
                for tool in TOOLS:
                    results[staff_id, tool] = outcome(await session.call_tool(tool, {}))
        return results

    results = asyncio.run(scenario())
    assert len(results) == 54
    for (staff_id, tool), result in results.items():
        required = TOOLS[tool].role
        if required is None or required == STAFF_ROLE[staff_id]:
            # Allowed. Tools with required arguments answer VALIDATION_ERROR, as none were sent.
            needs_arguments = bool(TOOLS[tool].input_model.model_json_schema().get("required"))
            assert result == ("VALIDATION_ERROR" if needs_arguments else "ok"), (staff_id, tool)
        else:
            assert result == "FORBIDDEN", (staff_id, tool)
    assert rows(db, "SELECT COUNT(*) FROM requests") == [(0,)]


def test_competing_approvals_from_separate_mcp_servers(db):
    """R8 end to end: four managers' servers approve at once. cb-utilities holds 2,500, so
    exactly two of the four $1,000 requests fit."""
    async def approve(request_id, barrier):
        async with session_as(db, "cb-manager") as manager:
            await barrier.wait()
            return await manager.call_tool("approve_request", {"request_id": request_id})

    async def scenario():
        async with session_as(db, "cb-caseworker") as cw:
            ids = []
            for key in "abcd":
                created = await cw.call_tool("create_request", create_args(key, "1000.00", "cb-utilities"))
                ids.append(created.structured_content["request"]["id"])
        barrier = asyncio.Barrier(len(ids))
        return await asyncio.gather(*(approve(request_id, barrier) for request_id in ids))

    results = [outcome(result) for result in asyncio.run(scenario())]
    assert sorted(results) == ["INSUFFICIENT_FUNDS", "INSUFFICIENT_FUNDS", "ok", "ok"]
    assert rows(db, "SELECT committed_cents, paid_cents FROM funds WHERE id = 'cb-utilities'") == [
        (200_000, 0)]
    assert rows(db, "SELECT status, COUNT(*) FROM requests GROUP BY status ORDER BY status") == [
        ("approved", 2), ("pending", 2)]


def test_competing_payments_from_separate_mcp_servers(db):
    """R9 end to end: three finance servers pay the same request at once. One payment exists."""
    async def pay(request_id, barrier):
        async with session_as(db, "cb-finance") as finance:
            await barrier.wait()
            return await finance.call_tool("record_payment", {"request_id": request_id})

    async def scenario():
        async with session_as(db, "cb-caseworker") as cw:
            created = await cw.call_tool("create_request", create_args("a"))
        request_id = created.structured_content["request"]["id"]
        async with session_as(db, "cb-manager") as pm:
            await pm.call_tool("approve_request", {"request_id": request_id})
        barrier = asyncio.Barrier(3)
        return await asyncio.gather(*(pay(request_id, barrier) for _ in range(3)))

    results = asyncio.run(scenario())
    assert [outcome(result) for result in results] == ["ok"] * 3
    assert sum(result.structured_content["changed"] for result in results) == 1
    assert rows(db, "SELECT COUNT(*), SUM(amount_cents) FROM payments") == [(1, 30_000)]
    assert rows(db, "SELECT committed_cents, paid_cents FROM funds WHERE id = 'cb-rent'") == [(0, 30_000)]


def test_data_survives_server_restarts(db):
    """R17: nothing is held in the server process."""
    async def scenario():
        async with session_as(db, "cb-caseworker") as cw:
            created = await cw.call_tool("create_request", create_args("a"))
        request_id = created.structured_content["request"]["id"]
        async with session_as(db, "cb-caseworker") as cw_again:
            listed = await cw_again.call_tool("list_requests", {"status": "pending"})
            replay = await cw_again.call_tool("create_request", create_args("a"))
        return request_id, listed, replay

    request_id, listed, replay = asyncio.run(scenario())
    assert [r["id"] for r in listed.structured_content["requests"]] == [request_id]
    assert replay.structured_content["replayed"] is True


def test_identity_with_surrounding_spaces_and_wrong_case(db):
    """R10: the id is trimmed, then matched exactly."""
    async def scenario():
        async with session_as(db, "  cb-manager  ") as padded:
            trimmed = await padded.call_tool("list_funds", {})
        async with session_as(db, "CB-MANAGER") as upper:
            wrong_case = await upper.call_tool("list_funds", {})
        async with session_as(db, "   ") as blank:
            empty = await blank.call_tool("list_funds", {})
        return trimmed, wrong_case, empty

    trimmed, wrong_case, empty = asyncio.run(scenario())
    assert outcome(trimmed) == "ok"
    assert error_code(wrong_case) == "UNAUTHENTICATED"
    assert error_code(empty) == "UNAUTHENTICATED"


def test_rejection_and_reads_over_mcp(db):
    """R4, R15 end to end: reject, then read back through every read tool as another role."""
    async def scenario():
        async with session_as(db, "cb-caseworker") as cw:
            created = await cw.call_tool("create_request", create_args("a", "75.25", "cb-transport"))
        request_id = created.structured_content["request"]["id"]
        async with session_as(db, "cb-manager") as pm:
            await pm.call_tool("reject_request", {"request_id": request_id, "reason": "Not eligible"})
        async with session_as(db, "cb-finance") as fin:
            return (
                await fin.call_tool("get_request", {"request_id": request_id}),
                await fin.call_tool("list_requests", {"status": "rejected", "fund_id": "cb-transport"}),
                await fin.call_tool("get_funding_summary", {"fund_id": "cb-transport"}),
                await fin.call_tool("list_participants", {"query": "alex"}),
                await fin.call_tool("list_funds", {}),
            )

    one, listed, summary, participants, funds = asyncio.run(scenario())
    request = one.structured_content["request"]
    assert (request["status"], request["decision_reason"], request["amount"]) == (
        "rejected", "Not eligible", "75.25")
    assert [r["id"] for r in listed.structured_content["requests"]] == [request["id"]]
    fund = summary.structured_content["funds"][0]
    assert (fund["available"], fund["request_counts"]["rejected"]) == ("3000.00", 1)
    assert [p["full_name"] for p in participants.structured_content["participants"]] == ["Alex Rivera"]
    assert [f["id"] for f in funds.structured_content["funds"]] == ["cb-rent", "cb-transport", "cb-utilities"]
