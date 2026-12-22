"""R17, R18: the reset command, seed data, and how the server starts."""

import os
import subprocess
import sys

from assistance_mcp.reset import reset


def run_module(module, db_path, staff_id=None, stdin=""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASSISTANCE_")}
    env["ASSISTANCE_DB_PATH"] = str(db_path)
    if staff_id is not None:
        env["ASSISTANCE_STAFF_ID"] = staff_id
    return subprocess.run([sys.executable, "-m", module], env=env, input=stdin,
                          capture_output=True, text=True, timeout=60)


def test_reset_is_repeatable_and_wipes_previous_work(app):
    seeded = app.snapshot()
    request_id = app.new_request()
    app.call("cb-manager", "approve_request", request_id=request_id)
    assert app.snapshot() != seeded
    reset(app.path)
    assert app.snapshot() == seeded
    reset(app.path)
    assert app.snapshot() == seeded


def test_reset_creates_missing_folders(tmp_path):
    path = tmp_path / "new" / "nested" / "assistance.db"
    reset(path)
    assert path.exists()


def test_seed_data_meets_the_brief(app):
    """Two nonprofits, each with participants, funding and one staff member per role."""
    data = app.snapshot()
    assert len(data["nonprofits"]) == 2
    for nonprofit_id, _name in data["nonprofits"]:
        roles = sorted(row[3] for row in data["staff"] if row[1] == nonprofit_id)
        assert roles == ["case_worker", "finance", "program_manager"]
        assert len([row for row in data["participants"] if row[1] == nonprofit_id]) >= 2
        funds = [row for row in data["funds"] if row[1] == nonprofit_id]
        assert len(funds) >= 2
        assert all(allocation > 0 and committed == 0 and paid == 0
                   for _id, _np, _name, allocation, committed, paid in funds)
    cb_funds = {row[2] for row in data["funds"] if row[1] == "cb"}
    assert cb_funds == {"Rent Relief", "Utilities Assistance", "Transportation Assistance"}
    assert data["requests"] == [] and data["payments"] == []


def test_reset_command_line(tmp_path):
    path = tmp_path / "cli.db"
    done = run_module("assistance_mcp.reset", path)
    assert done.returncode == 0
    assert done.stdout == ""
    assert "2 nonprofits, 6 staff, 5 participants, 5 funds" in done.stderr
    assert path.exists()


def test_server_refuses_to_start_without_a_database(tmp_path):
    """Startup is separate from setup: the server never creates the database itself."""
    path = tmp_path / "missing.db"
    done = run_module("assistance_mcp.server", path, staff_id="cb-manager")
    assert done.returncode == 2
    assert done.stdout == ""
    assert "python -m assistance_mcp.reset" in done.stderr
    assert not path.exists()


def test_server_start_does_not_change_the_database(app):
    """Starting and stopping a server (stdin closed at once) leaves the data as it was."""
    before = app.snapshot()
    done = run_module("assistance_mcp.server", app.path, staff_id="cb-manager")
    assert done.stdout == ""
    assert "starting db=" in done.stderr
    assert app.snapshot() == before


def test_schema_appendix_matches_the_code():
    """docs/TOOL_SCHEMAS.md is generated; regenerate it with scripts/export_schemas.py."""
    import importlib.util
    from pathlib import Path

    script = Path(__file__).resolve().parent.parent / "scripts" / "export_schemas.py"
    spec = importlib.util.spec_from_file_location("export_schemas", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TARGET.read_text(encoding="utf-8") == module.render()
