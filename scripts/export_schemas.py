"""Write docs/TOOL_SCHEMAS.md from the tool registry: python scripts/export_schemas.py

The file is the spec's schema appendix. A test fails if it is out of date.
"""

import json
from pathlib import Path

from assistance_mcp.tools import TOOLS

TARGET = Path(__file__).resolve().parent.parent / "docs" / "TOOL_SCHEMAS.md"


def render() -> str:
    parts = [
        "# Tool schemas (appendix to SPEC section 4)",
        "",
        "Generated from `src/assistance_mcp/tools.py` and `schemas.py` by "
        "`python scripts/export_schemas.py`. These are the descriptions and JSON schemas the "
        "server publishes through `tools/list`. Do not edit by hand.",
    ]
    for spec in TOOLS.values():
        role = spec.role or "any authenticated staff member"
        parts += [
            "",
            f"## `{spec.name}`",
            "",
            f"**Role:** {role}. **Read-only:** {'yes' if spec.read_only else 'no'}.",
            "",
            spec.description,
            "",
            "Input schema:",
            "",
            "```json",
            json.dumps(spec.input_model.model_json_schema(), indent=2),
            "```",
            "",
            "Output schema:",
            "",
            "```json",
            json.dumps(spec.output_model.model_json_schema(), indent=2),
            "```",
        ]
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {TARGET}")
