from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_STREAMS_PER_ACCOUNT = 12
EVERY_CHANNEL = ""


@dataclass(eq=False)
class Listener:
    user_id: str
    loop: asyncio.AbstractEventLoop
    waiting: set[str] = field(default_factory=set)
    woken: asyncio.Event = field(default_factory=asyncio.Event)
    is_over: bool = False

    def tell(self, channel_id: str) -> None:
        self.waiting.add(channel_id)
        self.woken.set()

    def end(self) -> None:
        self.is_over = True
        self.woken.set()

    async def news(self, seconds: float) -> set[str]:
        try:
            await asyncio.wait_for(self.woken.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return set()
        self.woken.clear()
        told, self.waiting = self.waiting, set()
        return told


_listeners: set[Listener] = set()
_guard = threading.Lock()


def listen(user_id: str) -> Listener:
    listener = Listener(user_id, asyncio.get_running_loop())
    with _guard:
        _listeners.add(listener)
    return listener


def is_full_for(user_id: str) -> bool:
    with _guard:
        return sum(1 for listener in _listeners if listener.user_id == user_id) >= MAX_STREAMS_PER_ACCOUNT


def stop_listening(listener: Listener) -> None:
    with _guard:
        _listeners.discard(listener)


def _tell(listener: Listener, action: Callable[[str], None], value: str) -> None:
    try:
        listener.loop.call_soon_threadsafe(action, value)
    except RuntimeError:
        stop_listening(listener)


def announce(channel_id: str) -> None:
    with _guard:
        listeners = list(_listeners)
    for listener in listeners:
        _tell(listener, listener.tell, channel_id)


def recheck_everyone() -> None:
    announce(EVERY_CHANNEL)
