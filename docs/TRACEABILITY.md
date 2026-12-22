# Requirement to implementation to test

Code is under `src/assistance_mcp/`, tests under `tests/`. Acceptance IDs (A1 to A17) are from SPEC section 6. Test files: `lifecycle`, `permissions`, `edge` (`test_edge_cases.py`), `concurrency`, `money`, `setup` (`test_setup_and_startup.py`), `inmemory` (`test_server_inmemory.py`), `e2e` (`test_mcp_e2e.py`) and `e2e_edges` (`test_mcp_e2e_edges.py`). The last two run through real MCP stdio connections.

| Req | Implementation | Tests |
|---|---|---|
| R1 create, pending, no reservation | `service.create_request` | `lifecycle::test_brief_example_create_approve_pay` (A1), `::test_pending_requests_do_not_reserve` |
| R2 approve reserves | `service.approve_request` | `lifecycle::test_brief_example_create_approve_pay` (A2), `edge::test_funds_are_independent` |
| R3 insufficient funds | conditional `UPDATE funds` in `service.approve_request` | `lifecycle::test_insufficient_funding` (A6), `::test_exact_available_amount_is_approved`, `edge::test_insufficient_funds_says_how_much_is_available`, `::test_largest_amount_is_stored_exactly_and_cannot_be_approved` |
| R4 reject | `service.reject_request` | `lifecycle::test_reject_leaves_funding_unchanged_and_is_final` (A7), `edge::test_rejecting_one_request_lets_another_use_the_fund`, `e2e_edges::test_rejection_and_reads_over_mcp` |
| R5 payment | `service.record_payment`, `payments` table | `lifecycle::test_brief_example_create_approve_pay` (A3), `edge::test_paid_money_still_counts_against_the_allocation` |
| R6 transitions, immutability | status checks in `service.py`; no update tool exists | `lifecycle::test_disallowed_transitions` (A8), A7 test, `edge::test_database_refuses_invalid_states` |
| R7 exact cents | `money.py`; `INTEGER` columns in `db.SCHEMA` | `test_money.py` (A12, A16), `lifecycle::test_cent_arithmetic_through_the_fund` |
| R8 atomic approval | `db.write_transaction` (`BEGIN IMMEDIATE`), conditional update, CHECK constraint | `concurrency::test_competing_approvals_cannot_overspend` (A14), `::test_competing_approvals_from_separate_processes`, `::test_mixed_load_keeps_the_books_consistent`, `e2e_edges::test_competing_approvals_from_separate_mcp_servers`, `permissions::test_database_refuses_overspend` |
| R9 no duplicate effects | state checks in `approve_request`, `record_payment`; `UNIQUE (created_by, idempotency_key)`; `UNIQUE (request_id)` on payments | `lifecycle::test_repeated_approval_reserves_once` (A4), `::test_payment_retry_pays_once` (A5), `::test_create_is_idempotent_per_key` (A13); `edge` idempotency tests; `concurrency` (A15 and the payment, create and approve/reject races); `e2e_edges::test_competing_payments_from_separate_mcp_servers` |
| R10 identity | `service.authenticate`, `server.main` (environment variable) | `permissions::test_missing_or_unknown_identity_is_rejected_for_every_tool` (A11), `e2e::test_missing_or_unknown_identity_over_mcp`, `e2e_edges::test_identity_with_surrounding_spaces_and_wrong_case` |
| R11 roles | `ToolSpec.role`, check in `tools.execute` | `permissions::test_role_restrictions` (A9), `edge::test_tool_roles_are_exactly_as_specified`, `::test_role_matrix` (6 identities by 9 tools), `e2e_edges::test_role_matrix_over_mcp` (the same 54 pairs over MCP) |
| R12 nonprofit boundary | `nonprofit_id` filter in every query in `service.py`; composite foreign keys | `permissions::test_cross_nonprofit_access` (A10), `edge::test_cross_nonprofit_access_in_the_other_direction`, `permissions::test_database_refuses_request_mixing_nonprofits`, `e2e::test_full_lifecycle_with_three_identities` |
| R13 arguments and text grant nothing | `schemas.Input` (`extra="forbid"`); no identity arguments on any tool | `permissions::test_invalid_create_input_stores_nothing` (A12), `::test_stored_text_grants_nothing`, `edge::test_text_is_stored_and_returned_exactly` |
| R14 failures change nothing | rollback in `db.write_transaction`; checks precede writes | every failure test compares a full database snapshot before and after; `edge::test_failure_in_the_middle_of_a_write_rolls_everything_back` |
| R15 lookup and summaries | the five read operations in `service.py` | `lifecycle::test_lookup_and_listing`, `edge::test_participant_search`, `::test_request_filters_and_limit`, `::test_summary_follows_the_lifecycle`, `::test_who_and_when_are_recorded` |
| R16 discoverable, schemas, structured, error codes | `tools.TOOLS`, `schemas.py`, `server.build_server`, `errors.py` | `e2e::test_tools_are_discoverable_with_schemas`, `::test_every_result_conforms_to_its_published_output_schema`, `e2e_edges::test_every_error_code_over_mcp`, `inmemory` (A17, internal errors, annotations), `edge::test_wrong_types_and_values_are_validation_errors`, `::test_length_boundaries`, `setup::test_schema_appendix_matches_the_code` |
| R17 persistence, reset, seed | `db.py`, `reset.py` | `setup::test_reset_is_repeatable_and_wipes_previous_work`, `::test_seed_data_meets_the_brief`, `::test_reset_command_line`, `::test_server_refuses_to_start_without_a_database`, `e2e_edges::test_data_survives_server_restarts` |
| R18 stdio, logs off stdout | `server.main` (logging to stderr) | `e2e::test_error_shapes_and_logs_stay_off_stdout`, `setup::test_server_start_does_not_change_the_database`, demo client |

## How competing approvals are handled and verified

Handled in the database, in three layers (SPEC section 3): a `BEGIN IMMEDIATE` write lock, a conditional update that only reserves when the amount fits, and a CHECK constraint.

| Verification | What it shows |
|---|---|
| Threads: 8 callers, own connections, released together by a barrier | Eight $300 approvals against $1,000: exactly 3 succeed, 5 get `INSUFFICIENT_FUNDS`. Also one request approved 8 times, paid 8 times, approve racing reject, and a mixed load whose books must still balance. |
| Processes: 6 Python processes approving at one moment | The same result without shared memory. |
| MCP servers: 4 server processes, each driven by its own MCP client | Four $1,000 approvals against $2,500: exactly 2 succeed. Three servers paying one request: one payment. |
| Mutation: `BEGIN IMMEDIATE` weakened to `BEGIN` | The concurrency tests fail, so they produce real contention. No overspend appeared, because the other two layers held; callers got `database is locked` where a clean answer was expected. |

## Actual results

Windows 11, Python 3.13, `mcp` 2.4.0, 2026-12-21.

| Check | Result |
|---|---|
| `python -m pytest` | 243 passed, 0 failed, about 80 s. Three consecutive runs. |
| `python scripts/demo_client.py` | Ends with `DEMO OK`: 0.00 committed, 300.00 paid, 9700.00 available. |
| Live run against the seeded local database with the MCP Inspector CLI 2.20.0, an independent client | 25 calls, all as expected: the lifecycle, a replay, and 16 refusals covering every error code. Afterwards the database held one paid request, one rejected request and one payment of $300.00. |
| An AI client: headless Claude Code 2.1.353 with only this server attached, as three connections (case worker, manager, finance), given eight tasks in plain language | It discovered the tools and completed all eight in 11 tool calls, sending the amount as a string and choosing its own idempotency keys. It was refused twice, as intended: `FORBIDDEN` when the case worker tried to approve, `INSUFFICIENT_FUNDS` for $2,600 against $2,500. A repeated payment returned `changed: false`. The database afterwards: Rent Relief 0.00 committed, 450.75 paid; one paid and one rejected request; one payment. |
| Mutation check | Four runs on 2.4.0, with the 6 concurrency tests that existed then: 4, 6, 4 and 6 failed, so the count depends on timing. Restored: all pass. Not repeated for the 4 concurrency tests added later. |
| Submission archive unpacked into an empty folder, new virtual environment, README steps | 243 passed; demo ended with `DEMO OK`. This row was written afterwards and the archive rebuilt; no other file changed in between. |

Failures met on the way, all fixed:

| When | What happened |
|---|---|
| First run of the suite | 84 passed, 1 failed: a bug in a test helper, not in the server. |
| First try of the 1.x server code on `mcp` 2.4.0 | 80 passed, 5 failed: the server exited at startup because the 2.x API differs. |
| First Inspector call to `create_request` | `VALIDATION_ERROR`: the Inspector sent the amount as a number. Correct refusal, unhelpful message; the message was improved. |
| Edge-case probing of amounts | A server bug: an amount mixing an ASCII digit with a digit from another script was accepted and stored as 1,300 cents. Fixed by allowing only `0` to `9`. |
| Writing the edge-case tests | Two new tests failed on their first run because the tests were wrong, not the server: one expected `ok` from a read tool called without its required argument, one caught a protocol error in the wrong place. |

Not run: Linux or macOS; Python versions other than 3.13; AI hosts other than Claude Code (for example Claude Desktop); the official MCP conformance tool; more than 8 concurrent callers; very large data volumes.
