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

"""One authenticated, loopback-only Colab WebSocket per notebook."""

import asyncio
import logging
import secrets
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import anyio
import websockets
from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter
from pydantic import ValidationError
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request

# websockets.serve loads the asyncio server lazily, on the first pairing.
if TYPE_CHECKING:
    from websockets.asyncio.server import ServerConnection

logger = logging.getLogger(__name__)

COLAB = "https://colab.research.google.com"
COLAB_ALT_DOMAIN = "https://colab.google.com"
SCRATCH_PATH = "/notebooks/empty.ipynb"
# A larger message ends the connection. Only a paired tab on this computer can send one.
MAX_MESSAGE = 64 * 1024 * 1024


class ColabWebSocketServer:
    def __init__(self, host="127.0.0.1", *, on_connect=None):
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise ValueError("Only loopback addresses are supported")
        self.host = "127.0.0.1" if host == "localhost" else host
        self.on_connect = on_connect
        self.port = 0
        self.connection_lock = asyncio.Lock()
        self.connection_live = asyncio.Event()
        self.token = secrets.token_urlsafe(16)
        self._server = None

    def _validate_authorization(self, websocket: "ServerConnection", request: Request):
        tokens = parse_qs(urlsplit(request.path).query, keep_blank_values=True).get(
            "access_token"
        )
        headers = request.headers.get_all("Authorization")
        if tokens is not None:
            if len(tokens) != 1 or headers:
                return websocket.respond(400, "Ambiguous authorization")
            token = tokens[0]
        elif not headers:
            return websocket.respond(401, "Missing authorization")
        else:
            parts = headers[0].split()
            if len(headers) != 1 or len(parts) != 2 or parts[0].lower() != "bearer":
                return websocket.respond(400, "Invalid authorization")
            token = parts[1]
        if not token.isascii() or not secrets.compare_digest(token, self.token):
            return websocket.respond(403, "Bad authorization token")
        return None

    async def _read(self, ws, sender):
        async with sender:
            async for data in ws:
                try:
                    message = jsonrpc_message_adapter.validate_json(data)
                except ValidationError:
                    logger.warning(
                        "Malformed Colab JSON-RPC message (%d bytes or characters)",
                        len(data),
                    )
                    await sender.send(ValueError("Malformed Colab message"))
                else:
                    await sender.send(SessionMessage(message))

    async def _write(self, ws, receiver):
        async with receiver:
            async for item in receiver:
                await ws.send(
                    item.message.model_dump_json(by_alias=True, exclude_none=True)
                )

    async def _connection_handler(self, ws: "ServerConnection"):
        if self.connection_lock.locked():
            await ws.close(code=1013, reason="Server is busy")
            return

        async with self.connection_lock:
            # A reconnect must never consume a previous notebook's queued messages.
            incoming, self.read_stream = anyio.create_memory_object_stream(0)
            self.write_stream, outgoing = anyio.create_memory_object_stream(0)
            tasks = [
                asyncio.create_task(self._read(ws, incoming)),
                asyncio.create_task(self._write(ws, outgoing)),
                asyncio.create_task(ws.wait_closed()),
            ]
            if self.on_connect:
                tasks.append(
                    asyncio.create_task(
                        self.on_connect(self.read_stream, self.write_stream)
                    )
                )
            self.connection_live.set()
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                self.connection_live.clear()
                for task in tasks:
                    task.cancel()
                errors = await asyncio.gather(*tasks, return_exceptions=True)
                for stream in (incoming, outgoing, self.read_stream, self.write_stream):
                    stream.close()
                for error in errors:
                    if isinstance(error, Exception) and not isinstance(
                        error, ConnectionClosed
                    ):
                        logger.warning(
                            "Colab connection ended (%s)", type(error).__name__
                        )

    async def __aenter__(self):
        self._server = await websockets.serve(
            self._connection_handler,
            host=self.host,
            port=0,
            subprotocols=["mcp"],
            origins=[COLAB, COLAB_ALT_DOMAIN],
            process_request=self._validate_authorization,
            max_size=MAX_MESSAGE,
            close_timeout=3,
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        if self._server:
            self._server.close()
            await self._server.wait_closed()
