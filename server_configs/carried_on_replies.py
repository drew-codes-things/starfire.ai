from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field

from capped_replies import ReplyTooLarge
from desktop_control import CONTROL_TOOL_ROUNDS
from generation_quota import MinuteLimit
from openai_answers import DATA_PREFIX, DONE_MARK, event_payload, texts_in

MAX_STEPS_OF_A_REPLY = CONTROL_TOOL_ROUNDS
STEPS_PER_MINUTE = 60
GOOD_FOR_SECONDS = 600.0
MAX_OPEN_PER_KEY = 16
MAX_KEYS = 200
MAX_CALLS_KEPT = 128
MAX_BYTES_READ_AT_ONCE = 64 * 1024
TOKEN_BYTES = 24
TOOL_ROLE = "tool"
ASSISTANT_ROLE = "assistant"
USER_ROLE = "user"
CALLS_MARK = b"tool_calls"
LINE_END = b"\n"
NOT_ATTACHED = frozenset({"type", "text", "cache_control"})


def digest_of(text) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest() if isinstance(text, str) and text else ""


def listed(value) -> list:
    return value if isinstance(value, list) else []


def name_in(call) -> str:
    function = call.get("function") if isinstance(call, dict) else None
    return digest_of(function.get("name")) if isinstance(function, dict) else ""


def attached_to(message: dict) -> list:
    parts = [part for part in listed(message.get("content")) if isinstance(part, dict)]
    attached = [{name: value for name, value in part.items() if name not in NOT_ATTACHED} for part in parts]
    return [part for part in (*attached, *listed(message.get("images"))) if part]


def question_in(messages: list[dict]) -> str:
    asked = next((message for message in reversed(messages) if message.get("role") == USER_ROLE), {})
    digests = [digest_of(json.dumps(part, sort_keys=True)) for part in attached_to(asked)]
    return digest_of("\n".join([digest_of("\n".join(texts_in(asked.get("content")))), *digests]))


@dataclass
class IssuedCall:
    id: str = ""
    name: str = ""


@dataclass
class GivenReply:
    key_id: str
    model_id: str
    question: str = ""
    token: str = field(default_factory=lambda: secrets.token_urlsafe(TOKEN_BYTES))
    step: int = 0
    given_at: float = 0.0
    calls: dict[int, IssuedCall] = field(default_factory=dict)

    def note_calls(self, pieces) -> None:
        for piece in listed(pieces):
            if not isinstance(piece, dict):
                continue
            index = piece.get("index")
            place = index if isinstance(index, int) else len(self.calls)
            if place not in self.calls and len(self.calls) >= MAX_CALLS_KEPT:
                continue
            call = self.calls.setdefault(place, IssuedCall())
            call.id = call.id or digest_of(piece.get("id"))
            call.name = call.name or name_in(piece)

    def is_answered_by(self, messages: list[dict]) -> bool:
        answered = digest_of(messages[-1].get("tool_call_id"))
        if answered and any(call.id == answered for call in self.calls.values()):
            return True
        return any(not call.id for call in self.calls.values()) and self._has_the_names_of(messages)

    def _has_the_names_of(self, messages: list[dict]) -> bool:
        asked = next((message for message in reversed(messages) if message.get("role") != TOOL_ROLE), {})
        names = [name_in(call) for call in listed(asked.get("tool_calls"))]
        return asked.get("role") == ASSISTANT_ROLE and names == [call.name for call in self.calls.values()]


class CarriedOnReplies:

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._minutes = MinuteLimit(clock)
        self._open: OrderedDict[str, deque[GivenReply]] = OrderedDict()

    def _still_good(self, key_id: str) -> deque[GivenReply]:
        now = self.clock()
        good = [reply for reply in self._open.pop(key_id, ()) if now - reply.given_at < GOOD_FOR_SECONDS]
        return deque(good, maxlen=MAX_OPEN_PER_KEY)

    def _keep(self, key_id: str, replies: deque[GivenReply]) -> None:
        if replies:
            self._open[key_id] = replies
        while len(self._open) > MAX_KEYS:
            self._open.popitem(last=False)

    def open(self, reply: GivenReply) -> None:
        reply.given_at = self.clock()
        self.put_back(reply)

    def put_back(self, reply: GivenReply) -> None:
        replies = self._still_good(reply.key_id)
        replies.append(reply)
        self._keep(reply.key_id, replies)

    def take(self, key_id: str, model_id: str, messages: list[dict], token: str, question: str) -> GivenReply | None:
        if messages[-1].get("role") != TOOL_ROLE:
            return None
        replies = self._still_good(key_id)
        found = next((reply for reply in reversed(replies) if (reply.model_id, reply.question) == (model_id, question)
                      and (reply.token == token or reply.is_answered_by(messages))), None)
        if found is not None:
            replies.remove(found)
        self._keep(key_id, replies)
        if found is None or found.step >= MAX_STEPS_OF_A_REPLY:
            return None
        return None if self._minutes.seconds_to_wait(key_id, STEPS_PER_MINUTE) else found


async def payload_in(line: bytes):
    try:
        if len(line) > MAX_BYTES_READ_AT_ONCE:
            return await asyncio.to_thread(event_payload, line)
        return event_payload(line)
    except ReplyTooLarge:
        return None


def first_choice(payload) -> dict:
    choices = listed(payload.get("choices")) if isinstance(payload, dict) else []
    return choices[0] if choices and isinstance(choices[0], dict) else {}


def calls_in(choice: dict, part: str) -> list:
    held = choice.get(part)
    return listed(held.get("tool_calls")) if isinstance(held, dict) else []


async def noting_calls(pieces, reply: GivenReply, open_reply):
    waiting, is_settled = b"", False
    async with contextlib.aclosing(pieces):
        async for piece in pieces:
            *lines, waiting = (waiting + piece).split(LINE_END)
            for line in lines:
                if is_settled or not (reply.calls or CALLS_MARK in line):
                    continue
                payload = await payload_in(line)
                choice = first_choice(payload)
                reply.note_calls(calls_in(choice, "delta"))
                has_failed = isinstance(payload, dict) and bool(payload.get("error"))
                has_ended = payload == DONE_MARK or bool(choice.get("finish_reason"))
                if reply.calls and has_ended and not has_failed:
                    open_reply(reply)
                is_settled = has_failed or has_ended
            yield piece


async def note_calls_of_a_whole(content: bytes, reply: GivenReply, open_reply) -> None:
    if CALLS_MARK not in content:
        return
    payload = await payload_in(DATA_PREFIX + content.replace(LINE_END, b" "))
    reply.note_calls(calls_in(first_choice(payload), "message"))
    if reply.calls:
        open_reply(reply)
