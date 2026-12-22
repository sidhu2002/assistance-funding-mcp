import json
import sqlite3

import pytest

from assistance_mcp.errors import AppError
from assistance_mcp.reset import reset
from assistance_mcp.tools import execute

TABLES = ("nonprofits", "staff", "participants", "funds", "requests", "payments")


class App:
    """Calls tools in-process through the same entry point the MCP server uses."""

    def __init__(self, path):
        self.path = path

    def call(self, staff_id, tool, /, **arguments):
        return execute(self.path, staff_id, tool, arguments)

    def error(self, staff_id, tool, /, **arguments) -> str:
        with pytest.raises(AppError) as caught:
            self.call(staff_id, tool, **arguments)
        json.loads(caught.value.to_json())
        return caught.value.code

    def snapshot(self) -> dict:
        conn = sqlite3.connect(self.path)
        try:
            return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}
        finally:
            conn.close()

    def sql(self, statement, args=()):
        conn = sqlite3.connect(self.path)
        try:
            rows = conn.execute(statement, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def fund(self, staff_id, fund_id) -> dict:
        return self.call(staff_id, "get_funding_summary", fund_id=fund_id)["funds"][0]

    def new_request(self, amount="300.00", fund_id="cb-rent", key=None, staff_id="cb-caseworker",
                    participant_id="cb-p-001") -> str:
        self._counter = getattr(self, "_counter", 0) + 1
        result = self.call(
            staff_id, "create_request", participant_id=participant_id, fund_id=fund_id,
            purpose="Rent arrears", amount=amount, idempotency_key=key or f"key-{self._counter}",
        )
        return result["request"]["id"]


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "test.db"
    reset(path)
    return App(path)
