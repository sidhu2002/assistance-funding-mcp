# How AI was used

The exercise was done with Claude Code, an agentic coding assistant working in a local folder. It was given the invitation email and the take-home document. It wrote the specification, the code, the tests and these documents, and ran the commands whose results are reported. My part was direction and review. Nothing here is a staged mistake.

## 1. Requirements and specification

**Context given.** The take-home document, which itself requires the specification before any code.

**Result.** `docs/SPEC.initial.md`, saved before the first source file. The brief says "retry behaviour" and "duplicate financial effects" without defining them. The agent made them explicit: an idempotency key for creation; approve, reject and pay succeed with `changed: false` when the request is already in the target state; any other state is `INVALID_TRANSITION`. It also fixed the order of checks and chose `NOT_FOUND` for another nonprofit's records so existence does not leak.

**Corrections.**
- Its first proposal was TypeScript, justified as "what Bonterra likely uses", a guess with no evidence. It switched to Python, reasoning that I should be able to explain the code in the follow-up interview.
- It wrote that reasoning into this document as if I had said it. I challenged the attribution, since I had never said it, and it was corrected.
- I asked for a point-by-point review against the brief. It found the specification lacked tool descriptions and full schemas, and that the seed data had no transportation fund for Community Bridge. Both were added.

**Evidence.** Every acceptance row in SPEC section 6 has a named test in `docs/TRACEABILITY.md`.

## 2. Implementation

**Context given.** The specification. Later I asked the agent to check whether the pinned SDK version was current and to justify the choice.

**Result.** Before writing the server the agent read the installed SDK source instead of relying on memory. It found the SDK validated input before any handler code ran, which would have broken the specified order of checks, so it chose the low-level `Server` and validated inside the application.

**Correction.** It had pinned `mcp` 1.30.0, the end of the old line, because that was the API it knew. When I asked, it ran the suite on 2.4.0: 80 passed and 5 failed, because the server exited at startup (`'Server' object has no attribute 'list_tools'`). It read the 2.x source and moved the handlers into the `Server` constructor.

**Evidence.** The full suite passes on 2.4.0. `test_role_is_checked_before_input` tests the behaviour the design choice was made for.

## 3. Debugging and verification

**Context given.** I asked for the design to be checked against current MCP guidance for gaps and, later, for exhaustive end-to-end testing including edge cases.

**Results and corrections.**
- **A failing test.** The first full run gave 84 passed, 1 failed, a `TypeError` in the AI-written test helper, whose parameter name collided with a tool argument. The bug was in the helper, not the server.
- **Can the concurrency tests fail?** The agent weakened `BEGIN IMMEDIATE` to `BEGIN`. The tests failed (4 to 6 of 6, depending on timing) and passed once restored. This shows they create real contention; it does not show an overspend, because the other two safeguards still held.
- **Research against the MCP specification.** It found that an unknown tool name should be a protocol error (fixed) and that the specification's rate-limiting requirement was not mentioned (now a documented non-goal). It verified nothing on testing practice.
- **An independent client.** The MCP Inspector sent `300.00` as a JSON number. The refusal was right and the message unhelpful, so the message now says to send a string.
- **An AI client.** A separate headless Claude Code session, given only this server and eight tasks in plain language, completed them through the tools and was refused where the rules say it should be.
- **A real server bug.** While adding edge cases the agent probed amounts written with non-Latin digits. An amount mixing an ASCII digit and an Arabic-Indic digit was accepted and stored as 1,300 cents. The pattern now allows only `0` to `9`.

**Evidence.** The results tables in `docs/TRACEABILITY.md`, which also list what was not run.

## My own review

I worked through the agent throughout: it wrote the files and ran the commands, and I decided what to question, what to accept and when the work was done. The points where my direction changed the result:

- **Attribution.** I caught the agent presenting its own reasoning as mine in this document.
- **SDK version.** I questioned the pin to the old release line, which led to the move to 2.4.0.
- **Gaps.** I asked for a check against current MCP guidance. It surfaced the unknown-tool behaviour and the unmentioned rate-limiting requirement.
- **The brief, point by point.** I asked for a review of the submission against each section of the brief. It found the missing tool schemas in the specification and the missing transportation fund.
- **Edge cases.** I asked for exhaustive end-to-end testing. That is what found the non-ASCII digit bug in amounts.
- **A real AI client.** I asked for the server to be driven by an AI agent, not only by scripted clients.
- **Documentation.** I asked for the documents and code comments to be rewritten as a whole once the design had settled.
- **Scope.** I kept everything local, with no repository or deployment, and chose to document rate limiting as a non-goal instead of building it.
