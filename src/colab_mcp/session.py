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
import json
import logging
import re
import time
import webbrowser
from contextlib import suppress
from importlib.metadata import version
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit, urlunsplit

import anyio
import mcp_types as types
from mcp import ClientSession, ConnectionClosedError, MCPError, RequestTimeoutError
from mcp.server.lowlevel.server import Server

from .images import with_images
from .runs import READ_TIMEOUT, RUN_WAIT, Run, finished_result, report, state_of
from .tools import (
    CELL_STATUS,
    CLOSE,
    DEFAULT_CALL_TIMEOUT,
    MAX_CALL_TIMEOUT,
    OPEN,
    STATUS,
    TOOLS,
    argument_error,
)
from .websocket_server import (
    COLAB,
    COLAB_ALT_DOMAIN,
    SCRATCH_PATH,
    ColabWebSocketServer,
)

MAX_SESSIONS = 8
POSITION_TOOLS = {"add_code_cell", "add_text_cell", "move_cell"}
TOOL_DISCOVERY_TIMEOUT = 60
TOOL_LIST_TIMEOUT = 20
NEW_NOTEBOOK = COLAB + "/notebook#create=true"
SCRATCHPAD = COLAB + SCRATCH_PATH
logger = logging.getLogger(__name__)
CALL_ERRORS = (
    MCPError,
    OSError,
    RuntimeError,
    ValueError,
    anyio.EndOfStream,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
)


def github_path(path):
    """Decode each segment once, then rebuild it without encoded separators."""
    parts = path.split("/")
    if (
        len(parts) < 7
        or parts[1] != "github"
        or parts[4] != "blob"
        or not path.endswith(".ipynb")
    ):
        return None
    for i in range(2, len(parts)):
        part = unquote(parts[i], errors="strict")
        allowed = r"[\w.-]+" if i < 5 else r"[\w.()+ -]+"
        if part in (".", "..") or not re.fullmatch(allowed, part):
            return None
        parts[i] = quote(part, safe="()+")
    return "/".join(parts)


def notebook_target(url=None, mode=None):
    """Rebuild a trusted destination before appending any secret."""
    if url is not None and mode is not None:
        raise ValueError("Use either notebook_url or mode, not both.")
    if url is None:
        if mode not in (None, "new", "scratchpad"):
            raise ValueError("Expected mode new or scratchpad.")
        return SCRATCHPAD if mode == "scratchpad" else NEW_NOTEBOOK
    parsed = urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc.lower()}"
    if origin not in (COLAB, COLAB_ALT_DOMAIN):
        raise ValueError("Use an HTTPS Google Colab notebook URL.")
    drive = re.fullmatch(r"/drive/[A-Za-z0-9_-]+", parsed.path)
    path = parsed.path if drive else github_path(parsed.path)
    if not path:
        raise ValueError(
            "Expected a Colab /drive/<id> or /github/.../blob/...ipynb URL."
        )
    query = parse_qs(parsed.query)
    safe = {}
    account = query.get("authuser", [""])[0]
    if re.fullmatch("[0-9]+", account):
        safe["authuser"] = account
    key = query.get("resourcekey", [""])[0]
    if drive and re.fullmatch(r"[A-Za-z0-9_-]+", key):
        safe["resourcekey"] = key
    return origin + path + ("?" + urlencode(safe) if safe else "")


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


def cell_list(result):
    """Read Colab's cell list without mistaking an error for an empty notebook."""
    if result.is_error:
        return None
    data = result.structured_content
    if data is None and len(result.content) == 1:
        block = result.content[0]
        if isinstance(block, types.TextContent):
            try:
                data = json.loads(block.text)
            except ValueError:
                return None
    cells = data.get("cells") if isinstance(data, dict) else data
    if isinstance(cells, list) and all(isinstance(cell, dict) for cell in cells):
        return cells
    return None


def cell_range(result, start, end):
    """Apply inclusive bounds consistently even on tabs without range support."""
    if result.is_error:
        return result
    cells = cell_list(result)
    if cells is None:
        return reply(
            "Colab did not return a readable cell list. Cannot select a range.",
            error=True,
        )
    data = {
        "cells": cells[int(start) : None if end is None else int(end) + 1],
        "cellIndexStart": start,
        "totalCells": len(cells),
    }
    text = json.dumps(data, ensure_ascii=False)
    return result.model_copy(
        update={
            "content": [types.TextContent(text=text)],
            "structured_content": data
            if result.structured_content is not None
            else None,
        }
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
    def __init__(self, target, call_timeout=DEFAULT_CALL_TIMEOUT):
        self.target = target
        self.call_timeout = call_timeout
        self.edit_lock = asyncio.Lock()
        self.runs = {}
        self.socket = ColabWebSocketServer(on_connect=self.serve_browser)
        self.client = None
        self.tools = {}
        self.settled = asyncio.Event()
        self.launch_task = None
        self.phase = "waiting_for_browser"
        self.closed = False

    @property
    def connected(self):
        return (
            self.phase == "ready"
            and self.socket.connection_live.is_set()
            and not self.closed
        )

    async def discover(self, client):
        """Wait until Colab offers tools. One slow answer is not a failure."""
        async with asyncio.timeout(TOOL_DISCOVERY_TIMEOUT):
            while True:
                with suppress(TimeoutError, RequestTimeoutError):
                    async with asyncio.timeout(TOOL_LIST_TIMEOUT):
                        tools = await browser_tools(client)
                    if tools:
                        return tools
                    # Colab withdrew its tools, so the tab is not ready for now.
                    self.tools = {}
                    self.phase = "loading_tools"
                    self.settled.clear()
                await asyncio.sleep(0.5)

    async def serve_browser(self, reader, writer):
        """This callback and its MCP client belong to the socket, never a UI waiter."""
        changed = asyncio.Event()

        async def on_message(message):
            if isinstance(message, types.ToolListChangedNotification):
                changed.set()

        self.phase = "handshaking"
        self.settled.clear()
        try:
            async with ClientSession(
                # Bound the SDK's own schema lookups if a tool disappears
                # while awaiting a result. Calls pass their own timeouts.
                reader,
                writer,
                message_handler=on_message,
                read_timeout_seconds=30,
            ) as client:
                async with asyncio.timeout(30):
                    await client.initialize()
                self.phase = "loading_tools"
                while True:
                    changed.clear()
                    try:
                        self.tools = await self.discover(client)
                    except TimeoutError:
                        if self.phase != "ready":
                            raise
                        # A busy or sleeping tab. Keep it, its runs and the last known
                        # tools, and ask again.
                        continue
                    self.client = client
                    self.phase = "ready"
                    self.settled.set()
                    await changed.wait()
        finally:
            self.phase = "disconnected" if self.client else "handshake_failed"
            self.settled.set()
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
            if not opened:
                self.settled.set()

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
        elif phase in ("disconnected", "handshake_failed"):
            message = (
                "Colab disconnected."
                if phase == "disconnected"
                else "Colab did not finish connecting or provide tools."
            )
            message += " Try reconnecting in the original tab."
            if self.mode == "existing":
                message += " If it closed, call open_colab_browser_connection with the same session to reopen the saved link."
            else:
                message += " Use the saved /drive/ link to recover. Call disconnect_colab before starting over."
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
        running = [key for key, run in self.runs.items() if run.active]
        if running:
            message += f" Running or queued cells: {', '.join(running)}."
        if sessions is not None:
            message += f" Open sessions: {', '.join(sessions)}."
        return reply(
            f"{phase}: {message}",
            error=sessions is None
            and phase
            in ("closed", "launch_failed", "handshake_failed", "disconnected"),
            result=self.connected,
            connected=self.connected,
            phase=phase,
            mode=self.mode,
            tools=names,
            **({"running": running} if running else {}),
            **({"sessions": sessions} if sessions is not None else {}),
        )

    async def open(self, wait_seconds):
        # Assign the task before yielding. Parallel calls and retries reuse it,
        # even if the first caller times out or cancels while the browser opens.
        if not self.closed and not self.socket.connection_live.is_set():
            if self.launch_task is None or self.phase == "launch_failed":
                self.phase = "opening"
                self.settled.clear()
                self.launch_task = asyncio.create_task(self.launch())
            if not self.launch_task.done():
                # Give fast browser failures a chance to be reported immediately.
                await asyncio.wait({self.launch_task}, timeout=0.2)
        if wait_seconds and not self.closed and self.phase != "launch_failed":
            # A timeout cancels only this event waiter, never the listener.
            try:
                await asyncio.wait_for(self.settled.wait(), wait_seconds)
            except TimeoutError:
                pass
        return self.status()

    async def close(self):
        self.closed = True
        self.settled.set()
        if self.launch_task and not self.launch_task.done():
            self.launch_task.cancel()
            await asyncio.gather(self.launch_task, return_exceptions=True)
        await self.socket.__aexit__(None, None, None)
        tasks = [run.task for run in self.runs.values() if run.active]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @property
    def reads_outputs(self):
        tool = self.tools.get("get_cells")
        return bool(tool) and "includeOutputs" in tool.input_schema.get(
            "properties", {}
        )

    async def run_cell(self, client, name, arguments, wait):
        """Start a run once. Hand back progress if it outlasts this call."""
        cell_id = arguments["cellId"]
        run = self.runs.get(cell_id)
        if run and run.active:
            return await self.cell_status(
                cell_id, note="Not started again, because an earlier run is active."
            )
        run = self.runs[cell_id] = Run()
        keep_result = not self.reads_outputs

        async def rejected():
            run.failed = True
            # The browser can rerun the cell before the first status request.
            # A missing snapshot must not mask the original rejection.
            if self.client is client and self.reads_outputs:
                with suppress(*CALL_ERRORS):
                    async with asyncio.timeout(READ_TIMEOUT):
                        run.observe_cell(await self.read_cell(cell_id))

        async def execute():
            try:
                result = await client.call_tool(
                    name, arguments, read_timeout_seconds=MAX_CALL_TIMEOUT
                )
                if result.is_error:
                    await rejected()
                # Older tabs keep this task's result in memory for cell_status.
                return finished_result(result)
            except MCPError as exc:
                # Only local transport failures leave the outcome uncertain.
                if not isinstance(exc, (ConnectionClosedError, RequestTimeoutError)):
                    await rejected()
                raise
            finally:
                run.ended = time.monotonic()

        def release(task):
            if task.cancelled() or task.exception() or run.failed or not keep_result:
                run.task = None  # Colab keeps the output. Free it here.

        task = run.task = asyncio.create_task(execute())
        task.add_done_callback(release)
        # Neither this timeout nor a cancelled client request stops the task.
        await asyncio.wait({task}, timeout=wait)
        if task.cancelled():
            return self.status()
        if task.done():
            return task.result()
        return await self.cell_status(cell_id)

    async def read_cell(self, cell_id):
        """Fetch one cell with its outputs, and no other cell's."""
        # Hold on to both. A disconnect clears them between the two reads.
        client, fields = self.client, self.tools["get_cells"].input_schema["properties"]
        listing = await client.call_tool(
            "get_cells", {}, read_timeout_seconds=READ_TIMEOUT
        )
        ids = [cell.get("id") for cell in cell_list(listing) or []]
        if cell_id not in ids:
            return None
        arguments = {"includeOutputs": True}
        if {"cellIndexStart", "cellIndexEnd"} <= fields.keys():
            index = ids.index(cell_id)
            arguments |= {"cellIndexStart": index, "cellIndexEnd": index}
        result = await client.call_tool(
            "get_cells", arguments, read_timeout_seconds=READ_TIMEOUT
        )
        # The cell may have moved between the two reads.
        cells = cell_list(result) or []
        return next((cell for cell in cells if cell.get("id") == cell_id), None)

    async def cell_status(self, cell_id, wait_seconds=0, note=None):
        run = self.runs.get(cell_id)
        if run and run.active and wait_seconds:
            await asyncio.wait({run.task}, timeout=wait_seconds)
            if not self.connected:
                return self.status()
        cell = None
        if self.reads_outputs:
            try:
                # Slow progress reads must not turn a long run into a client timeout.
                async with asyncio.timeout(READ_TIMEOUT):
                    cell = await self.read_cell(cell_id)
            except CALL_ERRORS as exc:
                if not self.connected:
                    return self.status()
                if not run or not (run.active or run.failed):
                    return self.failure(exc, READ_TIMEOUT)
            if cell is None and run and run.active:
                note = " ".join(filter(None, (note, "Latest output unavailable.")))
            elif cell is None and not (run and run.failed):
                return reply(
                    "Cannot find this cell. Check get_cells for its current ID.",
                    error=True,
                )
        elif run and run.task and not run.active and not run.failed:
            return run.task.result()
        elif not run:
            return reply(
                "This Colab frontend cannot return outputs. Look at the Colab tab.",
                error=True,
            )
        if run and run.failed:
            if not run.observe_cell(cell):
                # Unchanged output, including a traceback, may predate the request.
                return report(cell_id, "rejected", run)
            # Drop the rejected run's timing too. Another MCP run may have
            # replaced it while we were reading the notebook.
            if self.runs.get(cell_id) is run:
                del self.runs[cell_id]
            run = None
        earlier = bool(run) and any(
            other.active and other.started < run.started for other in self.runs.values()
        )
        state = state_of(run, cell, earlier)
        return report(cell_id, state, run, cell, note)

    async def call(self, name, arguments):
        client = self.client
        if not self.connected or not client:
            return reply(self.status().content[0].text, error=True)
        if name == CELL_STATUS:
            try:
                return await self.cell_status(
                    arguments["cellId"], arguments.get("wait_seconds", 0)
                )
            except CALL_ERRORS as exc:
                return self.failure(exc, READ_TIMEOUT)
        by_id = "cellId" in arguments and name in ("execute_cell", "run_code_cell")
        timeout = arguments.pop("timeout", RUN_WAIT if by_id else self.call_timeout)
        if name in ("execute_cell", "run_code_cell"):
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
        cut = None
        if name == "get_cells" and arguments:
            cut = (
                arguments.pop("cellIndexStart", 0),
                arguments.pop("cellIndexEnd", None),
            )
        schema = self.tools[name].input_schema
        fields = schema.get("properties", {})
        if name == "add_code_cell" and "language" in fields:
            arguments.setdefault("language", "python")
        if name in POSITION_TOOLS and arguments.get("cellIndex") == -1:
            # -1 is a bridge convention. Let optional-index frontends append.
            del arguments["cellIndex"]
        missing = set(schema.get("required", [])) - arguments.keys()
        append = name in POSITION_TOOLS and "cellIndex" in missing
        if append:
            missing.remove("cellIndex")
        if missing:
            return reply("Colab requires: " + ", ".join(sorted(missing)), error=True)
        try:
            if by_id:
                return await self.run_cell(client, name, arguments, timeout)
            if append:
                count = None
                if "get_cells" in self.tools:
                    result = await client.call_tool(
                        "get_cells", {}, read_timeout_seconds=timeout
                    )
                    cells = cell_list(result)
                    count = None if cells is None else len(cells)
                if count is None or (name == "move_cell" and count == 0):
                    return reply(
                        "Cannot determine the last position. Supply a nonnegative "
                        "cellIndex. No edit was sent.",
                        error=True,
                    )
                if not self.connected or self.client is not client:
                    return reply(
                        "Colab connection changed. No edit was sent.", error=True
                    )
                arguments["cellIndex"] = count - 1 if name == "move_cell" else count
            # Preserve rich content, structured results and tool errors. Never replay a write.
            result = await client.call_tool(
                name, arguments, read_timeout_seconds=timeout
            )
            if cut:
                result = cell_range(result, *cut)
            elif name in ("execute_cell", "run_code_cell"):
                return finished_result(result)
            return with_images(result)
        except CALL_ERRORS as exc:
            return self.failure(exc, timeout)

    def failure(self, exc, timeout):
        if isinstance(exc, MCPError):
            if isinstance(exc, RequestTimeoutError):
                reason = f"Colab call timed out after {timeout}s."
            elif isinstance(exc, ConnectionClosedError):
                reason = "Colab connection closed."
            else:
                # Never return RPC data, pairing credentials or a shared URL.
                message = " ".join(exc.message.split()).replace(
                    self.socket.token, "[redacted]"
                )
                message = re.sub(
                    r"(?i)(?:https?://|mcpProxyToken=|access_token=|resourcekey=)\S+",
                    "[redacted]",
                    message,
                )
                return reply(
                    f"Colab error {exc.code}: {message[:300]}",
                    error=True,
                    code=exc.code,
                )
            return reply(
                f"{reason} Check the notebook before retrying. The action may have completed.",
                error=True,
                code=exc.code,
            )
        return reply(
            f"Colab call interrupted ({type(exc).__name__}). "
            "Check the notebook before retrying. The action may have completed.",
            error=True,
        )


class Bridge:
    def __init__(self, call_timeout=DEFAULT_CALL_TIMEOUT):
        self.call_timeout = call_timeout
        self.sessions = {}
        self.lock = asyncio.Lock()
        self.closing = set()
        self.server = Server(
            "colab-mcp-plus",
            version=version("colab-mcp-plus"),
            instructions="Open once, ask the user to confirm in Colab and check colab_status before editing. Use a fresh session name for a new notebook. "
            "If a run returns running or queued, follow it with cell_status. Never run that cell again to check it.",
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
        problem = argument_error(params.name, args)
        if problem:
            return reply(problem, error=True)
        session = args.pop("session", "default")
        retired = None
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
                    retired = notebook
                elif (
                    notebook
                    and notebook.mode == "existing"
                    and notebook.phase in ("disconnected", "handshake_failed")
                    and not notebook.socket.connection_live.is_set()
                ):
                    # Only an explicit open may relaunch a known URL. Never
                    # replay creation of a new notebook or a scratchpad.
                    target = notebook.target
                    retired = notebook
                if not notebook or retired:
                    if not retired and len(self.sessions) >= MAX_SESSIONS:
                        return reply(
                            "Close an unused session with disconnect_colab.", error=True
                        )
                    notebook = Notebook(target, self.call_timeout)
                    await notebook.socket.__aenter__()
                    self.sessions[session] = notebook
            elif not notebook:
                return reply(
                    "Call open_colab_browser_connection for this session first.",
                    error=True,
                )
            elif params.name == CLOSE:
                retired = self.sessions.pop(session)
        if retired:
            task = asyncio.create_task(retired.close())
            self.closing.add(task)
            task.add_done_callback(self.closing.discard)
            await asyncio.shield(task)
        if params.name == CLOSE:
            return reply("Bridge closed. Colab may still be using runtime resources.")
        if params.name == OPEN:
            return await notebook.open(args.get("wait_seconds", 0))
        if params.name in POSITION_TOOLS or params.name == "delete_cell":
            # Keep the count and insertion together for concurrent edits to this tab.
            # Bound the entire operation, including lock wait and any get_cells call.
            client = notebook.client
            try:
                async with asyncio.timeout(self.call_timeout), notebook.edit_lock:
                    if notebook.client is not client:
                        return reply(
                            "Colab connection changed. No edit was sent.", error=True
                        )
                    return await notebook.call(params.name, args)
            except TimeoutError:
                return reply(
                    f"Colab edit timed out after {self.call_timeout}s. "
                    "Check the notebook before retrying. The action may have completed.",
                    error=True,
                    code=types.REQUEST_TIMEOUT,
                )
        return await notebook.call(params.name, args)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        remaining = list(self.sessions.values())
        self.sessions.clear()
        results = await asyncio.gather(
            *(session.close() for session in remaining),
            *self.closing,
            return_exceptions=True,
        )
        for error in results:
            if isinstance(error, Exception):
                logger.warning(
                    "Could not close Colab listener (%s)", type(error).__name__
                )
