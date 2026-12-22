"""Server-layer behaviour checked through the SDK's in-memory client (no subprocess)."""

import asyncio
import json

import mcp.types as types
import pytest
from mcp import Client, MCPError

from assistance_mcp import server as server_module
from assistance_mcp.server import build_server
from assistance_mcp.tools import TOOLS


def call(app, staff_id, tool, arguments=None):
    async def scenario():
        async with Client(build_server(app.path, staff_id)) as client:
            return await client.call_tool(tool, arguments)
    return asyncio.run(scenario())


def test_unexpected_failure_becomes_internal_without_leaking_details(app, monkeypatch):
    def explode(*args):
        raise RuntimeError("secret database path /srv/private")

    monkeypatch.setattr(server_module, "execute", explode)
    result = call(app, "cb-manager", "list_funds", {})
    assert result.is_error is True
    body = json.loads(result.content[0].text)["error"]
    assert body["code"] == "INTERNAL"
    assert "secret" not in result.content[0].text


def test_unknown_tool_is_a_protocol_error(app):
    """A17."""
    async def scenario():
        async with Client(build_server(app.path, "cb-manager")) as client:
            with pytest.raises(MCPError) as caught:
                await client.call_tool("delete_everything", {})
            still_usable = await client.call_tool("list_funds", {})
            return caught.value, still_usable

    error, still_usable = asyncio.run(scenario())
    assert error.code == types.INVALID_PARAMS
    assert "delete_everything" in error.message
    assert still_usable.is_error is False


def test_call_without_arguments(app):
    assert call(app, "cb-manager", "list_funds").is_error is False
    result = call(app, "cb-manager", "approve_request")
    assert json.loads(result.content[0].text)["error"]["code"] == "VALIDATION_ERROR"


def test_no_identity_in_memory(app):
    result = call(app, None, "list_funds", {})
    assert json.loads(result.content[0].text)["error"]["code"] == "UNAUTHENTICATED"


def test_annotations_match_what_tools_do(app):
    async def scenario():
        async with Client(build_server(app.path, "cb-manager")) as client:
            return (await client.list_tools()).tools

    for tool in asyncio.run(scenario()):
        writes = TOOLS[tool.name].role is not None
        assert tool.annotations.read_only_hint is (not writes), tool.name
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.input_schema["additionalProperties"] is False
