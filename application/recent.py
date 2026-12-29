"""Short-lived, sender-scoped source and image references for the last-render tool."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class LastRender:
    content: str = field(repr=False)
    template: str
    layout: str
    font_scale: float
    paths: tuple[str, ...] = field(repr=False)


class RecentRenders:
    """Keep one successful delivery per sender, without extending image lifetime."""

    def __init__(self, ttl: int = 300, capacity: int = 32):
        self.ttl = ttl
        self.capacity = capacity
        self._items: dict[
            tuple[str, str], tuple[LastRender, float, asyncio.TimerHandle]
        ] = {}

    @staticmethod
    def _key(event) -> tuple[str, str] | None:
        try:
            origin = str(event.unified_msg_origin or "").strip()
            sender = str(event.get_sender_id() or "").strip()
        except Exception:
            return None
        if not origin or not sender:
            return None
        return origin, sender

    def _drop(self, key: tuple[str, str]) -> None:
        old = self._items.pop(key, None)
        if old:
            old[2].cancel()

    def remember(self, event, result: LastRender) -> None:
        key = self._key(event)
        if not key:
            return
        self._drop(key)
        if len(self._items) >= self.capacity:
            self._drop(next(iter(self._items)))
        timer = asyncio.get_running_loop().call_later(self.ttl, self._drop, key)
        self._items[key] = result, time.monotonic() + self.ttl, timer

    def get(self, event) -> LastRender | None:
        key = self._key(event)
        if not key or key not in self._items:
            return None
        result, expires, _ = self._items[key]
        if time.monotonic() >= expires:
            self._drop(key)
            return None
        return result

    def clear(self) -> None:
        for key in list(self._items):
            self._drop(key)
