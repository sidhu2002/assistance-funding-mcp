"""MCP server over stdio: python -m assistance_mcp.server

The caller is the fixture identity in ASSISTANCE_STAFF_ID. stdout carries only the
MCP protocol; all logging goes to stderr. Business failures are returned as tool
results with is_error set; only an unknown tool name is a protocol error.
"""

import json
import logging
import os
import sys
from pathlib import Path

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError

from .db import db_path
from .errors import AppError
from .tools import TOOLS, execute

log = logging.getLogger("assistance_mcp")


def _text(payload: str) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=payload)]


def build_server(path: Path, staff_id: str | None) -> Server:
    async def on_list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[
            types.Tool(
                name=spec.name,
                description=spec.description,
                input_schema=spec.input_model.model_json_schema(),
                output_schema=spec.output_model.model_json_schema(),
                annotations=types.ToolAnnotations(
                    read_only_hint=spec.read_only,
                    destructive_hint=False,
                    idempotent_hint=True,
                    open_world_hint=False,
                ),
            )
            for spec in TOOLS.values()
        ])

    # No get_tool_input_schema is given to Server, so the SDK does not validate input itself:
    # execute() validates after the identity and role checks, and every failure has one shape.
    async def on_call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in TOOLS:
            # The MCP spec treats an unknown tool as a protocol error, not a tool result.
            raise MCPError(types.INVALID_PARAMS, f"Unknown tool: {params.name}")
        try:
            output = await anyio.to_thread.run_sync(
                execute, path, staff_id, params.name, params.arguments
            )
        except AppError as exc:
            return types.CallToolResult(content=_text(exc.to_json()), is_error=True)
        except Exception:
            log.exception("tool=%s failed unexpectedly", params.name)
            failure = AppError("Internal error. See the server log.")
            return types.CallToolResult(content=_text(failure.to_json()), is_error=True)
        return types.CallToolResult(
            content=_text(json.dumps(output, indent=2)), structured_content=output
        )

    return Server(
        "assistance-funding",
        version="1.0.0",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def _serve(server: Server) -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    path = db_path()
    if not path.exists():
        log.error("Database %s not found. Run: python -m assistance_mcp.reset", path)
        sys.exit(2)
    staff_id = os.environ.get("ASSISTANCE_STAFF_ID", "").strip() or None
    if staff_id is None:
        log.warning("ASSISTANCE_STAFF_ID is not set: every tool call will be rejected.")
    log.info("starting db=%s staff=%s", path, staff_id or "-")
    anyio.run(_serve, build_server(path, staff_id))


if __name__ == "__main__":
    main()
