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
from pathlib import Path

from mcp import stdio_server

from .session import Bridge


async def main_async():
    parser = argparse.ArgumentParser(description="Colab MCP Plus (stdio)")
    parser.add_argument(
        "-l", "--log", type=Path, help="Optional diagnostic log directory"
    )
    parser.add_argument(
        "-p", "--enable-proxy", action="store_true", help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if args.log:
        args.log.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.WARNING,
        filename=args.log / "colab-mcp-plus.log" if args.log else None,
    )
    async with Bridge() as bridge, stdio_server() as (reader, writer):
        server = bridge.server
        await server.run(reader, writer, server.create_initialization_options())


def main() -> None:
    asyncio.run(main_async())
