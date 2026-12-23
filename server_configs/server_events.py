from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

CHAT_CREATED = "chat.created"
REPLY_FINISHED = "reply.finished"
USER_CREATED = "user.created"
MODEL_ERROR = "model.error"
EVENT_LABELS = {
    CHAT_CREATED: "New chat",
    REPLY_FINISHED: "Reply finished",
    USER_CREATED: "Account added",
    MODEL_ERROR: "Model error",
}


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Event:
    name: str
    facts: dict
    private_text: Callable[[], dict]
    created: str


_listeners: list[Callable[[Event], None]] = []


def subscribe(listener: Callable[[Event], None]) -> None:
    if listener not in _listeners:
        _listeners.append(listener)


def publish(name: str, facts: dict, private_text: Callable[[], dict] = dict) -> None:
    event = Event(name, facts, private_text, now_text())
    for listener in list(_listeners):
        try:
            listener(event)
        except Exception:
            logger.exception("a listener could not take the event %s", name)
