import asyncio
import contextlib
import json
from functools import cached_property

from capped_replies import ReplyTooLarge, parsed_json
from config import config
from error_scrubbing import saved_keys
from long_checks import MOST_CHARS_AT_ONCE
from openai_answers import DATA_PREFIX, TEXT_FIELDS

ERROR = "error"
ERROR_MARK = ERROR.encode()
KINDS_OF_AN_OBJECT = ("object", "type")
CHOICES = "choices"
WORDS_OF_THE_MODEL = frozenset({*TEXT_FIELDS, "tool_calls", "function_call"})
LINE_END = b"\n"
EVENT_END = b"\n\n"
EVENT_NAME = b"event:"


def _with_changed_texts(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {name: _with_changed_texts(part, change) for name, part in value.items()}
    return [_with_changed_texts(part, change) for part in value] if isinstance(value, list) else value


def _as_it_came(text: str) -> str:
    return text


def _is_an_error(answer: dict) -> bool:
    return any(answer.get(kind) == ERROR for kind in KINDS_OF_AN_OBJECT)


def _has_choices(answer) -> bool:
    return isinstance(answer, dict) and CHOICES in answer


def _changed_bytes(content: bytes, change) -> bytes:
    return change(content.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")


def _data_line(data: bytes) -> bytes:
    return DATA_PREFIX + b" " + data


def _data_of(line: bytes) -> bytes:
    return line[len(DATA_PREFIX):].strip()


def _names_an_error(event: bytes) -> bool:
    return any(line.startswith(EVENT_NAME) and ERROR_MARK in line.lower() for line in event.split(LINE_END))


class ErrorRelay:

    def __init__(self):
        self.is_inside_an_error = False

    @cached_property
    def keys(self):
        return saved_keys(config.data_dir)

    def _without_secrets(self, text: str) -> str:
        return self.keys.without_credentials(text)

    def _without_keys(self, text: str) -> str:
        return self.keys.without_keys(text)

    def _with_scrubbed_errors(self, answer, change, is_told_as_an_error: bool = False):
        if isinstance(answer, str):
            return change(answer)
        if isinstance(answer, list):
            return [self._with_scrubbed_errors(part, change) for part in answer]
        if not isinstance(answer, dict):
            return answer
        is_an_error = is_told_as_an_error or _is_an_error(answer)

        def part_to_pass_on(name: str, value):
            if ERROR in name.lower() or (is_an_error and name != CHOICES):
                return _with_changed_texts(value, self._without_secrets)
            return value if name in WORDS_OF_THE_MODEL else self._with_scrubbed_errors(value, change)

        return {name: part_to_pass_on(name, value) for name, value in answer.items()}

    def _scrubbed_answer(self, answer, is_told_as_an_error: bool):
        if _has_choices(answer):
            return self._with_scrubbed_errors(answer, _as_it_came, is_told_as_an_error)
        if is_told_as_an_error:
            return _with_changed_texts(answer, self._without_secrets)
        if isinstance(answer, list):
            return [self._scrubbed_answer(part, False) for part in answer]
        return self._with_scrubbed_errors(answer, self._without_keys)

    def without_keys_in_json(self, content: bytes, is_told_as_an_error: bool = False) -> bytes | None:
        try:
            answer = parsed_json(content)
        except (ReplyTooLarge, ValueError):
            return None
        if _has_choices(answer) and not is_told_as_an_error and ERROR_MARK not in content.lower():
            return content
        try:
            changed = self._scrubbed_answer(answer, is_told_as_an_error)
            return content if changed == answer else json.dumps(changed).encode()
        except RecursionError:
            return _changed_bytes(content, self._without_keys)

    def _without_keys_in_a_line(self, line: bytes, is_told_as_an_error: bool) -> bytes:
        if not line.startswith(DATA_PREFIX):
            return line
        data = _data_of(line)
        changed = self.without_keys_in_json(data, is_told_as_an_error)
        if changed is None:
            changed = _changed_bytes(data, self._without_secrets) if is_told_as_an_error else data
        return line if changed == data else _data_line(changed)

    def _without_keys_in_an_event(self, event: bytes, is_told_as_an_error: bool) -> bytes:
        lines = event.split(LINE_END)
        told = [_data_of(line) for line in lines if line.startswith(DATA_PREFIX)]
        if not told:
            return self.without_keys_in_json(event) or event
        joined = b"".join(told)
        changed = self.without_keys_in_json(joined, is_told_as_an_error) if len(told) > 1 else None
        if changed is None:
            return LINE_END.join(self._without_keys_in_a_line(line, is_told_as_an_error) for line in lines)
        if changed == joined:
            return event
        return LINE_END.join([line for line in lines if line and not line.startswith(DATA_PREFIX)] + [_data_line(changed)])

    def without_keys_in_a_piece(self, piece: bytes) -> bytes:
        events = piece.split(EVENT_END)
        goes_on = self.is_inside_an_error and not piece.startswith(LINE_END)
        are_errors = [_names_an_error(event) or (goes_on and position == 0) for position, event in enumerate(events)]
        self.is_inside_an_error = are_errors[-1] and bool(events[-1])
        return EVENT_END.join(map(self._without_keys_in_an_event, events, are_errors))


async def without_keys_in_errors(content: bytes) -> bytes:
    return await asyncio.to_thread(ErrorRelay().without_keys_in_json, content) or content


async def without_keys_in_streamed_errors(pieces):
    relay = ErrorRelay()
    async with contextlib.aclosing(pieces):
        async for piece in pieces:
            if len(piece) > MOST_CHARS_AT_ONCE:
                yield await asyncio.to_thread(relay.without_keys_in_a_piece, piece)
            else:
                yield relay.without_keys_in_a_piece(piece)
