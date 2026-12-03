"""Difusão de atualizações para os clientes WebSocket.

As threads das câmeras chamam :meth:`publish` (síncrono); o hub repassa as
mensagens para o loop asyncio com ``call_soon_threadsafe``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import WebSocket

log = logging.getLogger(__name__)


class BroadcastHub:
    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, message: dict) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._fan_out, message)

    def _fan_out(self, message: dict) -> None:
        for queue in list(self._clients):
            if queue.full():  # cliente lento: descarta a mensagem mais antiga
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(message)

    async def serve(self, websocket: WebSocket, initial: dict) -> None:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._clients.add(queue)
        try:
            await websocket.send_json(initial)
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20)
                except asyncio.TimeoutError:  # no 3.10 é diferente do TimeoutError embutido
                    message = {"type": "ping"}
                await websocket.send_json(message)
        finally:
            self._clients.discard(queue)

    @property
    def client_count(self) -> int:
        return len(self._clients)
