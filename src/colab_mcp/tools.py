# SPDX-License-Identifier: Apache-2.0
"""Client-facing tools. Keep these schemas independent of browser timing."""

from jsonschema import Draft202012Validator
from mcp_types import Tool, ToolAnnotations

OPEN = "open_colab_browser_connection"
STATUS = "colab_status"
CLOSE = "disconnect_colab"
CELL_STATUS = "cell_status"
SESSION = {
    "type": "string",
    "pattern": r"^[A-Za-z0-9_-]{1,48}(?![\s\S])",
    "description": "Notebook connection name. Defaults to default.",
}
INDEX = {"type": "integer", "minimum": -1, "description": "Position, or -1 to append."}
CELL_ID = {
    "type": "string",
    "minLength": 1,
    "description": "Colab cell ID, not an index.",
}
TEXT = {"type": "string"}
DEFAULT_CALL_TIMEOUT = 240
MAX_CALL_TIMEOUT = 86400
TIMEOUT = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_CALL_TIMEOUT,
    "description": "By ID, wait this many seconds before returning progress (default 50). "
    "Legacy runs by index use the server timeout by default and cannot report progress.",
}


def tool(name, description, properties=None, required=()):
    read_only = name in (STATUS, CELL_STATUS, "get_cells")
    return Tool(
        name=name,
        description=description,
        annotations=ToolAnnotations(
            read_only_hint=read_only,
            destructive_hint=not read_only
            and name not in (OPEN, "add_code_cell", "add_text_cell"),
        ),
        input_schema={
            "type": "object",
            "properties": {"session": SESSION, **(properties or {})},
            "required": list(required),
            "additionalProperties": False,
        },
    )


TOOLS = {
    item.name: item
    for item in (
        tool(
            OPEN,
            "Start Colab pairing. A new session opens a normal notebook by default. "
            "Reuse the session for status checks. Ask the user to click Connect, "
            "then call colab_status. Use a fresh session for a different notebook.",
            {
                "mode": {
                    "type": "string",
                    "enum": ["new", "scratchpad"],
                    "description": "new requests a normal Colab notebook. scratchpad is temporary. Omit with notebook_url.",
                },
                "notebook_url": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Existing HTTPS Colab /drive/ or /github/ URL without a pairing fragment. Omit mode.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 120,
                    "description": "Optional seconds to wait for user pairing. Default 0. A pending session remains open.",
                },
            },
        ),
        tool(
            STATUS,
            "Check readiness, sessions and the tools reported by the selected Colab tab.",
        ),
        tool(CLOSE, "Close a local bridge. The Colab runtime may keep running."),
        tool(
            "get_cells",
            "Read notebook cells and their IDs if available. "
            "Give a range to read part of a large notebook.",
            {
                "cellIndexStart": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "First cell to return, counting from 0.",
                },
                "cellIndexEnd": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Last cell to return, included. Defaults to the last cell.",
                },
            },
        ),
        tool(
            "add_code_cell",
            "Insert a code cell without running it. Default position is the end.",
            {"code": TEXT, "cellIndex": INDEX, "language": TEXT},
            ["code"],
        ),
        tool(
            "add_text_cell",
            "Insert Markdown without running code. Default position is the end.",
            {"content": TEXT, "cellIndex": INDEX},
            ["content"],
        ),
        tool(
            "update_cell",
            "Replace the full contents of a cell by ID.",
            {"cellId": CELL_ID, "content": TEXT},
            ["cellId", "content"],
        ),
        tool(
            "run_code_cell",
            "Execute a code cell by ID. For running or queued, follow the same cellId "
            "with cell_status. Do not run the cell again to check progress.",
            {"cellId": CELL_ID, "timeout": TIMEOUT},
            ["cellId"],
        ),
        tool(
            "execute_cell",
            "Execute a cell by ID or, on legacy frontends, by zero-based index. Supply exactly one. "
            "For running or queued, follow the same cellId with cell_status.",
            {
                "cellId": CELL_ID,
                "cellIndex": {"type": "integer", "minimum": 0},
                "timeout": TIMEOUT,
            },
        ),
        tool(
            CELL_STATUS,
            "Check one cell without running it. Returns its state (queued, running, finished, "
            "error, rejected, not_run or unknown) and available output. For rejected, "
            "check the Colab tab before retrying.",
            {
                "cellId": CELL_ID,
                "wait_seconds": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 1800,
                    "description": "Seconds to wait for a run started here (default 0). "
                    "Allow up to 5 more seconds to read output. Use 50 or less for a 60-second client timeout.",
                },
            },
            ["cellId"],
        ),
        tool(
            "delete_cell",
            "Delete one notebook cell by ID.",
            {"cellId": CELL_ID},
            ["cellId"],
        ),
        tool(
            "move_cell",
            "Move a notebook cell to a new position.",
            {"cellId": CELL_ID, "cellIndex": INDEX},
            ["cellId", "cellIndex"],
        ),
    )
}

VALIDATORS = {name: Draft202012Validator(t.input_schema) for name, t in TOOLS.items()}


def argument_error(name, args):
    """Explain the schema rule without reflecting code or URLs in errors."""
    problem = next(VALIDATORS[name].iter_errors(args), None)
    if problem:
        key = next(iter(problem.path), "arguments")
        rule = problem.validator
        if rule == "required":
            return problem.message
        if rule == "additionalProperties":
            return "Unexpected argument. Allowed: " + ", ".join(
                problem.schema["properties"]
            )
        if rule == "pattern":
            return "Invalid session. Use 1–48 letters (A–Z, a–z), digits, _ or -."
        return f"Invalid {key}. Expected {rule} {problem.validator_value}."
    if name == "execute_cell" and ("cellId" in args) == ("cellIndex" in args):
        return "Supply exactly one cellId or cellIndex."
    if name == "get_cells" and args.get("cellIndexStart", 0) > args.get(
        "cellIndexEnd", float("inf")
    ):
        return "cellIndexStart must not be greater than cellIndexEnd."
    return None
