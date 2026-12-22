"""Reproducible MCP client demonstration (no language model involved).

Resets a demo database, then connects to the server over stdio as three fixture
identities: discovers tools, creates a request, approves it, records payment and
reads the final funding summary.

Run: python scripts/demo_client.py
"""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from assistance_mcp.reset import reset

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "demo.db"
LOG = ROOT / "data" / "demo-server.log"


@asynccontextmanager
async def session_as(staff_id: str, server_log):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "assistance_mcp.server"],
        env={"ASSISTANCE_DB_PATH": str(DB), "ASSISTANCE_STAFF_ID": staff_id},
    )
    async with stdio_client(params, errlog=server_log) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"\n=== connected as {staff_id} ===")
            yield session


async def call(session: ClientSession, tool: str, arguments: dict) -> dict:
    result = await session.call_tool(tool, arguments)
    if result.is_error:
        body = json.loads(result.content[0].text)
        print(f"{tool}({json.dumps(arguments)}) -> ERROR {body['error']['code']}: {body['error']['message']}")
        return body
    print(f"{tool}({json.dumps(arguments)}) ->")
    print(json.dumps(result.structured_content, indent=2))
    return result.structured_content


def show_fund(label: str, fund: dict) -> None:
    print(f"  [{label}] {fund['name']}: allocation {fund['allocation']}, committed "
          f"{fund['committed']}, paid {fund['paid']}, available {fund['available']}")


async def main() -> None:
    reset(DB)
    print(f"Demo database reset: {DB}")
    with open(LOG, "w") as server_log:
        async with session_as("cb-caseworker", server_log) as case_worker:
            tools = (await case_worker.list_tools()).tools
            print(f"Discovered {len(tools)} tools:")
            for tool in tools:
                print(f"  - {tool.name}: {tool.description.split('.')[0]}.")
            participants = await call(case_worker, "list_participants", {"query": "Alex"})
            await call(case_worker, "list_funds", {})
            created = await call(case_worker, "create_request", {
                "participant_id": participants["participants"][0]["id"],
                "fund_id": "cb-rent",
                "purpose": "One month of rent arrears",
                "amount": "300.00",
                "idempotency_key": "demo-request-1",
            })
            request_id = created["request"]["id"]
            print("A case worker may not approve:")
            await call(case_worker, "approve_request", {"request_id": request_id})

        async with session_as("cb-manager", server_log) as manager:
            approved = await call(manager, "approve_request", {"request_id": request_id})
            show_fund("after approval", approved["fund"])

        async with session_as("cb-finance", server_log) as finance:
            paid = await call(finance, "record_payment", {"request_id": request_id})
            show_fund("after payment", paid["fund"])
            print("Retrying the payment has no second effect:")
            retry = await call(finance, "record_payment", {"request_id": request_id})
            summary = await call(finance, "get_funding_summary", {"fund_id": "cb-rent"})

        async with session_as("hh-manager", server_log) as other_nonprofit:
            print("Another nonprofit cannot see the request:")
            await call(other_nonprofit, "get_request", {"request_id": request_id})

    fund = summary["funds"][0]
    assert retry["changed"] is False
    assert (fund["committed"], fund["paid"], fund["available"]) == ("0.00", "300.00", "9700.00")
    print("\nDEMO OK: $300.00 paid, $0.00 committed, $9,700.00 available of $10,000.00.")
    print(f"Server log (stderr) written to {LOG}")


if __name__ == "__main__":
    asyncio.run(main())
