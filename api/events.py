"""Lightweight async pub/sub broker for Server-Sent Events (SSE) real-time updates."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any


class EventBroker:
    """Broadcasts JSON events to all connected browser EventSource clients."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()

    async def subscribe(self) -> AsyncGenerator[str, None]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        try:
            # Initial handshake comment/event so EventSource connects immediately
            yield "event: connected\ndata: {\"status\": \"live\"}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield payload
                except asyncio.TimeoutError:
                    # Heartbeat keeps proxies/browsers from closing idle SSE streams
                    yield ": keep-alive\n\n"
        finally:
            self._subscribers.discard(queue)

    def publish(self, event_name: str, data: dict[str, Any] | None = None) -> None:
        """Push an update to all active subscribers (safe from sync or async routes)."""
        frame = f"event: {event_name}\ndata: {json.dumps(data or {})}\n\n"
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                pass


broker = EventBroker()

