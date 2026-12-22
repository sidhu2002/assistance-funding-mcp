"""R8, R9: competing approvals and payments cannot overspend or double-count."""

import json
import os
import subprocess
import sys
import threading
import time

from assistance_mcp.errors import AppError

PM, FIN = "cb-manager", "cb-finance"


def run_together(app, calls):
    """Run every (staff, tool, arguments) call from its own thread and connection at once."""
    barrier = threading.Barrier(len(calls))
    outcomes = [None] * len(calls)

    def worker(index, staff, tool, arguments):
        barrier.wait()
        try:
            outcomes[index] = ("ok", app.call(staff, tool, **arguments))
        except AppError as exc:
            outcomes[index] = (exc.code, None)
        except Exception as exc:  # surfaced by the assertions below
            outcomes[index] = (f"crash: {exc!r}", None)

    threads = [threading.Thread(target=worker, args=(i, *call)) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return outcomes


def small_fund(app, cents=100_000):
    app.sql("INSERT INTO funds (id, nonprofit_id, name, allocation_cents) VALUES ('cb-small', 'cb', 'Small', ?)",
            (cents,))


def test_competing_approvals_cannot_overspend(app):
    """A14: 8 requests of $300 against $1,000. Exactly 3 fit."""
    small_fund(app)
    ids = [app.new_request("300.00", fund_id="cb-small") for _ in range(8)]
    outcomes = run_together(app, [(PM, "approve_request", {"request_id": i}) for i in ids])
    codes = sorted(code for code, _ in outcomes)
    assert codes == ["INSUFFICIENT_FUNDS"] * 5 + ["ok"] * 3
    fund = app.fund(PM, "cb-small")
    assert (fund["committed_cents"], fund["available_cents"]) == (90_000, 10_000)
    assert fund["request_counts"] == {"pending": 5, "approved": 3, "rejected": 0, "paid": 0}


def test_competing_approvals_of_one_request_reserve_once(app):
    """A15."""
    request_id = app.new_request("300.00")
    outcomes = run_together(app, [(PM, "approve_request", {"request_id": request_id})] * 8)
    assert [code for code, _ in outcomes] == ["ok"] * 8
    assert sum(result["changed"] for _, result in outcomes) == 1
    assert app.fund(PM, "cb-rent")["committed_cents"] == 30_000


def test_competing_payments_pay_once(app):
    request_id = app.new_request("300.00")
    app.call(PM, "approve_request", request_id=request_id)
    outcomes = run_together(app, [(FIN, "record_payment", {"request_id": request_id})] * 8)
    assert [code for code, _ in outcomes] == ["ok"] * 8
    assert sum(result["changed"] for _, result in outcomes) == 1
    fund = app.fund(FIN, "cb-rent")
    assert (fund["committed_cents"], fund["paid_cents"]) == (0, 30_000)
    assert app.sql("SELECT COUNT(*) FROM payments") == [(1,)]


def test_approve_and_reject_race_has_one_winner(app):
    small_fund(app)
    request_id = app.new_request("300.00", fund_id="cb-small")
    outcomes = run_together(app, [
        (PM, "approve_request", {"request_id": request_id}),
        (PM, "reject_request", {"request_id": request_id}),
    ] * 4)
    status = app.call(PM, "get_request", request_id=request_id)["request"]["status"]
    committed = app.fund(PM, "cb-small")["committed_cents"]
    assert (status, committed) in {("approved", 30_000), ("rejected", 0)}
    assert all(code in ("ok", "INVALID_TRANSITION") for code, _ in outcomes)


def test_concurrent_creates_with_one_key_make_one_request(app):
    args = dict(participant_id="cb-p-001", fund_id="cb-rent", purpose="Rent", amount="300.00",
                idempotency_key="same")
    outcomes = run_together(app, [("cb-caseworker", "create_request", args)] * 8)
    assert [code for code, _ in outcomes] == ["ok"] * 8
    assert len({result["request"]["id"] for _, result in outcomes}) == 1
    assert app.sql("SELECT COUNT(*) FROM requests") == [(1,)]


WORKER = """
import sys, time
from assistance_mcp.errors import AppError
from assistance_mcp.tools import execute
path, request_id, start_at = sys.argv[1], sys.argv[2], float(sys.argv[3])
time.sleep(max(0.0, start_at - time.time()))
try:
    execute(path, "cb-manager", "approve_request", {"request_id": request_id})
    print("ok")
except AppError as exc:
    print(exc.code)
"""


def test_competing_approvals_from_separate_processes(app):
    """Same as A14 but with one OS process per approval, as when several clients run servers."""
    small_fund(app)
    ids = [app.new_request("300.00", fund_id="cb-small") for _ in range(6)]
    start_at = time.time() + 3
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    processes = [
        subprocess.Popen([sys.executable, "-c", WORKER, str(app.path), request_id, str(start_at)],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        for request_id in ids
    ]
    results = [process.communicate(timeout=60) for process in processes]
    codes = sorted(out.strip() for out, _ in results)
    assert codes == ["INSUFFICIENT_FUNDS"] * 3 + ["ok"] * 3, json.dumps(results)
    assert app.fund(PM, "cb-small")["committed_cents"] == 90_000


def test_unrelated_work_is_not_blocked_or_refused(app):
    """Approvals on different funds and nonprofits at once all succeed."""
    calls = []
    for staff, manager, participant, fund in [
        ("cb-caseworker", "cb-manager", "cb-p-001", "cb-rent"),
        ("cb-caseworker", "cb-manager", "cb-p-002", "cb-utilities"),
        ("cb-caseworker", "cb-manager", "cb-p-003", "cb-transport"),
        ("hh-caseworker", "hh-manager", "hh-p-001", "hh-rent"),
        ("hh-caseworker", "hh-manager", "hh-p-002", "hh-transport"),
    ]:
        request_id = app.new_request("100.00", fund_id=fund, staff_id=staff, participant_id=participant)
        calls.append((manager, "approve_request", {"request_id": request_id}))
    outcomes = run_together(app, calls)
    assert [code for code, _ in outcomes] == ["ok"] * 5
    assert app.sql("SELECT id, committed_cents FROM funds ORDER BY id") == [
        ("cb-rent", 10_000), ("cb-transport", 10_000), ("cb-utilities", 10_000),
        ("hh-rent", 10_000), ("hh-transport", 10_000)]


def test_concurrent_creates_with_different_keys_all_succeed(app):
    calls = [("cb-caseworker", "create_request", dict(
        participant_id="cb-p-001", fund_id="cb-rent", purpose="Rent", amount="1.00",
        idempotency_key=f"key-{n}")) for n in range(8)]
    outcomes = run_together(app, calls)
    assert [code for code, _ in outcomes] == ["ok"] * 8
    assert len({result["request"]["id"] for _, result in outcomes}) == 8
    assert not any(result["replayed"] for _, result in outcomes)


def test_concurrent_payments_of_different_requests_add_up(app):
    ids = [app.new_request("125.25") for _ in range(8)]
    for request_id in ids:
        app.call(PM, "approve_request", request_id=request_id)
    outcomes = run_together(app, [(FIN, "record_payment", {"request_id": i}) for i in ids])
    assert [code for code, _ in outcomes] == ["ok"] * 8
    fund = app.fund(FIN, "cb-rent")
    assert (fund["committed_cents"], fund["paid_cents"], fund["available_cents"]) == (
        0, 100_200, 1_000_000 - 100_200)
    assert app.sql("SELECT COUNT(*) FROM payments") == [(8,)]


def test_mixed_load_keeps_the_books_consistent(app):
    """Approvals, rejections and payments interleaved on one small fund: whatever order they
    land in, the fund counters equal the sums over its requests and never exceed the allocation."""
    small_fund(app, 50_000)
    ids = [app.new_request("120.00", fund_id="cb-small") for _ in range(8)]
    calls = [(PM, "approve_request", {"request_id": i}) for i in ids]
    calls += [(PM, "reject_request", {"request_id": i}) for i in ids[:3]]
    calls += [(FIN, "record_payment", {"request_id": i}) for i in ids]
    outcomes = run_together(app, calls)
    allowed = {"ok", "INSUFFICIENT_FUNDS", "INVALID_TRANSITION"}
    assert {code for code, _ in outcomes} <= allowed
    committed, paid = app.sql(
        """SELECT COALESCE(SUM(CASE WHEN status = 'approved' THEN amount_cents END), 0),
                  COALESCE(SUM(CASE WHEN status = 'paid' THEN amount_cents END), 0)
           FROM requests WHERE fund_id = 'cb-small'""")[0]
    fund = app.fund(PM, "cb-small")
    assert (fund["committed_cents"], fund["paid_cents"]) == (committed, paid)
    assert committed + paid <= 50_000
    assert app.sql("SELECT COUNT(*), COALESCE(SUM(amount_cents), 0) FROM payments") == [(paid // 12_000, paid)]
