from __future__ import annotations

import hmac
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from api_key_manager import APIKeyManager
from ask_user import was_answered
from chat_session_store import is_the_start_of
from chat_stream import without_length_limit_note
from config import config
from plugin_turn import UNCHECKED_MESSAGE, PluginRun, Refusal, newest_user_message
from remote_rules import parsed_arguments, text_of, texts_in
from withheld_store import WithheldStore

USER_ROLE = "user"
ASSISTANT_ROLE = "assistant"
INSTRUCTING_ROLES = frozenset({"system", "developer"})
MARK_PURPOSE = b"withheld message"
OTHER_TEXTS = ("name", "refusal", "reasoning", "reasoning_content", "thinking")
OLDER_ONES_THAT_MAY_BE_GONE = 20
QUOTE_SIGN = ">"
QUOTE_SIGNS = "> "
IN_THE_INSTRUCTIONS = ("It stands in the system prompt of this chat, in the instructions of its project or in the tools of "
                       "the app: change it there, then send the message again.")
NamesOfFiles = Callable[[dict], list[str]]


def salt_of_this_installation() -> bytes:
    return hmac.digest(APIKeyManager(config.data_dir).get_or_create_key(), MARK_PURPOSE, "sha256")


def message_mark(salt: bytes, chat_id: str, place: str, text: str) -> str:
    return hmac.new(salt, json.dumps([chat_id, place, text.strip()]).encode(), "sha256").hexdigest()


def _seconds_of(message: dict) -> int | None:
    if isinstance(message.get("time"), int):
        return message["time"]
    try:
        return int(datetime.fromisoformat(message.get("created")).timestamp())
    except (TypeError, ValueError):
        return None


def _said_by_the_person(messages: list[dict]) -> list[tuple[int, str, list[str]]]:
    said, times_said = [], Counter()
    for index, message in enumerate(messages):
        if was_answered(message.get("question")):
            text, seconds = message["question"]["answer"], None
        elif message.get("role") == USER_ROLE:
            text, seconds = text_of(message.get("content")), _seconds_of(message)
        else:
            continue
        times_said[text.strip()] += 1
        said.append((index, text, times_said[text.strip()] if seconds is None else f"at {seconds}"))
    return [(index, text, [place] if isinstance(place, str) else _places_counted(place, times_said[text.strip()]))
            for index, text, place in said]


def _places_counted(number: int, times_said: int) -> list[str]:
    counted_when_older_ones_were_there = range(times_said + 1, times_said + 1 + OLDER_ONES_THAT_MAY_BE_GONE)
    return [f"#{count}" for count in (number, *counted_when_older_ones_were_there)]


class MarkedChat:

    def __init__(self, store: WithheldStore, chat_id: str = "", is_only_read: bool = False):
        self._store = store
        self._chat_id = chat_id
        self._is_only_read = is_only_read

    def require_readable_marks(self) -> None:
        if self._chat_id:
            self._store.marks(self._chat_id)

    def _marks_in(self, messages: list[dict]) -> dict[int, list[str]]:
        salt = salt_of_this_installation()
        return {index: [message_mark(salt, self._chat_id, place, text) for place in places]
                for index, text, places in _said_by_the_person(messages)}

    def _held_marks_in(self, messages: list[dict]) -> dict[int, list[str]]:
        held = self._store.marks(self._chat_id) if self._chat_id else None
        if not held:
            return {}
        found = {index: [mark for mark in marks if mark in held] for index, marks in self._marks_in(messages).items()}
        return {index: marks for index, marks in found.items() if marks}

    def messages_that_may_leave(self, messages: list[dict], refused: frozenset[int] = frozenset()) -> list[dict]:
        stopped = refused | self._held_marks_in(messages).keys()
        left_out = _left_out(messages, stopped) if stopped else ()
        return [message for index, message in enumerate(messages) if index not in left_out]

    def holds_back(self, texts: list[str], messages: list[dict]) -> bool:
        leaving = self.messages_that_may_leave(messages)
        held = [message for message in messages if not any(message is other for other in leaving)]
        return bool({text.strip() for text in texts if text.strip()} & (_words_of(held) - _words_of(leaving)))

    def title_that_may_leave(self, title: str, messages: list[dict]) -> str:
        held = [messages[index] for index in self._held_marks_in(messages)]
        shown = [text for message in held for text in (text_of(message.get("content")), message.get("display"))]
        return "" if any(title and isinstance(text, str) and is_the_start_of(title, text) for text in shown) else title

    def pass_marks_to(self, copied_chat_id: str, messages: list[dict]) -> None:
        held = self._held_marks_in(messages)
        if not held:
            return
        copied = MarkedChat(self._store, copied_chat_id)._marks_in(messages)
        plugins = self._store.marks(self._chat_id)
        for index, marks in held.items():
            self._store.withhold(copied_chat_id, copied[index][0], plugins[marks[0]])

    def withhold(self, messages: list[dict], index: int, refusal: Refusal) -> None:
        if self._chat_id and refusal.plugin_id and not self._is_only_read:
            self._store.withhold(self._chat_id, self._marks_in(messages)[index][0], refusal.plugin_id)

    def release(self, messages: list[dict], index: int) -> None:
        if self._is_only_read:
            return
        for mark in self._held_marks_in(messages).get(index, []):
            self._store.release(self._chat_id, mark)


def _words_of(messages: list[dict]) -> set[str]:
    answers = [message["question"]["answer"] for message in messages if was_answered(message.get("question"))]
    shown = [without_length_limit_note(text) for message in messages
             for text in (text_of(message.get("content")), message.get("display")) if isinstance(text, str)]
    return {text.strip() for text in (*answers, *shown)}


def unquoted(text: str) -> list[str]:
    return [line.lstrip(QUOTE_SIGNS) for line in text.split("\n") if line.startswith(QUOTE_SIGN)]


def _text_that_leaves(message: dict, names_of_files: NamesOfFiles) -> str:
    text = text_of(message.get("content"))
    question = message.get("question")
    answered = [question["question"], question["answer"]] if was_answered(question) else []
    calls = [told for call in message.get("tool_calls") or [] if isinstance(call, dict) and isinstance(call.get("function"), dict)
             for told in (call["function"].get("name"), *texts_in(parsed_arguments(call["function"].get("arguments"))))]
    others = [message.get(name) for name in OTHER_TEXTS]
    return "\n".join(told for told in (text, *unquoted(text), *answered, *calls, *others, *names_of_files(message))
                     if isinstance(told, str))


def _no_files(message: dict) -> list[str]:
    return []


def _left_out(messages: list[dict], stopped: frozenset[int]) -> set[int]:
    left_out, exchange, rest_is_out = set(), [], False
    for index, message in enumerate(messages):
        if message.get("role") in INSTRUCTING_ROLES:
            continue
        if message.get("role") == USER_ROLE:
            exchange, rest_is_out = [], index in stopped
        else:
            exchange.append(index)
            rest_is_out = rest_is_out or index in stopped
        if rest_is_out:
            left_out.update((*exchange, index))
        if not message.get("tool_calls") and message.get("role") == ASSISTANT_ROLE:
            exchange = []
    return left_out


@dataclass(frozen=True)
class CheckedConversation:
    messages: list[dict]
    withheld: list[str] = field(default_factory=list)
    refusal: Refusal | None = None


async def checked_conversation(messages: list[dict], plugins: PluginRun, chat: MarkedChat, instructions: str = "",
                               names_of_files: NamesOfFiles = _no_files) -> CheckedConversation:
    chat.require_readable_marks()
    refusals = await _refusals(messages, plugins, names_of_files, instructions)
    newest = newest_user_message(messages)
    if newest is not None and refusals[newest]:
        chat.withhold(messages, newest, refusals[newest])
        return CheckedConversation([], [text_of(messages[newest].get("content"))], refusals[newest])
    standing = _refused_whatever_is_asked(messages, refusals, newest)
    if standing:
        return CheckedConversation([], refusal=standing)
    if newest is not None:
        chat.release(messages, newest)
    waiting = [index for index in _unanswered_before(messages, newest) if refusals[index]]
    for index in waiting:
        chat.withhold(messages, index, refusals[index])
    return CheckedConversation(_allowed(messages, refusals, chat), [text_of(messages[index].get("content")) for index in waiting])


async def what_may_leave(messages: list[dict], plugins: PluginRun, chat: MarkedChat) -> list[dict]:
    return _allowed(messages, await _refusals(messages, plugins, _no_files), chat)


async def _refusals(messages: list[dict], plugins: PluginRun, names_of_files: NamesOfFiles,
                    instructions: str = "") -> list[Refusal | None]:
    return await plugins.refusals_of([*(_text_that_leaves(message, names_of_files) for message in messages), instructions])


def _allowed(messages: list[dict], refusals: list[Refusal | None], chat: MarkedChat) -> list[dict]:
    return chat.messages_that_may_leave(messages, frozenset(index for index in range(len(messages)) if refusals[index]))


def _refused_whatever_is_asked(messages: list[dict], refusals: list[Refusal | None], newest: int | None) -> Refusal | None:
    if refusals[-1]:
        was_checked = refusals[-1].reason != UNCHECKED_MESSAGE
        return replace(refusals[-1], reason=f"{refusals[-1].reason} {IN_THE_INSTRUCTIONS}") if was_checked else refusals[-1]
    since_the_newest = [] if newest is None else range(newest + 1, len(messages))
    instructing = [index for index, message in enumerate(messages) if message.get("role") in INSTRUCTING_ROLES]
    return next((refusals[index] for index in (*since_the_newest, *instructing) if refusals[index]), None)


def _unanswered_before(messages: list[dict], newest: int | None) -> list[int]:
    waiting = []
    for index in reversed(range(newest or 0)):
        if messages[index].get("role") != USER_ROLE:
            break
        waiting.append(index)
    return waiting
