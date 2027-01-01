import asyncio
import io
import json
import logging
import math
import sys

from fastapi import HTTPException

import content_screen
import remote_rules
from capped_replies import ReplyTooLarge
from long_checks import MOST_CHARS_IN_A_THREAD, TooLongToCheck, Turns, checked_apart
from model_failures import DETAIL, ERROR
from openai_answers import (DATA_PREFIX, DONE_MARK, event_payload, guarded_openai_whole, message_texts,
                            read_part_of_an_event)

logger = logging.getLogger(__name__)

SSE_EVENT_END = b"\n\n"
LINE_END = b"\n"
LEGACY_CALL_INDEX = -1
MINORS_KIND = "minors"
KEPT_BYTES_OF_A_CALL = 512
TOO_LONG_TO_CHECK_REQUEST = "This request is too long to be checked, so it was not sent."


def request_of(messages: list[dict]) -> str:
    return remote_rules.latest_request(messages)


def context_before(messages: list[dict]) -> str:
    first = remote_rules.first_unanswered(messages)
    return read_part([message for index, message in enumerate(messages)
                      if index < first or message.get("role") in content_screen.SYSTEM_ROLES])


def reply_context(messages: list[dict]) -> str:
    return read_part(messages)


def read_part(messages: list[dict]) -> str:
    return remote_rules.conversation_text(messages)[-content_screen.CONTEXT_CHARS:]


async def closer_look(model: str, messages: list[dict], said: str, context: str,
                      refuses_when_unsure: bool = False) -> str | None:
    try:
        rules = await remote_rules.rules_for(model, messages, said=said, may_be_unrestricted=True)
    except (HTTPException, ValueError, OSError) as error:
        logger.warning("minors closer look for %s: Arty did not answer (%s), only the plain under-18 signal is used",
                       model, type(error).__name__)
        return await checked_apart(content_screen.refused_without_arty, said, context, refuses_when_unsure)
    return rules.declined if rules.declined_kind == MINORS_KIND else None


local_verdict = content_screen.local_verdict


async def declined_request(model: str, messages: list[dict], arty_checks_it: bool = False) -> str | None:
    said = request_of(messages)
    if not said.strip():
        return None
    context = context_before(messages)
    unrestricted = remote_rules.is_unrestricted(model)
    wants_a_closer_look = not arty_checks_it and unrestricted
    refuses_when_certain = not arty_checks_it and not unrestricted
    try:
        refused, needs_arty = await checked_apart(local_verdict, said, context, wants_a_closer_look, refuses_when_certain)
        if refused:
            return content_screen.MINORS_REPLY
        if not needs_arty:
            return None
        return await closer_look(model, messages, said, context, refuses_when_certain)
    except TooLongToCheck:
        return TOO_LONG_TO_CHECK_REQUEST


async def checked_text(text: str, messages: list[dict]) -> str:
    try:
        return await checked_apart(content_screen.declined_reply, text, reply_context(messages), request_of(messages)) or text
    except TooLongToCheck:
        return content_screen.TOO_LONG_TO_CHECK_REPLY


async def checked_collected(model: str, messages: list[dict], reply) -> str:
    try:
        declined = await declined_request(model, messages)
    except BaseException:
        reply.close()
        raise
    if declined:
        reply.close()
        return declined
    return await checked_text(await reply, messages)


def openai_refusal_chunk(model: str) -> bytes:
    chunk = {"id": "chatcmpl-minors", "object": "chat.completion.chunk", "model": model,
             "choices": [{"index": 0, "delta": {"content": content_screen.REFUSAL_DELTA}, "finish_reason": "stop"}]}
    return b"data: " + json.dumps(chunk).encode() + SSE_EVENT_END + b"data: " + DONE_MARK + SSE_EVENT_END


async def payload_of(event: bytes):
    if len(event) <= MOST_CHARS_IN_A_THREAD:
        return event_payload(event)
    return await checked_apart(read_part_of_an_event, event)


async def line_payload(line: bytes):
    return await payload_of(line) if line.startswith(DATA_PREFIX) else None


class OpenAIStreamGuard:
    def __init__(self, context: str, request: str, guard: content_screen.ReplyGuard | None = None):
        self.guard = guard or content_screen.ReplyGuard(context, request)
        self.arguments: dict[int, io.StringIO] = {}
        self.argument_bytes = 0
        self.has_unread_calls = False
        self.held = bytearray()

    async def read(self, payload) -> tuple[bool, bool]:
        if not isinstance(payload, dict):
            return False, False
        holds = False
        for choice in payload.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            for text in message_texts(delta):
                if await content_screen.crosses_with(self.guard, text):
                    return True, False
            for call in delta.get("tool_calls") if isinstance(delta.get("tool_calls"), list) else []:
                holds = True
                function = call.get("function") if isinstance(call, dict) and isinstance(call.get("function"), dict) else {}
                index = call.get("index") if isinstance(call, dict) and isinstance(call.get("index"), int) else 0
                await self.add_arguments(index, function)
            if isinstance(delta.get("function_call"), dict):
                holds = True
                await self.add_arguments(LEGACY_CALL_INDEX, delta["function_call"])
        return False, holds

    async def add_arguments(self, index: int, function: dict):
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            self.keep_arguments(index, arguments)
        elif arguments is not None:
            self.keep_arguments(index, "\n" + await asyncio.to_thread(content_screen.call_arguments, {"function": function}))

    def keep_arguments(self, index: int, text: str):
        if index not in self.arguments:
            self.arguments[index] = io.StringIO()
            self.argument_bytes += KEPT_BYTES_OF_A_CALL + sys.getsizeof(index)
        self.arguments[index].write(text)
        self.argument_bytes += len(text.encode(errors="surrogatepass"))
        self.has_unread_calls = True

    def kept_bytes(self) -> int:
        return len(self.held) + self.argument_bytes

    async def calls_cross_the_line(self) -> bool:
        if self.arguments and not self.has_unread_calls:
            return await content_screen.ends_across_the_line(self.guard)
        self.has_unread_calls = False
        return await content_screen.calls_end_across_the_line(self.guard, *(kept.getvalue() for kept in self.arguments.values()))


def is_ending(payload) -> bool:
    return payload == DONE_MARK or (isinstance(payload, dict) and any(
        isinstance(choice, dict) and choice.get("finish_reason") for choice in payload.get("choices") or []))


TOLD_OF_A_FAILURE = (ERROR, DETAIL)


def upstream_error(payload) -> bytes | None:
    if not isinstance(payload, dict) or not payload.get("error"):
        return None
    return DATA_PREFIX + b" " + json.dumps({name: payload[name] for name in TOLD_OF_A_FAILURE if name in payload}).encode() + SSE_EVENT_END


async def failure_told_by(chunk: bytes) -> bytes | None:
    return upstream_error(await payload_of(chunk)) if chunk.startswith(DATA_PREFIX) else None


async def next_unit(pending: bytearray, line: bytes):
    pending += line + LINE_END
    payload = await line_payload(line)
    if payload is not None:
        return bytes(pending), payload
    if line.strip():
        return None
    return bytes(pending), await payload_of(bytes(pending))


async def passed_on(watch: OpenAIStreamGuard, data: bytes, payload) -> tuple[bool, list[bytes]]:
    if payload is None:
        if watch.held:
            watch.held += data
            return False, []
        return False, [data]
    ending = is_ending(payload)
    crossed, holds = await watch.read(payload)
    if ending and not crossed:
        crossed = await watch.calls_cross_the_line()
    if crossed:
        return True, []
    if (holds or watch.held) and not ending:
        watch.held += data
        return False, []
    released, watch.held = bytes(watch.held) + data, bytearray()
    return False, [released]


async def guarded_openai_stream(chunks, context: str, request: str, model: str, max_held_bytes: float = math.inf,
                                said_when_too_much_is_held: bytes = b"", said_when_a_call_is_cut: bytes = b""):
    waiting = b""
    pending = bytearray()
    turns = Turns()
    try:
        watch = OpenAIStreamGuard(context, request, await content_screen.made_apart(content_screen.ReplyGuard, context, request))
        async for chunk in chunks:
            if (waiting or pending) and (failure := await failure_told_by(chunk)):
                yield failure
                return
            *lines, waiting = (waiting + chunk.replace(b"\r\n", b"\n")).split(LINE_END)
            for line in lines:
                unit = await next_unit(pending, line)
                if unit is None:
                    continue
                pending = bytearray()
                if watch.held and (failure := upstream_error(unit[1])):
                    yield failure
                    return
                crossed, released = await passed_on(watch, *unit)
                await turns.give()
                if crossed:
                    yield openai_refusal_chunk(model)
                    return
                for data in released:
                    yield data
                if watch.kept_bytes() > max_held_bytes:
                    yield said_when_too_much_is_held
                    return
            if len(waiting) + len(pending) + watch.kept_bytes() > max_held_bytes:
                yield said_when_too_much_is_held
                return
        leftover = bytes(pending) + waiting
        if leftover:
            payload = await payload_of(leftover)
            if watch.held and (failure := upstream_error(payload)):
                yield failure
                return
            crossed, released = await passed_on(watch, leftover, payload)
            if crossed:
                yield openai_refusal_chunk(model)
                return
            for data in released:
                yield data
        if watch.held:
            if await watch.calls_cross_the_line():
                yield openai_refusal_chunk(model)
                return
            yield said_when_a_call_is_cut or bytes(watch.held)
    except ReplyTooLarge as error:
        logger.warning("a reply of %s was stopped: %s", model, error)
        yield said_when_too_much_is_held
    finally:
        await chunks.aclose()


async def checked_openai_whole(content: bytes, context: str, request: str) -> bytes:
    return await checked_apart(guarded_openai_whole, content, context, request)
