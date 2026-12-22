# Emergency Assistance Funding MCP server

A headless MCP server for the Community Bridge take-home. Staff submit, approve, reject and pay assistance requests, and read funding summaries, through any MCP client over stdio.

| Document | Contents |
|---|---|
| [docs/SPEC.md](docs/SPEC.md) | Current specification, implementation plan, production security, open questions, changes |
| [docs/SPEC.initial.md](docs/SPEC.initial.md) | The specification as saved before implementation |
| [docs/TOOL_SCHEMAS.md](docs/TOOL_SCHEMAS.md) | Appendix: every tool's description and full input and output schema (generated) |
| [docs/TRACEABILITY.md](docs/TRACEABILITY.md) | Requirement to code to test mapping, and actual results |
| [docs/AI_WORKFLOW.md](docs/AI_WORKFLOW.md) | How AI was used, with three examples |

## Setup, run, test

Needs Python 3.11 or newer (developed on 3.13). Commands are for PowerShell; on macOS or Linux use `.venv/bin/python`.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock   # exact versions of every dependency
.venv\Scripts\python -m pip install --no-deps -e .

.venv\Scripts\python -m assistance_mcp.reset     # create or reset the database with seed data
.venv\Scripts\python -m pytest                   # 243 tests, about 80 seconds
.venv\Scripts\python scripts\demo_client.py      # scripted MCP client walk-through, ends with DEMO OK
```

The demo resets its own database (`data/demo.db`), then connects as a case worker, a program manager and a finance user in turn: it discovers the tools, creates a request, approves it, records payment and reads the final funding summary. It also shows a refused approval and a refused cross-nonprofit read.

To start the server by hand (normally the MCP client does this):

```powershell
$env:ASSISTANCE_STAFF_ID = "cb-manager"
.venv\Scripts\python -m assistance_mcp.server
```

| Variable | Meaning | Default |
|---|---|---|
| `ASSISTANCE_STAFF_ID` | The fixture identity this server process acts as | none: every call is rejected |
| `ASSISTANCE_DB_PATH` | SQLite file | `data/assistance.db` |

The server never creates or resets data; without a database it exits and says to run the reset command. `mcp-config.example.json` is a client configuration with one server entry per identity.

## Seed data

| Nonprofit | Staff (one per role) | Funds | Participants |
|---|---|---|---|
| Community Bridge | `cb-caseworker`, `cb-manager`, `cb-finance` | `cb-rent` $10,000, `cb-utilities` $2,500, `cb-transport` $3,000 | `cb-p-001` to `cb-p-003` |
| Harbor Hope | `hh-caseworker`, `hh-manager`, `hh-finance` | `hh-rent` $7,500, `hh-transport` $5,000 | `hh-p-001`, `hh-p-002` |

## Layout

| Path | Responsibility |
|---|---|
| `src/assistance_mcp/money.py` | Parse and format USD as integer cents |
| `src/assistance_mcp/db.py` | Schema, connection, write transaction |
| `src/assistance_mcp/service.py` | Business operations, all scoped to the caller's nonprofit |
| `src/assistance_mcp/schemas.py` | Input and output models (the published JSON schemas) |
| `src/assistance_mcp/tools.py` | Tool registry; `execute()` enforces identity, role, validation |
| `src/assistance_mcp/server.py` | MCP stdio server and error mapping |
| `src/assistance_mcp/reset.py` | Setup/reset command and seed data |
| `tests/` | Unit, permission, edge-case, concurrency, startup and MCP end-to-end tests |
| `scripts/demo_client.py` | The reproducible client demonstration |
| `scripts/export_schemas.py` | Regenerates `docs/TOOL_SCHEMAS.md` |

## Key decisions

- **Integer cents, string input.** Amounts arrive as strings and are stored as integers, so no float is involved.
- **Competing approvals.** Each client runs its own server process against one file, so protection is in the database: a `BEGIN IMMEDIATE` write lock, a conditional `UPDATE ... WHERE available >= amount`, and a CHECK constraint. How this was verified is in TRACEABILITY.md.
- **Retries are safe.** Creation takes an idempotency key. Approve, reject and pay return `changed: false` when the request is already in the target state.
- **Identity from the environment, never from arguments.** Unknown arguments are refused, and another nonprofit's records are reported as `NOT_FOUND`.
- **Low-level MCP `Server`** (SDK 2.4.0), so the order of checks and the error shape are the application's.

## Limitations

- Tested only on Windows with Python 3.13. Clients used: the SDK client, the MCP Inspector CLI and one AI client (headless Claude Code). Not tried in other AI hosts such as Claude Desktop, nor against the official conformance tool.
- No rate limiting, which the MCP specification requires of servers. It is a stated non-goal here and belongs at the HTTP layer of a hosted version (SPEC sections 1 and 8).
- Amounts must be JSON strings. A client that sends a number is refused with a message saying what to send; with the Inspector CLI, quote the value: `--tool-arg 'amount="300.00"'`.
- SQLite allows one writer at a time. A hosted version would use PostgreSQL with the same conditional update.
- The environment-variable identity is a trusted fixture, not authentication.
- The audit trail is `created_by`, `decided_by`, `recorded_by` and the stderr log. There is no audit table.
- `list_requests` has a limit but no paging. Idempotency keys are kept forever.

## Next priorities

1. HTTP transport with OAuth token validation and rate limits (SPEC section 8).
2. An append-only audit table written in the same transaction as each change.
3. Paging for lists, and CI across Linux and several Python versions.

## Time spent

About 2.2 hours of active work in total, mine and the agent's together, on 21 December. This is measured from the session log, counting pauses of up to ten minutes, plus two background research runs. The work was spread over a longer day with breaks.
