"""R1 to R6, R9, R15: state transitions, funding calculations and retries."""

import pytest

CW, PM, FIN = "cb-caseworker", "cb-manager", "cb-finance"


def money(fund):
    return fund["committed_cents"], fund["paid_cents"], fund["available_cents"]


def test_brief_example_create_approve_pay(app):
    """A1, A2, A3: the worked example from the business case."""
    request_id = app.new_request("300.00")
    assert app.call(CW, "get_request", request_id=request_id)["request"]["status"] == "pending"
    assert money(app.fund(CW, "cb-rent")) == (0, 0, 1_000_000)

    approved = app.call(PM, "approve_request", request_id=request_id)
    assert approved["changed"] is True
    assert approved["request"]["status"] == "approved"
    assert approved["request"]["decided_by"] == PM
    assert money(approved["fund"]) == (30_000, 0, 970_000)

    paid = app.call(FIN, "record_payment", request_id=request_id)
    assert paid["changed"] is True
    assert paid["request"]["status"] == "paid"
    assert paid["payment"]["amount"] == "300.00"
    assert paid["payment"]["recorded_by"] == FIN
    assert money(paid["fund"]) == (0, 30_000, 970_000)


def test_repeated_approval_reserves_once(app):
    """A4."""
    request_id = app.new_request("300.00")
    app.call(PM, "approve_request", request_id=request_id)
    before = app.snapshot()
    again = app.call(PM, "approve_request", request_id=request_id)
    assert again["changed"] is False
    assert again["fund"]["committed_cents"] == 30_000
    assert app.snapshot() == before


def test_payment_retry_pays_once(app):
    """A5."""
    request_id = app.new_request("300.00")
    app.call(PM, "approve_request", request_id=request_id)
    first = app.call(FIN, "record_payment", request_id=request_id)
    before = app.snapshot()
    again = app.call(FIN, "record_payment", request_id=request_id)
    assert again["changed"] is False
    assert again["payment"] == first["payment"]
    assert money(again["fund"]) == (0, 30_000, 970_000)
    assert app.snapshot() == before
    assert app.sql("SELECT COUNT(*) FROM payments") == [(1,)]


def test_insufficient_funding(app):
    """A6: cb-utilities has 2,500. Reserve 2,000, then 600 does not fit."""
    first = app.new_request("2000.00", fund_id="cb-utilities")
    second = app.new_request("600.00", fund_id="cb-utilities")
    app.call(PM, "approve_request", request_id=first)
    before = app.snapshot()
    assert app.error(PM, "approve_request", request_id=second) == "INSUFFICIENT_FUNDS"
    assert app.snapshot() == before
    assert app.call(PM, "get_request", request_id=second)["request"]["status"] == "pending"


def test_exact_available_amount_is_approved(app):
    request_id = app.new_request("2500.00", fund_id="cb-utilities")
    result = app.call(PM, "approve_request", request_id=request_id)
    assert money(result["fund"]) == (250_000, 0, 0)
    one_cent = app.new_request("0.01", fund_id="cb-utilities")
    assert app.error(PM, "approve_request", request_id=one_cent) == "INSUFFICIENT_FUNDS"


def test_pending_requests_do_not_reserve(app):
    """R1: pending total may exceed available; the summary reports it separately."""
    app.new_request("2000.00", fund_id="cb-utilities")
    app.new_request("2000.00", fund_id="cb-utilities")
    fund = app.fund(CW, "cb-utilities")
    assert money(fund) == (0, 0, 250_000)
    assert fund["pending_cents"] == 400_000
    assert fund["request_counts"] == {"pending": 2, "approved": 0, "rejected": 0, "paid": 0}


def test_reject_leaves_funding_unchanged_and_is_final(app):
    """A7."""
    request_id = app.new_request("300.00")
    funds_before = app.snapshot()["funds"]
    rejected = app.call(PM, "reject_request", request_id=request_id, reason="Duplicate")
    assert rejected["request"]["status"] == "rejected"
    assert rejected["request"]["decision_reason"] == "Duplicate"
    assert app.snapshot()["funds"] == funds_before
    assert app.call(PM, "reject_request", request_id=request_id)["changed"] is False
    assert app.error(PM, "approve_request", request_id=request_id) == "INVALID_TRANSITION"
    assert app.error(FIN, "record_payment", request_id=request_id) == "INVALID_TRANSITION"
    assert app.snapshot()["funds"] == funds_before


@pytest.mark.parametrize("setup, action, staff", [
    ([], "record_payment", FIN),                                   # pending -> paid
    (["approve_request"], "reject_request", PM),                   # approved -> rejected
    (["approve_request", "record_payment"], "approve_request", PM),  # paid -> approved
    (["approve_request", "record_payment"], "reject_request", PM),   # paid -> rejected
])
def test_disallowed_transitions(app, setup, action, staff):
    """A8, R6."""
    request_id = app.new_request("300.00")
    for step in setup:
        app.call(PM if step != "record_payment" else FIN, step, request_id=request_id)
    before = app.snapshot()
    assert app.error(staff, action, request_id=request_id) == "INVALID_TRANSITION"
    assert app.snapshot() == before


def test_create_is_idempotent_per_key(app):
    """A13."""
    args = dict(participant_id="cb-p-001", fund_id="cb-rent", purpose="Rent", amount="300.00",
                idempotency_key="abc")
    first = app.call(CW, "create_request", **args)
    second = app.call(CW, "create_request", **args)
    assert first["replayed"] is False and second["replayed"] is True
    assert second["request"]["id"] == first["request"]["id"]
    assert app.sql("SELECT COUNT(*) FROM requests") == [(1,)]
    # "300" and "300.00" are the same amount, so this is still a replay.
    assert app.call(CW, "create_request", **{**args, "amount": "300"})["replayed"] is True
    assert app.error(CW, "create_request", **{**args, "amount": "301.00"}) == "IDEMPOTENCY_CONFLICT"
    assert app.sql("SELECT COUNT(*) FROM requests") == [(1,)]


def test_cent_arithmetic_through_the_fund(app):
    """A16."""
    for amount in ("0.10", "0.20"):
        app.call(PM, "approve_request", request_id=app.new_request(amount))
    assert app.fund(PM, "cb-rent")["committed_cents"] == 30


def test_fund_counters_match_request_sums(app):
    """The stored counters must equal what the requests add up to."""
    ids = [app.new_request(a) for a in ("100.00", "250.25", "75.50", "10.00")]
    for request_id in ids[:3]:
        app.call(PM, "approve_request", request_id=request_id)
    app.call(FIN, "record_payment", request_id=ids[0])
    app.call(PM, "reject_request", request_id=ids[3])
    committed, paid = app.sql(
        """SELECT SUM(CASE WHEN status = 'approved' THEN amount_cents ELSE 0 END),
                  SUM(CASE WHEN status = 'paid' THEN amount_cents ELSE 0 END)
           FROM requests WHERE fund_id = 'cb-rent'"""
    )[0]
    fund = app.fund(CW, "cb-rent")
    assert (fund["committed_cents"], fund["paid_cents"]) == (committed, paid) == (32_575, 10_000)
    assert fund["available_cents"] == 1_000_000 - 32_575 - 10_000


def test_lookup_and_listing(app):
    """R15."""
    assert [p["id"] for p in app.call(CW, "list_participants")["participants"]] == [
        "cb-p-001", "cb-p-002", "cb-p-003"]
    assert [p["full_name"] for p in app.call(CW, "list_participants", query="lee")["participants"]] == [
        "Jordan Lee"]
    assert {f["id"] for f in app.call(FIN, "list_funds")["funds"]} == {"cb-rent", "cb-utilities", "cb-transport"}
    first, second = app.new_request("10.00"), app.new_request("20.00", fund_id="cb-utilities")
    app.call(PM, "approve_request", request_id=first)
    listed = app.call(FIN, "list_requests")["requests"]
    assert [r["id"] for r in listed] == [second, first]
    assert [r["id"] for r in app.call(FIN, "list_requests", status="approved")["requests"]] == [first]
    assert [r["id"] for r in app.call(FIN, "list_requests", fund_id="cb-utilities")["requests"]] == [second]
    totals = app.call(FIN, "get_funding_summary")["totals"]
    assert totals["allocation"] == "15500.00" and totals["available"] == "15490.00"
