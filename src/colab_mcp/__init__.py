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

"""Colab MCP Plus stdio entry point."""

import argparse
import asyncio
import logging
import sys
from importlib.metadata import version
from pathlib import Path

from anyio.abc import ObjectReceiveStream
from mcp import stdio_server
from mcp.shared.message import SessionMessage
from mcp_types import (
    CLIENT_CAPABILITIES_META_KEY,
    PROTOCOL_VERSION_META_KEY,
    JSONRPCRequest,
)
from mcp_types.version import LATEST_MODERN_VERSION

from .session import Bridge
from .tools import DEFAULT_CALL_TIMEOUT, MAX_CALL_TIMEOUT


class StdioRequests(ObjectReceiveStream):
    """Supply defaults for clients that start with a bare discovery request.

    SDK 2.3 chooses the protocol era from the first request's version key.
    Keep initialize-first sessions and explicit version choices intact.
    """

    def __init__(self, source):
        self.source = source
        self.modern = None

    async def receive(self):
        item = await self.source.receive()
        if not isinstance(item, SessionMessage) or not isinstance(
            item.message, JSONRPCRequest
        ):
            return item
        request = item.message
        params = request.params or {}
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            return item
        if self.modern is None:
            self.modern = request.method != "initialize" and (
                PROTOCOL_VERSION_META_KEY in meta
                or request.method in ("server/discover", "tools/list")
            )
        if self.modern and request.method != "initialize":
            defaults = {
                PROTOCOL_VERSION_META_KEY: LATEST_MODERN_VERSION,
                CLIENT_CAPABILITIES_META_KEY: {},
            }
            request.params = {**params, "_meta": {**defaults, **meta}}
        return item

    async def aclose(self):
        await self.source.aclose()


async def main_async():
    parser = argparse.ArgumentParser(description="Colab MCP Plus (stdio)")
    parser.add_argument(
        "--version",
        action="version",
        version=f"colab-mcp-plus {version('colab-mcp-plus')} (Python {sys.version.split()[0]} at {sys.executable})",
    )
    parser.add_argument(
        "--call-timeout",
        type=int,
        default=DEFAULT_CALL_TIMEOUT,
        help="Seconds to wait for edits, reads and legacy runs by index "
        "(default: %(default)s). Runs by ID return progress after 50 seconds "
        "unless a timeout is supplied.",
    )
    parser.add_argument(
        "-l", "--log", type=Path, help="Optional diagnostic log directory"
    )
    parser.add_argument(
        "-p", "--enable-proxy", action="store_true", help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if not 1 <= args.call_timeout <= MAX_CALL_TIMEOUT:
        parser.error(f"--call-timeout must be between 1 and {MAX_CALL_TIMEOUT} seconds")
    if args.log:
        args.log = args.log.expanduser()
        args.log.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        encoding="utf-8",
        filename=args.log / "colab-mcp-plus.log" if args.log else None,
    )
    async with (
        Bridge(call_timeout=args.call_timeout) as bridge,
        stdio_server() as (reader, writer),
    ):
        server = bridge.server
        await server.run(
            StdioRequests(reader), writer, server.create_initialization_options()
        )


def main() -> None:
    asyncio.run(main_async())
