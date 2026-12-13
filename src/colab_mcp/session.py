# Copyright 2026 Google Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# Modified for Colab MCP Plus in 2026.

"""Stable stdio tools backed by isolated, reconnectable Colab clients."""

import asyncio
import re
import webbrowser
from urllib.parse import parse_qs, urlencode, urlsplit

import mcp_types as types
from mcp import ClientSession, MCPError
from mcp.server.lowlevel.server import Server

from .tools import CLOSE, OPEN, STATUS, TOOLS
from .websocket_server import (
    COLAB,
    COLAB_ALT_DOMAIN,
    SCRATCH_PATH,
    ColabWebSocketServer,
)

MAX_SESSIONS = 8
PAIRING_HELP = (
    "Click Connect in the Colab tab, then call colab_status. "
    "The listener stays open if the wait expires."
)


def notebook_target(url):
    """Rebuild a trusted destination before appending any secret."""
    if not url:
        return COLAB + SCRATCH_PATH
    parsed = urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in (COLAB, COLAB_ALT_DOMAIN) or not parsed.netloc:
        raise ValueError("Use an HTTPS Google Colab notebook URL.")
    path = parsed.path
    if not (
        re.fullmatch(r"/drive/[A-Za-z0-9_-]+", path)
        or re.fullmatch(
            r"/github/[\w.-]+/[\w.-]+/blob/(?:[\w.-]+/)+[\w.-]+\.ipynb", path
        )
    ) or any(part in (".", "..") for part in path.split("/")):
        raise ValueError(
            "Expected a Colab /drive/<id> or /github/.../blob/...ipynb URL."
        )
    account = parse_qs(parsed.query).get("authuser", [""])[0]
    query = "?authuser=" + account if re.fullmatch("[0-9]+", account) else ""
    return origin + path + query


def reply(message, *, error=False, **data):
    return types.CallToolResult(
        content=[types.TextContent(text=message)],
        structured_content={"message": message, **data},
        is_error=error,
    )


async def browser_tools(client):
    tools = {}
    params = None
    for _ in range(32):
        page = await client.list_tools(params=params)
        tools.update({tool.name: tool for tool in page.tools})
        if not page.next_cursor:
            return tools
        params = types.PaginatedRequestParams(cursor=page.next_cursor)
    raise ValueError("Too many pages of Colab tools")


class Notebook:
    def __init__(self, target):
        self.target = target
        self.socket = ColabWebSocketServer(on_connect=self.serve_browser)
        self.client = None
        self.tools = {}
        self.ready = asyncio.Event()
        self.open_lock = asyncio.Lock()
        self.closed = False

    @property
    def connected(self):
        return (
            self.ready.is_set()
            and self.socket.connection_live.is_set()
            and not self.closed
        )

    async def serve_browser(self, reader, writer):
        """This callback and its MCP client belong to the socket, never a UI waiter."""
        changed = asyncio.Event()

        async def on_message(message):
            if isinstance(message, types.ToolListChangedNotification):
                changed.set()

        try:
            async with ClientSession(
                reader, writer, message_handler=on_message
            ) as client:
                async with asyncio.timeout(30):
                    await client.initialize()
                while True:
                    changed.clear()
                    async with asyncio.timeout(20):
                        self.tools = await browser_tools(client)
                    if self.tools:
                        self.client = client
                        self.ready.set()
                        await changed.wait()
                    else:
                        self.ready.clear()
                        await asyncio.sleep(0.5)
        finally:
            self.ready.clear()
            self.client = None
            self.tools = {}

    async def open(self, wait_seconds):
        async with self.open_lock:
            if self.closed:
                return reply("Session was closed. Open a new session.", error=True)
            if not self.connected and not self.socket.connection_live.is_set():
                fragment = urlencode(
                    {
                        "mcpProxyToken": self.socket.token,
                        "mcpProxyPort": self.socket.port,
                    }
                )
                try:
                    opened = await asyncio.to_thread(
                        webbrowser.open_new, self.target + "#" + fragment
                    )
                except (OSError, webbrowser.Error):
                    opened = False
                if not opened:
                    return reply(
                        "Cannot open the browser. Run the server on the browser's computer "
                        "and configure a default browser before retrying.",
                        error=True,
                        result=False,
                    )
        if wait_seconds and not self.connected:
            # Only the event waiter is cancelled on timeout or client cancellation.
            try:
                await asyncio.wait_for(self.ready.wait(), wait_seconds)
            except TimeoutError:
                pass
        if not self.connected:
            return reply(PAIRING_HELP, result=False, connected=False)
        names = sorted(self.tools)
        return reply(
            "Connected to Colab. Browser tools: " + ", ".join(names),
            result=True,
            connected=True,
            tools=names,
        )

    async def close(self):
        self.closed = True
        self.ready.set()  # Release any pending open requests.
        await self.socket.__aexit__(None, None, None)

    async def call(self, name, arguments):
        client = self.client
        if not self.connected or not client:
            return reply(
                "Call open_colab_browser_connection and connect in Colab first.",
                error=True,
            )
        if name in ("execute_cell", "run_code_cell"):
            if ("cellId" in arguments) == ("cellIndex" in arguments):
                return reply("Supply exactly one cellId or cellIndex.", error=True)
            for candidate in dict.fromkeys((name, "run_code_cell", "execute_cell")):
                if candidate not in self.tools:
                    continue
                fields = self.tools[candidate].input_schema.get("properties", {})
                if not fields or arguments.keys() <= fields.keys():
                    name = candidate
                    break
            else:
                return reply(
                    "No matching execution tool. Check colab_status and use the required "
                    "cellId or cellIndex. No code was executed.",
                    error=True,
                )
        if name not in self.tools:
            return reply(f"Colab did not offer {name}. Check colab_status.", error=True)
        schema = self.tools[name].input_schema
        fields = schema.get("properties", {})
        if name in ("add_code_cell", "add_text_cell"):
            if "cellIndex" in fields:
                arguments.setdefault("cellIndex", -1)
            if "language" in fields and name == "add_code_cell":
                arguments.setdefault("language", "python")
        missing = set(schema.get("required", [])) - arguments.keys()
        if missing:
            return reply("Colab requires: " + ", ".join(sorted(missing)), error=True)
        try:
            # Preserve rich content, structured results and tool errors. Never replay a write.
            return await client.call_tool(name, arguments, read_timeout_seconds=240)
        except Exception as exc:
            return reply(
                f"Colab call interrupted ({type(exc).__name__}). "
                "Check the notebook before retrying. The action may have completed.",
                error=True,
            )


class Bridge:
    def __init__(self):
        self.sessions = {}
        self.lock = asyncio.Lock()
        self.server = Server(
            "colab-mcp-plus",
            version="1.1.0",
            instructions="Connect in the local Colab browser before editing or running cells.",
            on_list_tools=self.list_tools,
            on_call_tool=self.call_tool,
            get_tool_input_schema=lambda name: TOOLS[name].input_schema
            if name in TOOLS
            else None,
        )

    async def list_tools(self, ctx, params):
        if params and params.cursor is not None:
            raise MCPError(
                types.ErrorData(code=types.INVALID_PARAMS, message="Invalid cursor")
            )
        return types.ListToolsResult(tools=list(TOOLS.values()))

    async def call_tool(self, ctx, params):
        if params.name not in TOOLS:
            raise MCPError(
                types.ErrorData(code=types.INVALID_PARAMS, message="Unknown tool")
            )
        args = dict(params.arguments or {})
        session = args.pop("session", "default")
        async with self.lock:
            notebook = self.sessions.get(session)
            if params.name == STATUS:
                connected = bool(notebook and notebook.connected)
                names = sorted(notebook.tools) if connected else []
                active = sorted(self.sessions)
                state = "Connected" if connected else "Not connected"
                return reply(
                    f"{session}: {state}. Open sessions: {', '.join(active) or 'none'}. "
                    f"Browser tools: {', '.join(names) or 'none'}.",
                    connected=connected,
                    tools=names,
                    sessions=active,
                )
            if params.name == OPEN:
                try:
                    target = notebook_target(args.get("notebook_url"))
                except ValueError as exc:
                    return reply(str(exc), error=True)
                if not notebook:
                    if len(self.sessions) >= MAX_SESSIONS:
                        return reply(
                            "Close an unused session with disconnect_colab.", error=True
                        )
                    notebook = Notebook(target)
                    await notebook.socket.__aenter__()
                    self.sessions[session] = notebook
                elif args.get("notebook_url") and target != notebook.target:
                    return reply(
                        "Use a new session name or disconnect_colab first.", error=True
                    )
            elif not notebook:
                return reply(
                    "Call open_colab_browser_connection for this session first.",
                    error=True,
                )
            elif params.name == CLOSE:
                del self.sessions[session]
                await notebook.close()
                return reply(
                    "Bridge closed. Colab may still be using runtime resources."
                )
        if params.name == OPEN:
            return await notebook.open(args.get("wait_seconds", 15))
        return await notebook.call(params.name, args)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await asyncio.gather(*(session.close() for session in self.sessions.values()))
        self.sessions.clear()
