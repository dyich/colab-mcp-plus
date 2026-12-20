# SPDX-License-Identifier: Apache-2.0
"""Exercise the installed console command with real newline-delimited MCP requests."""

import asyncio
import json
from contextlib import asynccontextmanager
from importlib.metadata import version

import pytest


@asynccontextmanager
async def server_process():
    process = await asyncio.create_subprocess_exec(
        "colab-mcp-plus",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )

    async def request(method, params=None, *, request_id=1):
        message = {"jsonrpc": "2.0", "method": method}
        if request_id is not None:
            message["id"] = request_id
        if params is not None:
            message["params"] = params
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()
        if request_id is None:
            return
        raw = await asyncio.wait_for(process.stdout.readline(), 20)
        response = json.loads(raw)
        assert response["id"] == request_id
        assert "error" not in response, response
        return response["result"]

    try:
        yield request
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 8)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise
        assert process.returncode == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client,version",
    [
        ("codex", "2025-11-25"),
        ("claude-code", "2025-06-18"),
        ("antigravity", "2025-03-26"),
    ],
)
async def test_legacy_client_snapshot(client, version):
    # Synthetic client fixtures, not executions of the proprietary clients.
    async with server_process() as request:
        init = await request(
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": client, "version": "test"},
            },
        )
        assert init["protocolVersion"] == version
        assert "tools" in init["capabilities"]
        await request("notifications/initialized", request_id=None)
        first = await request("tools/list", request_id=2)
        assert "ttlMs" not in first
        tools = {t["name"]: t["inputSchema"] for t in first["tools"]}
        assert {
            "open_colab_browser_connection",
            "add_code_cell",
            "add_text_cell",
            "update_cell",
            "run_code_cell",
            "execute_cell",
            "cell_status",
        } <= tools.keys()
        assert all(s["type"] == "object" and "properties" in s for s in tools.values())
        answer = await request(
            "tools/call",
            {
                "name": "add_code_cell",
                "arguments": {"code": "print(42)"},
            },
            request_id=3,
        )
        assert answer["isError"]
        assert "open_colab_browser_connection" in answer["content"][0]["text"]


@pytest.mark.asyncio
async def test_modern_discover_without_initialization():
    async with server_process() as request:
        first = await request("server/discover")
        assert "2026-07-28" in first["supportedVersions"]
        assert "tools" in first["capabilities"]
        assert first["ttlMs"] >= 0 and first["cacheScope"] in ("public", "private")
        second = await request("server/discover", request_id=2)
        assert second["supportedVersions"] == first["supportedVersions"]


@pytest.mark.asyncio
async def test_versionless_list_without_initialization():
    async with server_process() as request:
        result = await request("tools/list")
        tools = {tool["name"]: tool for tool in result["tools"]}
        assert "add_code_cell" in tools
        assert tools["colab_status"]["annotations"]["readOnlyHint"]
        assert tools["cell_status"]["annotations"]["readOnlyHint"]
        assert tools["cell_status"]["inputSchema"]["required"] == ["cellId"]
        assert tools["delete_cell"]["annotations"]["destructiveHint"]
        assert "timeout" in tools["run_code_cell"]["inputSchema"]["properties"]
        result = await request(
            "tools/call",
            {"name": "colab_status", "arguments": {"session": []}},
            request_id=2,
        )
        assert result["isError"] and "session" in result["content"][0]["text"]


@pytest.mark.asyncio
async def test_version_and_invalid_timeout():
    for args, expected, code in (
        (["--version"], version("colab-mcp-plus"), 0),
        (["--call-timeout", "0"], "--call-timeout", 2),
    ):
        process = await asyncio.create_subprocess_exec(
            "colab-mcp-plus",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await asyncio.wait_for(process.communicate(), 20)
        assert process.returncode == code and expected.encode() in output
