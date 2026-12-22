"""Edge cases across R1 to R16: the full role matrix, boundaries, wrong types, rollback,
filters, stored text and database constraints."""

import sqlite3
from datetime import datetime

import pytest

from assistance_mcp import service
from assistance_mcp.errors import AppError, InsufficientFunds
from assistance_mcp.tools import TOOLS, execute

CW, PM, FIN = "cb-caseworker", "cb-manager", "cb-finance"
VALID = dict(participant_id="cb-p-001", fund_id="cb-rent", purpose="Rent", amount="300.00",
             idempotency_key="k1")
STAFF_ROLE = {
    "cb-caseworker": "case_worker", "cb-manager": "program_manager", "cb-finance": "finance",
    "hh-caseworker": "case_worker", "hh-manager": "program_manager", "hh-finance": "finance",
}


def money(fund):
    return fund["committed_cents"], fund["paid_cents"], fund["available_cents"]


# --- Permissions -------------------------------------------------------------------------

def test_tool_roles_are_exactly_as_specified():
    """R11: pins the registry itself, so a tool cannot quietly lose its role."""
    assert {name: spec.role for name, spec in TOOLS.items()} == {
        "list_participants": None, "list_funds": None, "get_request": None,
        "list_requests": None, "get_funding_summary": None,
        "create_request": "case_worker",
        "approve_request": "program_manager", "reject_request": "program_manager",
        "record_payment": "finance",
    }


@pytest.mark.parametrize("staff_id", STAFF_ROLE)
@pytest.mark.parametrize("tool", TOOLS)
def test_role_matrix(app, staff_id, tool):
    """R11: every identity against every tool. Wrong role is FORBIDDEN and changes nothing."""
    before = app.snapshot()
    try:
        app.call(staff_id, tool)
        result = "ok"
    except AppError as exc:
        result = exc.code
    required = TOOLS[tool].role
    if required is None or required == STAFF_ROLE[staff_id]:
        assert result in ("ok", "VALIDATION_ERROR")  # allowed; write tools still need arguments
    else:
        assert result == "FORBIDDEN"
    assert app.snapshot() == before


def test_cross_nonprofit_access_in_the_other_direction(app):
    """R12: Community Bridge staff cannot see or act on Harbor Hope records either."""
    request_id = app.new_request("100.00", fund_id="hh-rent", staff_id="hh-caseworker",
                                 participant_id="hh-p-001")
    approved = app.new_request("50.00", fund_id="hh-rent", staff_id="hh-caseworker",
                               participant_id="hh-p-002")
    app.call("hh-manager", "approve_request", request_id=approved)
    before = app.snapshot()
    assert app.error(CW, "get_request", request_id=request_id) == "NOT_FOUND"
    assert app.error(PM, "approve_request", request_id=request_id) == "NOT_FOUND"
    assert app.error(PM, "reject_request", request_id=request_id) == "NOT_FOUND"
    assert app.error(FIN, "record_payment", request_id=approved) == "NOT_FOUND"
    assert app.error(FIN, "get_funding_summary", fund_id="hh-rent") == "NOT_FOUND"
    assert app.call(PM, "list_requests")["requests"] == []
    assert app.call(PM, "list_requests", participant_id="hh-p-001")["requests"] == []
    assert app.call(PM, "list_participants", query="Taylor")["participants"] == []
    assert app.call(FIN, "get_funding_summary")["totals"]["committed_cents"] == 0
    assert app.snapshot() == before


def test_unknown_tool_in_process(app):
    assert app.error(PM, "delete_everything") == "NOT_FOUND"


@pytest.mark.parametrize("arguments", ["a string", 5, ["request_id"]])
def test_arguments_must_be_an_object(app, arguments):
    with pytest.raises(AppError) as caught:
        execute(app.path, PM, "approve_request", arguments)
    assert caught.value.code == "VALIDATION_ERROR"


# --- Input boundaries and types ----------------------------------------------------------

def test_length_boundaries(app):
    """One below or at the limit is accepted; one over is refused."""
    ok = app.call(CW, "create_request", **{**VALID, "purpose": "x" * 500, "idempotency_key": "k" * 100})
    assert len(ok["request"]["purpose"]) == 500
    assert app.error(CW, "create_request", **{**VALID, "idempotency_key": "k" * 101}) == "VALIDATION_ERROR"
    assert app.error(CW, "create_request", **{**VALID, "participant_id": "p" * 65}) == "VALIDATION_ERROR"
    assert app.error(CW, "get_request", request_id="r" * 64) == "NOT_FOUND"
    assert app.error(CW, "get_request", request_id="r" * 65) == "VALIDATION_ERROR"
    assert app.call(CW, "list_participants", query="z" * 100)["participants"] == []
    assert app.error(CW, "list_participants", query="z" * 101) == "VALIDATION_ERROR"
    assert len(app.call(CW, "list_requests", limit=1)["requests"]) == 1
    assert len(app.call(CW, "list_requests", limit=200)["requests"]) == 1
    request_id = ok["request"]["id"]
    assert app.error(PM, "reject_request", request_id=request_id, reason="r" * 501) == "VALIDATION_ERROR"
    assert app.call(PM, "reject_request", request_id=request_id, reason="r" * 500)["changed"] is True


@pytest.mark.parametrize("tool, staff, arguments", [
    ("get_request", CW, {"request_id": 123}),
    ("get_request", CW, {"request_id": None}),
    ("get_request", CW, {"request_id": ""}),
    ("get_request", CW, {"request_id": "   "}),
    ("get_request", CW, {"request_id": ["req_1"]}),
    ("get_request", CW, {}),
    ("approve_request", PM, {"request_id": {"id": "x"}}),
    ("reject_request", PM, {"request_id": "x", "reason": 5}),
    ("record_payment", FIN, {"request_id": True}),
    ("list_requests", CW, {"limit": "5"}),
    ("list_requests", CW, {"limit": True}),
    ("list_requests", CW, {"limit": 1.5}),
    ("list_requests", CW, {"limit": -1}),
    ("list_requests", CW, {"status": 1}),
    ("list_requests", CW, {"status": "PENDING"}),
    ("list_requests", CW, {"fund_id": ""}),
    ("list_participants", CW, {"query": 5}),
    ("list_funds", CW, {"anything": 1}),
    ("get_funding_summary", CW, {"fund_id": ""}),
    ("get_funding_summary", CW, {"fund_id": 7}),
    ("create_request", CW, {**VALID, "amount": True}),
    ("create_request", CW, {**VALID, "amount": None}),
    ("create_request", CW, {**VALID, "amount": ["300.00"]}),
    ("create_request", CW, {**VALID, "amount": "1\u0663"}),
    ("create_request", CW, {**VALID, "amount": "1234567890.00"}),
    ("create_request", CW, {**VALID, "purpose": 5}),
    ("create_request", CW, {**VALID, "idempotency_key": 5}),
    ("create_request", CW, {**VALID, "fund_id": None}),
])
def test_wrong_types_and_values_are_validation_errors(app, tool, staff, arguments):
    """R16, A12: nothing is coerced, and nothing is stored."""
    before = app.snapshot()
    assert app.error(staff, tool, **arguments) == "VALIDATION_ERROR"
    assert app.snapshot() == before


def test_surrounding_whitespace_is_trimmed(app):
    created = app.call(CW, "create_request", **{**VALID, "purpose": "  Rent  ", "amount": " 300.00 "})
    assert created["request"]["purpose"] == "Rent"
    assert created["request"]["amount_cents"] == 30_000
    assert app.call(CW, "create_request", **VALID)["replayed"] is True


@pytest.mark.parametrize("text", [
    "Robert'); DROP TABLE requests;--",
    'He said "pay it" & left <b>now</b>',
    "Line one\nLine two\ttabbed",
    "Loyer en retard \u2013 \u00e9t\u00e9 \u20ac \u4f4f\u5b85 \U0001f3e0",
    "%_\\ wildcard characters",
])
def test_text_is_stored_and_returned_exactly(app, text):
    """R13: purpose and reason are data. Odd characters neither break nor alter anything."""
    created = app.call(CW, "create_request", **{**VALID, "purpose": text})
    request_id = created["request"]["id"]
    assert created["request"]["purpose"] == text
    rejected = app.call(PM, "reject_request", request_id=request_id, reason=text)
    assert rejected["request"]["decision_reason"] == text
    assert app.call(FIN, "get_request", request_id=request_id)["request"]["purpose"] == text
    assert app.sql("SELECT COUNT(*) FROM requests") == [(1,)]


# --- Idempotency -------------------------------------------------------------------------

def test_same_key_from_different_staff_makes_separate_requests(app):
    first = app.call(CW, "create_request", **VALID)
    other = app.call("hh-caseworker", "create_request", **{
        **VALID, "participant_id": "hh-p-001", "fund_id": "hh-rent"})
    assert other["replayed"] is False
    assert other["request"]["id"] != first["request"]["id"]
    assert app.sql("SELECT COUNT(*) FROM requests") == [(2,)]


@pytest.mark.parametrize("change", [
    {"participant_id": "cb-p-002"}, {"fund_id": "cb-utilities"}, {"purpose": "Other"},
    {"amount": "300.01"},
])
def test_idempotency_conflict_for_each_changed_field(app, change):
    app.call(CW, "create_request", **VALID)
    before = app.snapshot()
    assert app.error(CW, "create_request", **{**VALID, **change}) == "IDEMPOTENCY_CONFLICT"
    assert app.snapshot() == before


def test_replay_after_the_request_moved_on_returns_its_current_state(app):
    request_id = app.call(CW, "create_request", **VALID)["request"]["id"]
    app.call(PM, "approve_request", request_id=request_id)
    app.call(FIN, "record_payment", request_id=request_id)
    before = app.snapshot()
    replay = app.call(CW, "create_request", **VALID)
    assert replay["replayed"] is True
    assert replay["request"]["id"] == request_id
    assert replay["request"]["status"] == "paid"
    assert app.snapshot() == before


def test_reject_retry_keeps_the_first_reason(app):
    request_id = app.new_request()
    app.call(PM, "reject_request", request_id=request_id, reason="Duplicate")
    again = app.call(PM, "reject_request", request_id=request_id, reason="Something else")
    assert again["changed"] is False
    assert again["request"]["decision_reason"] == "Duplicate"


def test_reject_without_a_reason(app):
    request_id = app.new_request()
    assert app.call(PM, "reject_request", request_id=request_id)["request"]["decision_reason"] is None


# --- Funding arithmetic ------------------------------------------------------------------

def test_paid_money_still_counts_against_the_allocation(app):
    """R5: paying must not free funding. cb-utilities has 2,500."""
    first = app.new_request("2000.00", fund_id="cb-utilities")
    app.call(PM, "approve_request", request_id=first)
    app.call(FIN, "record_payment", request_id=first)
    assert money(app.fund(FIN, "cb-utilities")) == (0, 200_000, 50_000)
    assert app.error(PM, "approve_request",
                     request_id=app.new_request("500.01", fund_id="cb-utilities")) == "INSUFFICIENT_FUNDS"
    exact = app.new_request("500.00", fund_id="cb-utilities")
    assert money(app.call(PM, "approve_request", request_id=exact)["fund"]) == (50_000, 200_000, 0)
    assert money(app.call(FIN, "record_payment", request_id=exact)["fund"]) == (0, 250_000, 0)


def test_rejecting_one_request_lets_another_use_the_fund(app):
    first = app.new_request("2000.00", fund_id="cb-utilities")
    second = app.new_request("2000.00", fund_id="cb-utilities")
    app.call(PM, "reject_request", request_id=first)
    assert money(app.call(PM, "approve_request", request_id=second)["fund"]) == (200_000, 0, 50_000)


def test_insufficient_funds_says_how_much_is_available(app):
    request_id = app.new_request("2500.01", fund_id="cb-utilities")
    with pytest.raises(InsufficientFunds) as caught:
        app.call(PM, "approve_request", request_id=request_id)
    assert caught.value.details == {"requested": "2500.01", "available": "2500.00"}


def test_largest_amount_is_stored_exactly_and_cannot_be_approved(app):
    created = app.call(CW, "create_request", **{**VALID, "amount": "999999999.99"})
    assert created["request"]["amount_cents"] == 99_999_999_999
    assert created["request"]["amount"] == "999999999.99"
    before = app.snapshot()
    assert app.error(PM, "approve_request", request_id=created["request"]["id"]) == "INSUFFICIENT_FUNDS"
    assert app.snapshot() == before


def test_funds_are_independent(app):
    """Reserving from one fund or nonprofit leaves every other fund untouched."""
    app.call(PM, "approve_request", request_id=app.new_request("100.00", fund_id="cb-rent"))
    assert money(app.fund(PM, "cb-rent")) == (10_000, 0, 990_000)
    assert money(app.fund(PM, "cb-utilities")) == (0, 0, 250_000)
    assert money(app.fund(PM, "cb-transport")) == (0, 0, 300_000)
    assert money(app.fund("hh-manager", "hh-rent")) == (0, 0, 750_000)


def test_summary_follows_the_lifecycle(app):
    def view():
        fund = app.fund(FIN, "cb-rent")
        return fund["request_counts"], fund["pending_cents"], money(fund)

    zero = {"pending": 0, "approved": 0, "rejected": 0, "paid": 0}
    assert view() == (zero, 0, (0, 0, 1_000_000))
    first, second = app.new_request("100.00"), app.new_request("40.00")
    assert view() == ({**zero, "pending": 2}, 14_000, (0, 0, 1_000_000))
    app.call(PM, "approve_request", request_id=first)
    assert view() == ({**zero, "pending": 1, "approved": 1}, 4_000, (10_000, 0, 990_000))
    app.call(PM, "reject_request", request_id=second)
    assert view() == ({**zero, "approved": 1, "rejected": 1}, 0, (10_000, 0, 990_000))
    app.call(FIN, "record_payment", request_id=first)
    assert view() == ({**zero, "rejected": 1, "paid": 1}, 0, (0, 10_000, 990_000))
    totals = app.call(FIN, "get_funding_summary")["totals"]
    assert (totals["allocation_cents"], totals["paid_cents"], totals["available_cents"]) == (
        1_550_000, 10_000, 1_540_000)


def test_summary_for_an_unknown_fund(app):
    assert app.error(FIN, "get_funding_summary", fund_id="no-such-fund") == "NOT_FOUND"


# --- Reads -------------------------------------------------------------------------------

def test_participant_search(app):
    names = lambda query: [p["full_name"] for p in app.call(CW, "list_participants", query=query)["participants"]]
    assert names("ALEX") == ["Alex Rivera"]
    assert names("a") == ["Alex Rivera", "Jordan Lee", "Sam Patel"]
    assert names("nobody") == []
    assert names("%") == [] and names("_") == []  # no SQL wildcards
    assert len(names("")) == 3
    assert len(app.call(CW, "list_participants", query=None)["participants"]) == 3


def test_request_filters_and_limit(app):
    ids = [
        app.new_request("10.00", fund_id="cb-rent", participant_id="cb-p-001"),
        app.new_request("20.00", fund_id="cb-rent", participant_id="cb-p-002"),
        app.new_request("30.00", fund_id="cb-utilities", participant_id="cb-p-001"),
        app.new_request("40.00", fund_id="cb-transport", participant_id="cb-p-003"),
    ]
    app.call(PM, "approve_request", request_id=ids[0])
    app.call(PM, "reject_request", request_id=ids[1])
    app.call(PM, "approve_request", request_id=ids[2])
    app.call(FIN, "record_payment", request_id=ids[2])
    listed = lambda **filters: [r["id"] for r in app.call(FIN, "list_requests", **filters)["requests"]]
    assert listed() == ids[::-1]
    assert listed(limit=2) == [ids[3], ids[2]]
    assert listed(status="pending") == [ids[3]]
    assert listed(status="approved") == [ids[0]]
    assert listed(status="rejected") == [ids[1]]
    assert listed(status="paid") == [ids[2]]
    assert listed(participant_id="cb-p-001") == [ids[2], ids[0]]
    assert listed(fund_id="cb-rent", participant_id="cb-p-001") == [ids[0]]
    assert listed(fund_id="cb-rent", status="paid") == []
    assert listed(fund_id="no-such-fund") == []
    assert listed(status=None, fund_id=None) == ids[::-1]


def test_who_and_when_are_recorded(app):
    request_id = app.new_request()
    pending = app.call(CW, "get_request", request_id=request_id)["request"]
    assert (pending["created_by"], pending["decided_by"], pending["decided_at"], pending["paid_at"]) == (
        CW, None, None, None)
    app.call(PM, "approve_request", request_id=request_id)
    paid = app.call(FIN, "record_payment", request_id=request_id)
    request, payment = paid["request"], paid["payment"]
    assert (request["decided_by"], payment["recorded_by"]) == (PM, FIN)
    assert request["paid_at"] == payment["recorded_at"]
    for stamp in (request["created_at"], request["decided_at"], request["paid_at"]):
        assert datetime.fromisoformat(stamp).utcoffset() is not None
    assert payment["request_id"] == request_id and payment["amount_cents"] == 30_000


# --- Atomicity ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool, staff", [("approve_request", PM), ("record_payment", FIN)])
def test_failure_in_the_middle_of_a_write_rolls_everything_back(app, monkeypatch, tool, staff):
    """R14: the fund update has already run when the clock fails; none of it may survive."""
    request_id = app.new_request()
    if tool == "record_payment":
        app.call(PM, "approve_request", request_id=request_id)
    before = app.snapshot()

    def broken_clock():
        raise RuntimeError("clock failed")

    monkeypatch.setattr(service, "_now", broken_clock)
    with pytest.raises(RuntimeError):
        app.call(staff, tool, request_id=request_id)
    assert app.snapshot() == before
    monkeypatch.undo()
    assert app.call(staff, tool, request_id=request_id)["changed"] is True


# --- Database constraints ----------------------------------------------------------------

@pytest.mark.parametrize("statement", [
    "INSERT INTO payments VALUES ('pay_2', '{rid}', 'cb', 'cb-rent', 30000, 'cb-finance', 'now')",
    "UPDATE requests SET amount_cents = 0 WHERE id = '{rid}'",
    "UPDATE requests SET status = 'cancelled' WHERE id = '{rid}'",
    "UPDATE funds SET committed_cents = -1 WHERE id = 'cb-rent'",
    "UPDATE funds SET paid_cents = allocation_cents + 1 WHERE id = 'cb-rent'",
    "UPDATE staff SET role = 'admin' WHERE id = 'cb-manager'",
    "INSERT INTO requests (id, nonprofit_id, participant_id, fund_id, purpose, amount_cents,"
    " idempotency_key, created_by, created_at)"
    " VALUES ('r2', 'cb', 'cb-p-001', 'cb-rent', 'x', 100, 'paid-key', 'cb-caseworker', 'now')",
    "INSERT INTO requests (id, nonprofit_id, participant_id, fund_id, purpose, amount_cents,"
    " idempotency_key, created_by, created_at)"
    " VALUES ('r3', 'cb', 'cb-p-001', 'cb-rent', 'x', 100, 'k9', 'nobody', 'now')",
])
def test_database_refuses_invalid_states(app, statement):
    """Defence in depth: these would be bugs in the service, and the schema stops them anyway."""
    request_id = app.new_request(key="paid-key")
    app.call(PM, "approve_request", request_id=request_id)
    app.call(FIN, "record_payment", request_id=request_id)
    conn = sqlite3.connect(app.path)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement.format(rid=request_id))
    finally:
        conn.close()
