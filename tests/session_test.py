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

"""End-to-end browser transport tests using a small Colab protocol peer."""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import websockets
from mcp import ConnectionClosedError, MCPError, RequestTimeoutError
from mcp_types import CallToolRequestParams, CallToolResult, TextContent

from colab_mcp.session import Bridge, notebook_target
from colab_mcp.tools import CLOSE, OPEN, STATUS
from colab_mcp.websocket_server import COLAB, SCRATCH_PATH

pytestmark = pytest.mark.asyncio


@pytest.fixture
def browser(monkeypatch):
    opened = Mock(return_value=True)
    monkeypatch.setattr("webbrowser.open_new", opened)
    return opened


async def call(bridge, name, **kwargs):
    return await bridge.call_tool(
        None, CallToolRequestParams(name=name, arguments=kwargs)
    )


async def respond(ws, request, result):
    await ws.send(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}))


async def read(ws, method):
    request = json.loads(await asyncio.wait_for(ws.recv(), 5))
    assert request["method"] == method
    return request


def tool(name, *keys):
    return {
        "name": name,
        "inputSchema": {
            "type": "object",
            "properties": {
                key: {"type": "integer", "minimum": 0}
                if key == "cellIndex"
                else {"type": "string"}
                for key in keys
            },
            "required": list(keys),
        },
    }


@asynccontextmanager
async def tab(notebook, *, delayed=False, legacy=False, offered=None):
    socket = notebook.socket
    async with websockets.connect(
        f"ws://127.0.0.1:{socket.port}?access_token={socket.token}",
        origin=COLAB,
        subprotocols=["mcp"],
        proxy=None,
    ) as ws:
        init = await read(ws, "initialize")
        await respond(
            ws,
            init,
            {
                "protocolVersion": "2025-11-25",
                "serverInfo": {"name": "colab-test", "version": "1"},
                "capabilities": {"tools": {}},
            },
        )
        await read(ws, "notifications/initialized")
        if delayed:
            await respond(ws, await read(ws, "tools/list"), {"tools": []})
            assert not notebook.connected
        execute = (
            tool("execute_cell", "cellIndex")
            if legacy
            else tool("run_code_cell", "cellId")
        )
        await respond(
            ws,
            await read(ws, "tools/list"),
            {
                "tools": offered
                or [tool("add_code_cell", "code", "language"), execute],
            },
        )
        await asyncio.wait_for(notebook.settled.wait(), 5)
        assert notebook.connected
        yield ws
    async with asyncio.timeout(5):
        async with socket.connection_lock:
            pass
    assert not notebook.connected


async def test_initial_registry_and_disconnected_errors(browser):
    async with Bridge() as bridge:
        tools = (await bridge.list_tools(None, None)).tools
        assert {
            OPEN,
            "add_code_cell",
            "add_text_cell",
            "update_cell",
            "run_code_cell",
            "execute_cell",
        } <= {item.name for item in tools}
        assert (await call(bridge, "add_code_cell", code="1")).is_error
        assert not bridge.sessions
        browser.assert_not_called()
        with pytest.raises(MCPError):
            await call(bridge, "unknown")


async def test_timeout_late_connection_cached_tools_and_reconnect(browser):
    async with Bridge() as bridge:
        before = await bridge.list_tools(None, None)
        response = await call(bridge, OPEN, wait_seconds=1)
        assert not response.structured_content["result"]
        notebook = bridge.sessions["default"]
        opened = urlsplit(browser.call_args.args[0])
        assert opened.path == "/notebook"
        assert not opened.query
        assert parse_qs(opened.fragment) == {
            "create": ["true"],
            "mcpProxyToken": [notebook.socket.token],
            "mcpProxyPort": [str(notebook.socket.port)],
        }
        assert notebook.socket.token not in response.model_dump_json()
        async with tab(notebook, delayed=True) as ws:
            assert (await call(bridge, OPEN)).structured_content["result"]
            browser.assert_called_once()
            assert before == await bridge.list_tools(None, None)
            pending = asyncio.create_task(
                call(bridge, "add_code_cell", code="print(42)")
            )
            request = await read(ws, "tools/call")
            assert request["params"]["arguments"] == {
                "code": "print(42)",
                "language": "python",
            }
            await respond(
                ws,
                request,
                {
                    "content": [{"type": "text", "text": "inserted"}],
                    "structuredContent": {"cellId": "abc"},
                },
            )
            result = await asyncio.wait_for(pending, 5)
            assert result.structured_content["cellId"] == "abc"
            assert result.content[0].text == "inserted"
            assert (await call(bridge, "execute_cell", cellIndex=0)).is_error
            run = asyncio.create_task(call(bridge, "execute_cell", cellId="abc"))
            request = await read(ws, "tools/call")
            assert request["params"]["name"] == "run_code_cell"
            assert request["params"]["arguments"] == {"cellId": "abc"}
            await respond(
                ws,
                request,
                {"content": [{"type": "text", "text": "error"}], "isError": True},
            )
            assert (await asyncio.wait_for(run, 5)).is_error
        assert not (await call(bridge, STATUS)).structured_content["connected"]
        async with tab(notebook, legacy=True) as ws:
            run = asyncio.create_task(call(bridge, "execute_cell", cellIndex=0))
            request = await read(ws, "tools/call")
            assert request["params"]["name"] == "execute_cell"
            assert request["params"]["arguments"] == {"cellIndex": 0}
            await respond(ws, request, {"content": []})
            assert not (await asyncio.wait_for(run, 5)).is_error


async def test_concurrent_appends_use_fresh_positions(browser):
    offered = [
        tool("get_cells"),
        tool("add_code_cell", "code", "language", "cellIndex"),
        tool("add_text_cell", "content", "cellIndex"),
    ]
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        async with tab(bridge.sessions["default"], offered=offered) as ws:
            code = asyncio.create_task(call(bridge, "add_code_cell", code="42"))
            first = await read(ws, "tools/call")
            assert first["params"]["name"] == "get_cells"
            text = asyncio.create_task(
                call(bridge, "add_text_cell", content="second", cellIndex=-1)
            )
            await respond(
                ws, first, {"content": [], "structuredContent": {"cells": []}}
            )
            insert = await read(ws, "tools/call")
            assert insert["params"]["name"] == "add_code_cell"
            assert insert["params"]["arguments"] == {
                "code": "42",
                "language": "python",
                "cellIndex": 0,
            }
            await respond(
                ws, insert, {"content": [], "structuredContent": {"newCellId": "a"}}
            )
            assert (await code).structured_content == {"newCellId": "a"}
            second = await read(ws, "tools/call")
            assert second["params"]["name"] == "get_cells"
            cells = json.dumps({"cells": [{"id": "a"}]})
            await respond(ws, second, {"content": [{"type": "text", "text": cells}]})
            insert = await read(ws, "tools/call")
            assert insert["params"]["name"] == "add_text_cell"
            assert insert["params"]["arguments"] == {
                "content": "second",
                "cellIndex": 1,
            }
            await respond(ws, insert, {"content": []})
            assert not (await text).is_error


async def test_explicit_and_optional_positions_skip_lookup(browser):
    optional = tool("add_text_cell", "content", "cellIndex")
    optional["inputSchema"]["required"].remove("cellIndex")
    offered = [optional, tool("add_code_cell", "code", "cellIndex")]
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook, offered=offered):
            rpc = AsyncMock(return_value=CallToolResult(content=[]))
            notebook.client.call_tool = rpc
            result = await call(bridge, "add_code_cell", code="42")
            assert result.is_error and "cellIndex" in result.content[0].text
            rpc.assert_not_awaited()
            await call(bridge, "add_code_cell", code="42", cellIndex=0)
            await call(bridge, "add_text_cell", content="end", cellIndex=-1)
            assert [c.args for c in rpc.await_args_list] == [
                ("add_code_cell", {"code": "42", "cellIndex": 0}),
                ("add_text_cell", {"content": "end"}),
            ]


async def test_failed_or_invalid_count_never_writes(browser):
    offered = [tool("get_cells"), tool("add_code_cell", "code", "cellIndex")]
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook, offered=offered):
            for response in (
                CallToolResult(
                    content=[], is_error=True, structured_content={"cells": []}
                ),
                CallToolResult(content=[], structured_content={"cells": "invalid"}),
                CallToolResult(content=[], structured_content={"cells": [None]}),
                CallToolResult(content=[TextContent(text="private notebook data")]),
            ):
                rpc = AsyncMock(return_value=response)
                notebook.client.call_tool = rpc
                result = await call(bridge, "add_code_cell", code="42")
                assert result.is_error and "No edit" in result.content[0].text
                assert "private" not in result.model_dump_json()
                rpc.assert_awaited_once_with("get_cells", {}, read_timeout_seconds=240)


async def test_timed_out_lookup_never_writes_and_releases_lock(browser):
    offered = [tool("get_cells"), tool("add_text_cell", "content", "cellIndex")]
    async with Bridge(call_timeout=1) as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook, offered=offered):

            async def stalled(*args, **kwargs):
                await asyncio.Event().wait()

            rpc = AsyncMock(side_effect=stalled)
            notebook.client.call_tool = rpc
            result = await call(bridge, "add_text_cell", content="end")
            assert result.is_error and "timed out" in result.content[0].text
            rpc.assert_awaited_once_with("get_cells", {}, read_timeout_seconds=1)
            assert not notebook.edit_lock.locked()


async def test_move_to_end_uses_last_existing_index(browser):
    offered = [tool("get_cells"), tool("move_cell", "cellId", "cellIndex")]
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook, offered=offered):
            cells = {"cells": [{"id": "a"}, {"id": "b"}]}
            rpc = AsyncMock(
                side_effect=[
                    CallToolResult(content=[], structured_content=cells),
                    CallToolResult(content=[]),
                ]
            )
            notebook.client.call_tool = rpc
            assert not (
                await call(bridge, "move_cell", cellId="a", cellIndex=-1)
            ).is_error
            assert rpc.await_args.args == ("move_cell", {"cellId": "a", "cellIndex": 1})


async def test_request_cancellation_does_not_kill_pairing(browser):
    async with Bridge() as bridge:
        waiting = asyncio.create_task(call(bridge, OPEN, wait_seconds=60))
        async with asyncio.timeout(5):
            while not browser.called:
                await asyncio.sleep(0.01)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        async with tab(bridge.sessions["default"]):
            assert (await call(bridge, STATUS)).structured_content["connected"]


async def test_two_notebooks_are_isolated(browser):
    async with Bridge() as bridge:
        for label in ("a", "b"):
            await call(
                bridge,
                OPEN,
                session=label,
                wait_seconds=0,
                notebook_url=COLAB + "/drive/" + label,
            )
        a, b = bridge.sessions.values()
        assert a.socket.token != b.socket.token and a.socket.port != b.socket.port
        async with tab(a) as wa, tab(b) as wb:
            for label, ws in [("b", wb), ("a", wa)]:
                task = asyncio.create_task(
                    call(bridge, "add_code_cell", session=label, code=label)
                )
                request = await read(ws, "tools/call")
                assert request["params"]["arguments"]["code"] == label
                assert "session" not in request["params"]["arguments"]
                await respond(ws, request, {"content": []})
                assert not (await asyncio.wait_for(task, 5)).is_error
            other = await call(bridge, OPEN, session="b", notebook_url=a.target)
            assert other.is_error
        await call(bridge, CLOSE, session="a")
        assert list(bridge.sessions) == ["b"]


async def test_failure_to_launch_is_actionable_and_private(browser):
    browser.return_value = False
    async with Bridge() as bridge:
        result = await call(bridge, OPEN)
        assert result.is_error
        assert bridge.sessions["default"].socket.token not in result.model_dump_json()
        assert result.structured_content["phase"] == "launch_failed"
        browser.return_value = True
        retry = await call(bridge, OPEN)
        assert retry.structured_content["phase"] == "waiting_for_browser"
        assert browser.call_count == 2


@pytest.mark.parametrize(
    "url",
    [
        "http://colab.google.com/drive/x",
        "https://colab.google.com.example.org/drive/x",
        "https://colab.google.com@other.org/drive/x",
        COLAB + "/redirect?url=x",
        COLAB + "/drive/x%2fy",
        COLAB + "/github/u/r/blob/../x.ipynb",
        COLAB + "/github/u/r/blob/%2E%2E/x.ipynb",
        COLAB + "/github/u/r/blob/main/a%2fb.ipynb",
        COLAB + "/github/u/r/blob/main/a%5cb.ipynb",
        COLAB + "/github/u/r/blob/main/%252E%252E/x.ipynb",
        COLAB + "/github/u/r/blob/main/a%23b.ipynb",
    ],
)
async def test_bad_url_never_opens(browser, url):
    async with Bridge() as bridge:
        assert (await call(bridge, OPEN, notebook_url=url)).is_error
        browser.assert_not_called()
        assert not bridge.sessions


async def test_existing_url_is_rebuilt():
    url = COLAB + "/drive/a-b_9"
    assert (
        notebook_target(url + "?usp=sharing&authuser=1#scrollTo=cell")
        == url + "?authuser=1"
    )
    github = "https://colab.google.com/github/a/b/blob/main/dir/demo.ipynb"
    assert notebook_target(github) == github
    fancy = github.replace("demo", "Week%201+(a)")
    assert (
        notebook_target(fancy.replace("colab.google.com", "COLAB.GOOGLE.COM")) == fancy
    )
    assert notebook_target(
        url + "?resourcekey=0-abc_2&authuser=3&other=value#secret"
    ) == (url + "?authuser=3&resourcekey=0-abc_2")
    assert notebook_target(url + "?resourcekey=bad%26param") == url


async def test_new_default_and_idempotent_open(browser):
    async with Bridge() as bridge:
        state = await call(bridge, STATUS)
        assert state.structured_content["phase"] == "idle"
        assert not bridge.sessions
        first, second = await asyncio.wait_for(
            asyncio.gather(call(bridge, OPEN), call(bridge, OPEN)), timeout=3
        )
        browser.assert_called_once()
        for response in (first, second):
            assert not response.is_error
            assert response.structured_content["mode"] == "new"
            assert not response.structured_content["connected"]
        state = await call(bridge, STATUS)
        assert state.structured_content["phase"] == "waiting_for_browser"
        assert bridge.sessions["default"].socket.token not in state.model_dump_json()
        await call(bridge, OPEN, session="different")
        assert browser.call_count == 2


async def test_scratchpad_is_explicit(browser):
    async with Bridge() as bridge:
        response = await call(bridge, OPEN, mode="scratchpad")
        url = urlsplit(browser.call_args.args[0])
        assert url.path == SCRATCH_PATH
        assert "create" not in parse_qs(url.fragment)
        assert response.structured_content["mode"] == "scratchpad"
        await call(bridge, OPEN)
        browser.assert_called_once()


async def test_drive_redirect_recovery_rotates_credentials(browser):
    async with Bridge() as bridge:
        await call(bridge, OPEN, mode="new")
        initial = bridge.sessions["default"]
        old_token = initial.socket.token
        url = COLAB + "/drive/run_123?authuser=2#scrollTo=abc"
        response = await call(bridge, OPEN, notebook_url=url)
        assert response.structured_content["mode"] == "existing"
        assert initial.closed
        current = bridge.sessions["default"]
        assert current.socket.token != old_token
        target = urlsplit(browser.call_args.args[0])
        assert target.path == "/drive/run_123" and target.query == "authuser=2"
        assert parse_qs(target.fragment) == {
            "mcpProxyToken": [current.socket.token],
            "mcpProxyPort": [str(current.socket.port)],
        }
        async with tab(current):
            assert (await call(bridge, STATUS)).structured_content["phase"] == "ready"
        assert (await call(bridge, STATUS)).structured_content[
            "phase"
        ] == "disconnected"
        assert browser.call_count == 2


async def test_live_notebook_cannot_be_retargeted(browser):
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook):
            assert (
                await call(bridge, OPEN, notebook_url=COLAB + "/drive/other")
            ).is_error
            assert notebook.connected
        await call(bridge, OPEN)
        browser.assert_called_once()


async def test_no_ambiguous_target(browser):
    async with Bridge() as bridge:
        result = await call(
            bridge, OPEN, mode="new", notebook_url=COLAB + "/drive/test"
        )
        assert result.is_error
        assert not bridge.sessions
        browser.assert_not_called()


async def test_slow_os_browser_launch_does_not_block_or_duplicate(browser):
    import threading

    release = threading.Event()
    browser.side_effect = lambda *_: release.wait(5)
    async with Bridge() as bridge:
        try:
            response = await asyncio.wait_for(call(bridge, OPEN), timeout=2)
            assert response.structured_content["phase"] == "opening"
            await call(bridge, OPEN)
            browser.assert_called_once()
        finally:
            release.set()
        await bridge.sessions["default"].launch_task
        status = await call(bridge, STATUS)
        assert status.structured_content["phase"] == "waiting_for_browser"


async def test_handshake_and_tool_discovery_appear_as_distinct_phases(browser):
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        socket = bridge.sessions["default"].socket
        async with websockets.connect(
            f"ws://127.0.0.1:{socket.port}?access_token={socket.token}",
            origin=COLAB,
            subprotocols=["mcp"],
            proxy=None,
        ) as ws:
            init = await read(ws, "initialize")
            status = await call(bridge, STATUS)
            assert status.structured_content["phase"] == "handshaking"
            await respond(
                ws,
                init,
                {
                    "protocolVersion": "2025-11-25",
                    "serverInfo": {"name": "colab-test", "version": "1"},
                    "capabilities": {"tools": {}},
                },
            )
            await read(ws, "notifications/initialized")
            await read(ws, "tools/list")
            status = await call(bridge, STATUS)
            assert status.structured_content["phase"] == "loading_tools"
            assert not status.structured_content["connected"]
            assert socket.token not in status.model_dump_json()


@pytest.mark.parametrize(
    "name,args,field",
    [
        ("get_cells", {"cellIndexStart": -1}, "cellIndexStart"),
        ("get_cells", {"cellIndexEnd": 1.5}, "cellIndexEnd"),
        ("get_cells", {"cellIndexStart": 2, "cellIndexEnd": 1}, "cellIndexStart"),
        (OPEN, {"mode": "existing"}, "mode"),
        (OPEN, {"session": []}, "session"),
        (OPEN, {"session": {}}, "session"),
        (OPEN, {"session": 123}, "session"),
        (OPEN, {"session": "a\n"}, "session"),
        (OPEN, {"wait_seconds": "30"}, "wait_seconds"),
        (OPEN, {"wait_seconds": 0.01}, "wait_seconds"),
        (OPEN, {"wait_seconds": 121}, "120"),
        (OPEN, {"notebook_url": 5}, "notebook_url"),
        (OPEN, {"notebook_url": ""}, "notebook_url"),
        (OPEN, {"run": True}, "Unexpected"),
        (CLOSE, {"session": " "}, "session"),
        (STATUS, {"session": "x" * 49}, "session"),
        ("run_code_cell", {"cellId": "x", "timeout": 0}, "timeout"),
        ("execute_cell", {"cellIndex": 0, "cellId": "abc"}, "exactly one"),
        ("execute_cell", {}, "exactly one"),
        ("add_code_cell", {}, "code"),
        ("add_text_cell", {"content": "x", "cellIndex": -2}, "cellIndex"),
        ("add_code_cell", {"code": "secret-value", "run": True}, "Unexpected"),
    ],
)
async def test_reject_invalid_arguments_before_side_effects(browser, name, args, field):
    async with Bridge() as bridge:
        response = await call(bridge, name, **args)
        assert response.is_error and field in response.content[0].text
        assert "secret-value" not in response.model_dump_json()
        assert not bridge.sessions
        browser.assert_not_called()


@pytest.mark.parametrize("structured", [False, True])
async def test_ranges_are_inclusive_and_do_not_change_full_reads(browser, structured):
    cells = [{"id": str(i)} for i in range(4)]
    result = CallToolResult(
        content=[] if structured else [TextContent(text=json.dumps(cells))],
        structured_content={"cells": cells} if structured else None,
    )
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        book = bridge.sessions["default"]
        async with tab(book, offered=[tool("get_cells")]):
            rpc = book.client.call_tool = AsyncMock(return_value=result)
            assert await call(bridge, "get_cells") is result
            for args, expected in [
                ({"cellIndexStart": 1, "cellIndexEnd": 2}, cells[1:3]),
                ({"cellIndexEnd": 0}, cells[:1]),
                ({"cellIndexStart": 2}, cells[2:]),
                ({"cellIndexStart": 6}, []),
            ]:
                response = await call(bridge, "get_cells", **args)
                data = json.loads(response.content[0].text)
                assert data == {
                    "cells": expected,
                    "cellIndexStart": args.get("cellIndexStart", 0),
                    "totalCells": 4,
                }
                if structured:
                    assert response.structured_content == data
                assert rpc.await_args.args == ("get_cells", {})
            rpc.return_value = CallToolResult(content=[TextContent(text="bad list")])
            assert (await call(bridge, "get_cells", cellIndexStart=0)).is_error
            rpc.return_value = CallToolResult(content=[], is_error=True)
            assert await call(bridge, "get_cells", cellIndexEnd=1) is rpc.return_value


@pytest.mark.parametrize("withdraw", [True, False])
async def test_slow_refresh_keeps_tools_and_does_not_replay_the_run(
    browser, monkeypatch, withdraw
):
    async with asyncio.timeout(10), Bridge() as bridge:
        await call(bridge, OPEN)
        book = bridge.sessions["default"]
        async with tab(book) as ws:
            monkeypatch.setattr("colab_mcp.session.TOOL_LIST_TIMEOUT", 0.1)
            monkeypatch.setattr("colab_mcp.session.TOOL_DISCOVERY_TIMEOUT", 0.3)
            pending = asyncio.create_task(call(bridge, "run_code_cell", cellId="abc"))
            run = await read(ws, "tools/call")
            await ws.send(
                json.dumps(
                    {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
                )
            )
            await read(ws, "tools/list")  # No reply. Wait for the next discovery round.
            while True:
                retry = json.loads(await ws.recv())
                if retry["method"] == "tools/list":
                    break
                assert retry["method"] == "notifications/cancelled"
            assert (
                book.connected
                and book.runs["abc"].active
                and "run_code_cell" in book.tools
            )
            offered = [tool("get_cells")]
            if not withdraw:
                offered.append(tool("run_code_cell", "cellId"))
            await respond(ws, retry, {"tools": offered})
            while "get_cells" not in book.tools:
                await asyncio.sleep(0.01)
            await respond(ws, run, {"content": [{"type": "text", "text": "done"}]})
            if withdraw:
                # SDK 2.4 checks the schema of a tool removed during the call.
                await respond(ws, await read(ws, "tools/list"), {"tools": offered})
            assert (await pending).content[0].text == "done"
            assert book.connected and not book.runs["abc"].active


async def test_explicit_reopen_of_saved_link_only_once(browser):
    async with Bridge() as bridge:
        url = COLAB + "/drive/recover"
        await call(bridge, OPEN, notebook_url=url)
        original = bridge.sessions["default"]
        async with tab(original):
            assert original.connected
        status = await call(bridge, STATUS)
        assert "reopen" in status.content[0].text
        assert "Connect prompt" not in status.content[0].text
        browser.assert_called_once()
        await asyncio.gather(call(bridge, OPEN), call(bridge, OPEN, notebook_url=url))
        reopened = bridge.sessions["default"]
        assert original.closed and reopened.socket.token != original.socket.token
        assert reopened.target == url and browser.call_count == 2


async def test_empty_tool_list_releases_listener_and_waiter(browser, monkeypatch):
    monkeypatch.setattr("colab_mcp.session.TOOL_DISCOVERY_TIMEOUT", 0.3)
    async with Bridge() as bridge:
        waiting = asyncio.create_task(call(bridge, OPEN, wait_seconds=60))
        async with asyncio.timeout(5):
            while not browser.called:
                await asyncio.sleep(0.01)
        notebook = bridge.sessions["default"]
        socket = notebook.socket
        async with websockets.connect(
            f"ws://127.0.0.1:{socket.port}?access_token={socket.token}",
            origin=COLAB,
            subprotocols=["mcp"],
            proxy=None,
        ) as ws:
            await respond(
                ws,
                await read(ws, "initialize"),
                {
                    "protocolVersion": "2025-11-25",
                    "serverInfo": {"name": "test", "version": "1"},
                    "capabilities": {"tools": {}},
                },
            )
            await read(ws, "notifications/initialized")
            await respond(ws, await read(ws, "tools/list"), {"tools": []})
            await asyncio.wait_for(ws.wait_closed(), 5)
        result = await asyncio.wait_for(waiting, 3)
        assert (
            result.is_error and result.structured_content["phase"] == "handshake_failed"
        )
        assert "Connect prompt" not in result.content[0].text
        assert not socket.connection_lock.locked()
        async with tab(notebook):
            assert notebook.connected
        browser.assert_called_once()


@pytest.mark.parametrize("code", [-32602, -32000, -32001])
async def test_remote_error_is_actionable_without_credentials(browser, code):
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook) as ws:
            task = asyncio.create_task(
                call(bridge, "execute_cell", cellId="abc", timeout=900)
            )
            request = await read(ws, "tools/call")
            assert request["params"]["arguments"] == {"cellId": "abc"}
            await ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": request["id"],
                        "error": {
                            "code": code,
                            "message": "Missing cell\n" + notebook.socket.token,
                            "data": {"detail": "private"},
                        },
                    }
                )
            )
            result = await asyncio.wait_for(task, 5)
            assert result.is_error and result.structured_content["code"] == code
            assert notebook.runs["abc"].failed
            assert "Missing cell" in result.content[0].text
            assert "may have completed" not in result.content[0].text
            assert "private" not in result.model_dump_json()
            assert notebook.socket.token not in result.model_dump_json()


async def test_timeout_and_disconnect_do_not_retry(browser):
    from mcp_types import CONNECTION_CLOSED, REQUEST_TIMEOUT

    async with Bridge(call_timeout=710) as bridge:
        await call(bridge, OPEN)
        notebook = bridge.sessions["default"]
        async with tab(notebook):
            rpc = AsyncMock(
                side_effect=[
                    RequestTimeoutError(code=REQUEST_TIMEOUT, message="timed out"),
                    ConnectionClosedError(code=CONNECTION_CLOSED, message="closed"),
                ]
            )
            notebook.client.call_tool = rpc
            timed = await call(bridge, "run_code_cell", cellId="abc", timeout=1200)
            rpc.assert_awaited_once_with(
                "run_code_cell", {"cellId": "abc"}, read_timeout_seconds=86400
            )
            closed = await call(bridge, "execute_cell", cellId="abc")
            rpc.assert_awaited_with(
                "run_code_cell", {"cellId": "abc"}, read_timeout_seconds=86400
            )
            assert rpc.await_count == 2
            assert not notebook.runs["abc"].failed
            assert "1200s" in timed.content[0].text
            assert "connection closed" in closed.content[0].text
            assert all(
                r.is_error and "may have completed" in r.content[0].text
                for r in (timed, closed)
            )


@pytest.mark.parametrize("replace", [False, True])
async def test_slow_close_does_not_block_other_sessions(browser, replace):
    started, release = asyncio.Event(), asyncio.Event()
    async with Bridge() as bridge:
        await call(bridge, OPEN)
        old = bridge.sessions["default"]
        close = old.close

        async def delayed():
            started.set()
            await release.wait()
            await close()

        old.close = delayed
        change = (
            call(bridge, OPEN, notebook_url=COLAB + "/drive/r")
            if replace
            else call(bridge, CLOSE)
        )
        task = asyncio.create_task(change)
        try:
            await asyncio.wait_for(started.wait(), 2)
            other = await asyncio.wait_for(call(bridge, STATUS, session="second"), 2)
            assert other.structured_content["phase"] == "idle"
        finally:
            release.set()
            await task
        assert old.closed


async def test_shutdown_attempts_every_close():
    async with Bridge() as bridge:
        broken = AsyncMock(side_effect=OSError("failed"))
        good = AsyncMock()
        bridge.sessions.update(a=Mock(close=broken), b=Mock(close=good))
    good.assert_awaited_once()
    broken.assert_awaited_once()
    assert not bridge.sessions
