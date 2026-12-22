# Emergency Assistance Funding: Specification

Version 1.0 (initial, written before implementation). Later changes are listed in section 10.

## 1. Requirements

**Users.** Staff of a nonprofit, each with exactly one role: case worker, program manager or finance. They reach the system through an MCP client (an AI assistant or a script). Participants are not users.

**Goals.** Replace spreadsheet tracking of assistance requests with a headless MCP server that keeps each fund's committed, paid and available amounts correct under retries and concurrent use, and keeps each nonprofit's records private.

**Non-goals.** UI, real payments, OAuth implementation, hosting, MCP resources and prompts, participant intake, grant applications, partial payments, cancellations, refunds, editing requests, managing staff or funds.

| ID | Requirement |
|---|---|
| R1 | A case worker creates a request for an existing participant with purpose, amount and fund. It starts as `pending` and reserves nothing. |
| R2 | A program manager approves a `pending` request. Approval reserves the full amount against the fund. |
| R3 | Approval fails with `INSUFFICIENT_FUNDS` when amount > available. Nothing changes. |
| R4 | A program manager rejects a `pending` request. Funding is unchanged. |
| R5 | Finance records payment of an `approved` request for its full amount. The amount moves from committed to paid; available does not change. |
| R6 | Only `pending→approved`, `pending→rejected` and `approved→paid` are allowed. Requests are immutable apart from these transitions. |
| R7 | Amounts are positive USD with exact cent arithmetic. |
| R8 | Approval and reservation are one atomic step. Competing approvals cannot overspend a fund. |
| R9 | Retries cause no duplicate financial effect: a request is reserved at most once and paid at most once; a retried creation does not create a second request. |
| R10 | Every call is made by a fixture identity resolved on the server to a role and nonprofit. Missing or unknown identities are rejected. |
| R11 | Role permissions: all roles read; case worker creates; program manager approves and rejects; finance pays. |
| R12 | A caller only sees and changes records of their own nonprofit. |
| R13 | Tool arguments and stored text cannot grant permissions or select a nonprofit. |
| R14 | Any invalid or unauthorized action leaves business state unchanged. |
| R15 | Staff can look up participants and funds, retrieve requests, and get funding summaries. |
| R16 | Tools are discoverable, validate input, declare output schemas and return structured results. Errors carry a stable code. |
| R17 | Data persists locally. A setup/reset command, separate from startup, loads seed data for two nonprofits. |
| R18 | The server runs over stdio. Logs never go to the protocol stream. |

## 2. Business behaviour

**States.** `pending` (initial), `approved`, `rejected`, `paid`. `rejected` and `paid` are final.

**Fund arithmetic.** Each fund holds `allocation`, `committed` and `paid`, in cents. `available = allocation - committed - paid`. Invariant: `committed >= 0`, `paid >= 0`, `committed + paid <= allocation`.

| Action | committed | paid | available |
|---|---|---|---|
| create, reject | no change | no change | no change |
| approve amount A (needs A <= available) | +A | no change | -A |
| pay amount A | -A | +A | no change |

Pending requests are not reserved, so the sum of pending requests may exceed available. Each approval is checked at the time it happens. A request for exactly the available amount is approved.

**Validation.** `amount` is a string such as `"300"` or `"300.50"`: digits, optional point and one or two decimals, greater than zero, at most 9 integer digits. JSON numbers are refused so no binary float is ever involved. `purpose` is 1 to 500 characters after trimming. Unknown arguments are refused (R13). The participant and fund must exist in the caller's nonprofit.

**Retry behaviour (R9).**
- `create_request` takes a required `idempotency_key` chosen by the client. The same key from the same staff member with the same arguments returns the original request with `replayed: true`. The same key with different arguments fails with `IDEMPOTENCY_CONFLICT`.
- `approve_request`, `reject_request` and `record_payment` are idempotent by state. Repeating an action on a request already in the target state succeeds with `changed: false` and has no effect. Any other state fails with `INVALID_TRANSITION` (for example approving a rejected or paid request, or paying a pending one).

**Order of checks in every call:** identity, role, input validation, record lookup scoped to the nonprofit, state, funds. The first failure ends the call and the transaction rolls back.

## 3. Data model

Storage is one SQLite file. Money is stored as integer cents (`INTEGER`), never as a float. Output shows both `amount_cents` and a formatted `amount` string.

| Entity | Fields | Notes |
|---|---|---|
| nonprofit | id, name | The tenant. |
| staff | id, nonprofit_id, name, role | One role per identity. |
| participant | id, nonprofit_id, full_name | |
| fund | id, nonprofit_id, name, allocation_cents, committed_cents, paid_cents | CHECK constraint enforces the invariant. |
| request | id, nonprofit_id, participant_id, fund_id, purpose, amount_cents, status, idempotency_key, created_by, created_at, decided_by, decided_at, decision_reason | UNIQUE (created_by, idempotency_key). |
| payment | id, request_id, nonprofit_id, fund_id, amount_cents, recorded_by, recorded_at | UNIQUE (request_id): one payment per request. |

Every row except a nonprofit carries `nonprofit_id`. A request refers to its participant and fund through composite foreign keys `(id, nonprofit_id)`, so the database refuses a request that mixes nonprofits. The fund counters are stored so the invariant can be a CHECK constraint; they must always equal the sums over that fund's approved and paid requests (tested).

**Concurrency (R8).** Each MCP client runs its own server process against the same file, so protection lives in the database. Every write runs in a `BEGIN IMMEDIATE` transaction, which takes SQLite's single write lock before reading. Approval then runs a conditional update, `SET committed = committed + A WHERE allocation - committed - paid >= A`, and treats zero affected rows as `INSUFFICIENT_FUNDS`. The CHECK constraint is a third line of defence.

## 4. MCP interface

All amounts in results appear as `amount_cents` plus `amount`. A failed call returns `isError: true` with JSON text `{"error": {"code", "message", "details"}}`.

| Tool | Role | Input | Result | Side effect |
|---|---|---|---|---|
| `list_participants` | any | `query?` (name contains) | `participants[]` | none |
| `list_funds` | any | none | `funds[]` with available | none |
| `create_request` | case worker | `participant_id`, `fund_id`, `purpose`, `amount`, `idempotency_key` | `request`, `replayed` | inserts a pending request |
| `approve_request` | program manager | `request_id` | `request`, `fund`, `changed` | reserves the amount |
| `reject_request` | program manager | `request_id`, `reason?` | `request`, `changed` | status only |
| `record_payment` | finance | `request_id` | `request`, `payment`, `fund`, `changed` | committed to paid, inserts a payment |
| `get_request` | any | `request_id` | `request` | none |
| `list_requests` | any | `status?`, `fund_id?`, `participant_id?`, `limit?` (1 to 200, default 50) | `requests[]` newest first | none |
| `get_funding_summary` | any | `fund_id?` | `funds[]` with allocation, committed, paid, available, pending total and request counts; `totals` | none |

Error codes: `UNAUTHENTICATED`, `FORBIDDEN`, `VALIDATION_ERROR`, `NOT_FOUND`, `INVALID_TRANSITION`, `INSUFFICIENT_FUNDS`, `IDEMPOTENCY_CONFLICT`, `INTERNAL`. The full JSON schemas are served by `tools/list` and built from the models in `schemas.py`.

## 5. Permissions

The launcher sets `ASSISTANCE_STAFF_ID` in the server's environment. The server looks that id up in the `staff` table on every call and takes the role and nonprofit from the row. No tool accepts a staff id, role or nonprofit id, and unknown arguments are refused. Every query filters on the caller's `nonprofit_id`. A record in another nonprofit is reported as `NOT_FOUND`, the same as one that does not exist, so existence does not leak. Purpose and reason text are stored and returned as data only.

## 6. Acceptance criteria

Seed fund "Rent Relief" of nonprofit CB has allocation $10,000.00.

| ID | Given / when | Then |
|---|---|---|
| A1 | Case worker creates $300.00 | pending; fund 0 committed, 0 paid, 10,000 available |
| A2 | Manager approves it | approved; 300 committed, 9,700 available |
| A3 | Finance pays it | paid; 0 committed, 300 paid, 9,700 available |
| A4 | Manager approves the same request again | success, `changed: false`, committed still 300 |
| A5 | Finance pays again | success, `changed: false`, one payment row, paid still 300 |
| A6 | Approve $600 when 500 is available | `INSUFFICIENT_FUNDS`, request still pending, fund unchanged |
| A7 | Reject a pending request | rejected, fund unchanged; approving it afterwards gives `INVALID_TRANSITION` |
| A8 | Pay a pending or rejected request | `INVALID_TRANSITION`, nothing changes |
| A9 | Case worker approves; manager pays; finance creates | `FORBIDDEN`, nothing changes |
| A10 | Staff of nonprofit HH reads or acts on a CB request, fund or participant | `NOT_FOUND`; HH lists contain no CB rows |
| A11 | Identity missing or unknown | every tool returns `UNAUTHENTICATED` |
| A12 | Amount `"0"`, `"-5"`, `"1.999"`, `"abc"`, or the number `300`; empty purpose; extra argument `role` | `VALIDATION_ERROR`, nothing stored |
| A13 | Same idempotency key twice; then with a different amount | one request, second call `replayed: true`; then `IDEMPOTENCY_CONFLICT` |
| A14 | 8 concurrent approvals of $300 requests with $1,000 available | exactly 3 succeed, 5 get `INSUFFICIENT_FUNDS`, committed = 900 |
| A15 | 8 concurrent approvals of the same request | committed rises once |
| A16 | `"0.10"` + `"0.20"` approved on one fund | committed is exactly 30 cents |

## 7. Implementation plan

| # | Task | Depends on | Done when |
|---|---|---|---|
| T1 | Money parsing and formatting | none | unit tests for A12, A16 pass |
| T2 | Schema, connection, reset command with seed data | none | reset runs twice with the same result |
| T3 | Identity and role checks | T2 | A9, A11 pass at service level |
| T4 | Service operations with transactions | T1 to T3 | A1 to A8, A10, A13 pass |
| T5 | Concurrency tests | T4 | A14, A15 pass repeatedly |
| T6 | MCP server: tools, schemas, error mapping, stderr logging | T4 | tools/list shows 9 tools with output schemas |
| T7 | End-to-end tests and demo client over stdio | T6 | lifecycle passes through MCP with three identities |
| T8 | Traceability table, README | all | every requirement maps to code and a test |

**Delegating to an AI agent.** One task per prompt, with this spec, the acceptance rows it must satisfy and the files it may touch. The agent may not change the spec or weaken a test to pass; a spec problem is reported and recorded in section 10. Each task is accepted only when its gate passes by running the tests, and the diff is read for the things tests miss: queries without a nonprofit filter, money that passes through a float, writes outside a transaction, and anything printed to stdout.

## 8. Production security (HTTP transport)

The MCP server becomes an OAuth 2.1 resource server; the existing provider stays the authorization server. The server publishes protected resource metadata (RFC 9728) naming that provider, and answers unauthenticated requests with 401 and a `WWW-Authenticate` header pointing to it. On each request it validates the bearer token: signature against the provider's JWKS (cached, rotated), issuer, expiry, and audience equal to this server's own URI (RFC 8707), so tokens issued for other services are refused. Tokens are never passed on to downstream services. The token's subject maps to a staff record through a membership table (subject, nonprofit, role), which replaces the environment variable; the rest of the permission code is unchanged. Scopes such as `requests:write` are a coarse first gate, and the role and nonprofit checks in section 5 remain the business authorization. A user in several nonprofits must pick one per session, carried as a claim, never as a tool argument. HTTPS only, short token lifetimes, and an audit log of who did what.

## 9. Open questions and assumptions

| Question for the business | Assumption made |
|---|---|
| Can someone hold two roles, or approve a request they created? | One role per person, so the question does not arise. |
| Should pending requests warn when they exceed available? | No block; the summary shows the pending total. |
| Is a rejection reason required? | Optional, up to 500 characters. |
| Is there a cap per request or per participant? | Only the fund's available amount. |
| Do funds have start and end dates, or can allocations change? | Fixed allocation, no dates. |
| Should payment record a reference such as a cheque number? | Not captured; the server generates a payment id. |
| May finance and case workers see every request in the nonprofit? | Yes, the brief gives all roles read access. |
| Do approved requests expire if never paid? | No; cancellation is out of scope, so the money stays committed. |

## 10. Revision log

No changes yet.
