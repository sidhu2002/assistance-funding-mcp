"""Shared helpers for tests that talk to the server through a real MCP stdio connection."""

import json
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def session_as(db, staff_id):
    """Start one server process acting as the given fixture identity (None: no identity)."""
    env = {"ASSISTANCE_DB_PATH": str(db)}
    if staff_id is not None:
        env["ASSISTANCE_STAFF_ID"] = staff_id
    params = StdioServerParameters(command=sys.executable, args=["-m", "assistance_mcp.server"], env=env)
    with open(db.parent / "server.log", "a") as server_log:
        async with stdio_client(params, errlog=server_log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def error_code(result) -> str:
    assert result.is_error is True
    return json.loads(result.content[0].text)["error"]["code"]


def outcome(result) -> str:
    return error_code(result) if result.is_error else "ok"
