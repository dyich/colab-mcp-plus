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
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import anyio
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
NEW_NOTEBOOK = COLAB + "/notebook#create=true"
SCRATCHPAD = COLAB + SCRATCH_PATH


def notebook_target(url=None, mode=None):
    """Rebuild a trusted destination before appending any secret."""
    if url and mode:
        raise ValueError("Use either notebook_url or mode, not both.")
    if not url:
        return SCRATCHPAD if mode == "scratchpad" else NEW_NOTEBOOK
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


def pairing_url(target, socket):
    # The create flag and pairing data must share ONE fragment. Never put
    # credentials in the query string or return this URL to the MCP client.
    parts = urlsplit(target)
    params = {"create": "true"} if target == NEW_NOTEBOOK else {}
    params.update(mcpProxyToken=socket.token, mcpProxyPort=socket.port)
    return urlunsplit(parts._replace(fragment=urlencode(params)))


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
        self.launch_task = None
        self.phase = "waiting_for_browser"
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

        self.phase = "handshaking"
        try:
            async with ClientSession(
                reader, writer, message_handler=on_message
            ) as client:
                async with asyncio.timeout(30):
                    await client.initialize()
                self.phase = "loading_tools"
                while True:
                    changed.clear()
                    async with asyncio.timeout(20):
                        self.tools = await browser_tools(client)
                    if self.tools:
                        self.client = client
                        self.phase = "ready"
                        self.ready.set()
                        await changed.wait()
                    else:
                        self.phase = "loading_tools"
                        self.ready.clear()
                        await asyncio.sleep(0.5)
        finally:
            self.phase = "disconnected" if self.client else "handshake_failed"
            self.ready.clear()
            self.client = None
            self.tools = {}

    @property
    def mode(self):
        if self.target == NEW_NOTEBOOK:
            return "new"
        if self.target == SCRATCHPAD:
            return "scratchpad"
        return "existing"

    async def launch(self):
        try:
            opened = await asyncio.to_thread(
                webbrowser.open_new, pairing_url(self.target, self.socket)
            )
        except (OSError, webbrowser.Error):
            opened = False
        if self.phase == "opening":
            self.phase = "waiting_for_browser" if opened else "launch_failed"

    def status(self, *, sessions=None):
        names = sorted(self.tools) if self.connected else []
        phase = "closed" if self.closed else self.phase
        if phase == "ready" and not self.connected:
            phase = "disconnected"
        if phase == "ready":
            message = "Connected to Colab. Browser tools: " + ", ".join(names)
        elif phase == "opening":
            message = "Starting the local browser. Check colab_status before retrying."
        elif phase == "launch_failed":
            message = (
                "Could not open Colab. Check the default browser on the server's computer. "
                "If no tab opened, retry open_colab_browser_connection."
            )
        elif phase in ("handshaking", "loading_tools"):
            message = "Browser connected. Waiting for Colab tools. Check colab_status shortly."
        elif phase == "closed":
            message = "Session closed. Use a new session to open a notebook."
        else:
            message = (
                "Review the Connect prompt in Colab, then check colab_status. "
                "The listener stays open."
            )
            if self.mode == "new":
                message += (
                    " If Colab created a notebook without a prompt, call "
                    "open_colab_browser_connection with the new clean /drive/ URL "
                    "in notebook_url and the same session. Never share the fragment."
                )
            else:
                message += (
                    " If the tab was closed, disconnect_colab before reopening it."
                )
        if sessions is not None:
            message += f" Open sessions: {', '.join(sessions)}."
        return reply(
            f"{phase}: {message}",
            error=sessions is None and phase in ("closed", "launch_failed"),
            result=self.connected,
            connected=self.connected,
            phase=phase,
            mode=self.mode,
            tools=names,
            **({"sessions": sessions} if sessions is not None else {}),
        )

    async def open(self, wait_seconds):
        # Assign the task before yielding. Parallel calls and retries reuse it,
        # even if the first caller times out or cancels while the browser opens.
        if not self.closed and not self.socket.connection_live.is_set():
            if self.launch_task is None or self.phase == "launch_failed":
                self.phase = "opening"
                self.launch_task = asyncio.create_task(self.launch())
            if not self.launch_task.done():
                # Give fast browser failures a chance to be reported immediately.
                await asyncio.wait({self.launch_task}, timeout=0.2)
        if wait_seconds and not self.closed and self.phase != "launch_failed":
            # A timeout cancels only this event waiter, never the listener.
            try:
                await asyncio.wait_for(self.ready.wait(), wait_seconds)
            except TimeoutError:
                pass
        return self.status()

    async def close(self):
        self.closed = True
        self.ready.set()
        if self.launch_task and not self.launch_task.done():
            self.launch_task.cancel()
            await asyncio.gather(self.launch_task, return_exceptions=True)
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
        except (
            MCPError,
            OSError,
            RuntimeError,
            ValueError,
            anyio.EndOfStream,
            anyio.ClosedResourceError,
            anyio.BrokenResourceError,
        ) as exc:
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
            version="1.2.0",
            instructions="Open once, ask the user to confirm in Colab and check colab_status before editing. Use a fresh session name for a new notebook.",
            on_list_tools=self.list_tools,
            on_call_tool=self.call_tool,
            get_tool_input_schema=lambda name: (
                TOOLS[name].input_schema if name in TOOLS else None
            ),
        )

    async def list_tools(self, ctx, params):
        if params and params.cursor is not None:
            raise MCPError(code=types.INVALID_PARAMS, message="Invalid cursor")
        return types.ListToolsResult(tools=list(TOOLS.values()))

    async def call_tool(self, ctx, params):
        if params.name not in TOOLS:
            raise MCPError(code=types.INVALID_PARAMS, message="Unknown tool")
        args = dict(params.arguments or {})
        session = args.pop("session", "default")
        async with self.lock:
            notebook = self.sessions.get(session)
            if params.name == STATUS:
                active = sorted(self.sessions)
                if not notebook:
                    return reply(
                        f"{session}: idle. Call open_colab_browser_connection first. "
                        f"Open sessions: {', '.join(active) or 'none'}.",
                        phase="idle",
                        connected=False,
                        tools=[],
                        sessions=active,
                    )
                return notebook.status(sessions=active)
            if params.name == OPEN:
                url, mode = args.get("notebook_url"), args.get("mode")
                try:
                    target = notebook_target(url, mode)
                except ValueError as exc:
                    return reply(str(exc), error=True)
                if notebook and (url or mode) and target != notebook.target:
                    # Colab can consume the fragment while saving a new file.
                    # Re-pair its Drive URL with fresh credentials, never create again.
                    if (
                        notebook.mode != "new"
                        or not url
                        or not urlsplit(target).path.startswith("/drive/")
                        or notebook.socket.connection_live.is_set()
                    ):
                        return reply(
                            "Use a new session name or disconnect_colab first.",
                            error=True,
                        )
                    await notebook.close()
                    del self.sessions[session]
                    notebook = None
                if not notebook:
                    if len(self.sessions) >= MAX_SESSIONS:
                        return reply(
                            "Close an unused session with disconnect_colab.", error=True
                        )
                    notebook = Notebook(target)
                    await notebook.socket.__aenter__()
                    self.sessions[session] = notebook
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
            return await notebook.open(args.get("wait_seconds", 0))
        return await notebook.call(params.name, args)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await asyncio.gather(*(session.close() for session in self.sessions.values()))
        self.sessions.clear()
