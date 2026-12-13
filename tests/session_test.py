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
from contextlib import asynccontextmanager
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from mcp import MCPError
from mcp_types import CallToolRequestParams
import pytest
import websockets

from colab_mcp.session import Bridge, notebook_target
from colab_mcp.tools import OPEN, STATUS, CLOSE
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
            "properties": {key: {"type": "string"} for key in keys},
            "required": list(keys),
        },
    }


@asynccontextmanager
async def tab(notebook, *, delayed=False, legacy=False):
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
                "tools": [tool("add_code_cell", "code", "language"), execute],
            },
        )
        await asyncio.wait_for(notebook.ready.wait(), 5)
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
        response = await call(bridge, OPEN, wait_seconds=0.01)
        assert not response.structured_content["result"]
        notebook = bridge.sessions["default"]
        opened = urlsplit(browser.call_args.args[0])
        assert opened.path == SCRATCH_PATH
        assert parse_qs(opened.fragment) == {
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


@pytest.mark.parametrize(
    "url",
    [
        "http://colab.google.com/drive/x",
        "https://colab.google.com.example.org/drive/x",
        "https://colab.google.com@other.org/drive/x",
        COLAB + "/redirect?url=x",
        COLAB + "/drive/x%2fy",
        COLAB + "/github/u/r/blob/../x.ipynb",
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
