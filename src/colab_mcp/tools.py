# SPDX-License-Identifier: Apache-2.0
"""Client-facing tools. Keep these schemas independent of browser timing."""

from mcp_types import Tool

OPEN = "open_colab_browser_connection"
STATUS = "colab_status"
CLOSE = "disconnect_colab"
SESSION = {
    "type": "string",
    "pattern": "^[A-Za-z0-9_-]{1,48}$",
    "description": "Notebook connection name. Defaults to default.",
}
INDEX = {"type": "integer", "minimum": -1, "description": "Position, or -1 to append."}
CELL_ID = {
    "type": "string",
    "minLength": 1,
    "description": "Colab cell ID, not an index.",
}
TEXT = {"type": "string"}


def tool(name, description, properties=None, required=()):
    return Tool(
        name=name,
        description=description,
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
            "Open Google Colab locally. Ask the user to click Connect. "
            "Use a different session name for each concurrent notebook.",
            {
                "notebook_url": {
                    "type": "string",
                    "description": "Optional HTTPS Colab Drive or GitHub notebook URL.",
                },
                "wait_seconds": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 120,
                    "description": "How long to wait for pairing (default 15). Zero returns immediately.",
                },
            },
        ),
        tool(
            STATUS,
            "Check readiness, sessions and the tools reported by the selected Colab tab.",
        ),
        tool(CLOSE, "Close a local bridge. The Colab runtime may keep running."),
        tool("get_cells", "Read notebook cells and their IDs if available."),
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
            "Execute an existing code cell by its Colab cell ID.",
            {"cellId": CELL_ID},
            ["cellId"],
        ),
        tool(
            "execute_cell",
            "Execute a cell by ID or, on legacy frontends, by zero-based index. Supply exactly one.",
            {"cellId": CELL_ID, "cellIndex": {"type": "integer", "minimum": 0}},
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
