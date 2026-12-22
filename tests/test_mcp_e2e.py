"""R10, R16, R18 and the main workflow, through a real MCP stdio connection.

Each session starts its own server process as one fixture identity.
"""

import asyncio
import json

import jsonschema
import mcp.types as types
import pytest
from helpers import error_code, session_as
from mcp import MCPError

from assistance_mcp.reset import reset


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "e2e.db"
    reset(path)
    return path


def test_tools_are_discoverable_with_schemas(db):
    async def scenario():
        async with session_as(db, "cb-caseworker") as session:
            return (await session.list_tools()).tools

    tools = asyncio.run(scenario())
    assert {tool.name for tool in tools} == {
        "list_participants", "list_funds", "create_request", "approve_request", "reject_request",
        "record_payment", "get_request", "list_requests", "get_funding_summary",
    }
    for tool in tools:
        assert tool.description
        assert tool.input_schema["type"] == "object"
        assert tool.input_schema["additionalProperties"] is False
        assert tool.output_schema and tool.output_schema["type"] == "object"
    create = next(tool for tool in tools if tool.name == "create_request")
    assert set(create.input_schema["required"]) == {
        "participant_id", "fund_id", "purpose", "amount", "idempotency_key"}


def test_full_lifecycle_with_three_identities(db):
    async def scenario():
        async with session_as(db, "cb-caseworker") as case_worker:
            participants = await case_worker.call_tool("list_participants", {"query": "Alex"})
            created = await case_worker.call_tool("create_request", {
                "participant_id": participants.structured_content["participants"][0]["id"],
                "fund_id": "cb-rent", "purpose": "Rent arrears", "amount": "300.00",
                "idempotency_key": "e2e-1",
            })
            request_id = created.structured_content["request"]["id"]
            denied = await case_worker.call_tool("approve_request", {"request_id": request_id})
        async with session_as(db, "cb-manager") as manager:
            approved = await manager.call_tool("approve_request", {"request_id": request_id})
            approved_again = await manager.call_tool("approve_request", {"request_id": request_id})
        async with session_as(db, "cb-finance") as finance:
            paid = await finance.call_tool("record_payment", {"request_id": request_id})
            paid_again = await finance.call_tool("record_payment", {"request_id": request_id})
            summary = await finance.call_tool("get_funding_summary", {"fund_id": "cb-rent"})
        async with session_as(db, "hh-manager") as outsider:
            foreign = await outsider.call_tool("get_request", {"request_id": request_id})
            foreign_list = await outsider.call_tool("list_requests", {})
        return (created, denied, approved, approved_again, paid, paid_again, summary, foreign,
                foreign_list)

    (created, denied, approved, approved_again, paid, paid_again, summary, foreign,
     foreign_list) = asyncio.run(scenario())

    assert created.is_error is False
    assert created.structured_content["request"]["status"] == "pending"
    assert json.loads(created.content[0].text) == created.structured_content
    assert error_code(denied) == "FORBIDDEN"
    assert approved.structured_content["fund"]["available"] == "9700.00"
    assert approved_again.structured_content["changed"] is False
    assert paid.structured_content["request"]["status"] == "paid"
    assert paid_again.structured_content["changed"] is False
    fund = summary.structured_content["funds"][0]
    assert (fund["committed"], fund["paid"], fund["available"]) == ("0.00", "300.00", "9700.00")
    assert error_code(foreign) == "NOT_FOUND"
    assert foreign_list.structured_content["requests"] == []


@pytest.mark.parametrize("staff_id", [None, "not-a-real-person"])
def test_missing_or_unknown_identity_over_mcp(db, staff_id):
    async def scenario():
        async with session_as(db, staff_id) as session:
            tools = (await session.list_tools()).tools
            read = await session.call_tool("list_funds", {})
            write = await session.call_tool("approve_request", {"request_id": "anything"})
            return tools, read, write

    tools, read, write = asyncio.run(scenario())
    assert len(tools) == 9
    assert error_code(read) == "UNAUTHENTICATED"
    assert error_code(write) == "UNAUTHENTICATED"


def test_error_shapes_and_logs_stay_off_stdout(db):
    async def scenario():
        async with session_as(db, "cb-caseworker") as session:
            invalid = await session.call_tool("create_request", {
                "participant_id": "cb-p-001", "fund_id": "cb-rent", "purpose": "Rent",
                "amount": 300, "idempotency_key": "k", "role": "program_manager",
            })
            with pytest.raises(MCPError) as unknown:
                await session.call_tool("delete_everything", {})
            still_working = await session.call_tool("list_requests", {})
            return invalid, unknown, still_working

    invalid, unknown, still_working = asyncio.run(scenario())
    body = json.loads(invalid.content[0].text)["error"]
    assert body["code"] == "VALIDATION_ERROR"
    assert {entry["field"] for entry in body["details"]["errors"]} == {"amount", "role"}
    # An unknown tool is a JSON-RPC protocol error, not a tool result (MCP spec, tools: error handling).
    assert unknown.value.code == types.INVALID_PARAMS
    assert "delete_everything" in unknown.value.message
    assert still_working.structured_content["requests"] == []
    # The server logged each call, and none of it reached the protocol stream (the session
    # above would have failed to parse it). The log went to stderr, captured here.
    log_text = (db.parent / "server.log").read_text()
    assert "tool=create_request staff=cb-caseworker outcome=VALIDATION_ERROR" in log_text


def test_every_result_conforms_to_its_published_output_schema(db):
    """R16: what each tool returns over MCP is valid against the outputSchema it advertises."""
    async def scenario():
        results = {}
        async with session_as(db, "cb-caseworker") as case_worker:
            schemas = {tool.name: tool.output_schema for tool in (await case_worker.list_tools()).tools}
            results["list_participants"] = await case_worker.call_tool("list_participants", {})
            results["list_funds"] = await case_worker.call_tool("list_funds", {})
            ids = []
            for key in ("a", "b"):
                created = await case_worker.call_tool("create_request", {
                    "participant_id": "cb-p-001", "fund_id": "cb-rent", "purpose": "Rent",
                    "amount": "120.50", "idempotency_key": key,
                })
                ids.append(created.structured_content["request"]["id"])
            results["create_request"] = created
        async with session_as(db, "cb-manager") as manager:
            results["approve_request"] = await manager.call_tool("approve_request", {"request_id": ids[0]})
            results["reject_request"] = await manager.call_tool(
                "reject_request", {"request_id": ids[1], "reason": "Duplicate"})
        async with session_as(db, "cb-finance") as finance:
            results["record_payment"] = await finance.call_tool("record_payment", {"request_id": ids[0]})
            results["get_request"] = await finance.call_tool("get_request", {"request_id": ids[0]})
            results["list_requests"] = await finance.call_tool("list_requests", {})
            results["get_funding_summary"] = await finance.call_tool("get_funding_summary", {})
        return schemas, results

    schemas, results = asyncio.run(scenario())
    assert set(results) == set(schemas), "every tool must be exercised here"
    for name, result in results.items():
        assert result.is_error is False, name
        jsonschema.Draft202012Validator.check_schema(schemas[name])
        jsonschema.validate(result.structured_content, schemas[name])
        assert json.loads(result.content[0].text) == result.structured_content, name
