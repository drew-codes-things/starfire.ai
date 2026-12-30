from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone

from atomic_io import (StoreHasWrongShape, atomic_write_json, json_kept_in_place, lock_for, read_json_store,
                       set_aside_copies_of)
from attachments import AttachmentStore
from writable_text import holds_lone_surrogate, require_writable

logger = logging.getLogger(__name__)

CHANNELS_SUBDIR = "channels"
STATE_FILE = "channel.json"
MESSAGES_SUBDIR = "messages"
FILES_SUBDIR = "files"
DELETED_SUFFIX = ".deleted"
CHANNEL_ID = re.compile(r"[0-9a-f]{32}")
MESSAGES_FILE = re.compile(r"([0-9]+)\.json")
MESSAGES_PER_FILE = 100
SPARE_MESSAGE_FILES = 1
HALF_WRITTEN_FILES = ".*.tmp"
REPAIR_CHANNEL = "repair this file or remove the folder it is in"
DAMAGED_DOCUMENT = "(this document was left out, because it holds damaged characters)"
KEPT_CHANGES = 500
MESSAGES_SHOWN = 50
FILES_READ_PER_PART = 10
UNREAD_CAP = 99
REPEAT_WINDOW = 200
LEFT, REMOVED = "left", "removed"
OWNER, MODERATOR, MEMBER = "owner", "moderator", "member"
FROM_MEMBER, FROM_MODEL = "member", "model"
WRITING, DONE, FAILED, HELD_BACK = "writing", "done", "failed", "held back"
WHOLE_CHANNEL = 0


class NoSuchChannel(LookupError):
    pass


class ChannelIsShared(Exception):
    pass


def is_channel_state(path: str) -> bool:
    folder, name = os.path.split(path)
    return name == STATE_FILE and os.path.basename(os.path.dirname(folder)) == CHANNELS_SUBDIR


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Channel:
    id: str
    name: str
    owner: str = ""
    topic: str = ""
    open: bool = False
    moderators: list[str] = field(default_factory=list)
    members: dict[str, int] = field(default_factory=dict)
    roles: dict[str, int] = field(default_factory=dict)
    out: dict[str, str] = field(default_factory=dict)
    endpoint_id: str = ""
    model: str = ""
    model_name: str = ""
    instructions: str = ""
    created: str = ""
    last_id: int = 0
    change: int = 0
    last_used: str = ""
    changes: list[list[int]] = field(default_factory=list)

    def holds(self, user) -> bool:
        if user is None:
            return False
        return user.id in self.members or (user.role in self.roles and user.id not in self.out)

    def standing_of(self, user_id: str) -> str:
        if user_id == self.owner:
            return OWNER
        return MODERATOR if user_id in self.moderators else MEMBER

    def others_than(self, user_id: str, accounts: list) -> list:
        return [account for account in accounts if account.id != user_id and self.holds(account)]

    def joined_at(self, user) -> int:
        return self.members.get(user.id, self.roles.get(user.role, 0))

    def note_change(self, message_id: int = WHOLE_CHANNEL) -> None:
        self.change += 1
        self.changes = [*self.changes, [self.change, message_id]][-KEPT_CHANGES:]

    def changed_since(self, since: int) -> list[int] | None:
        if since > self.change or since < self.change - len(self.changes):
            return None
        return sorted({message_id for change, message_id in self.changes if change > since})

    def add_member(self, user_id: str) -> None:
        self.members.setdefault(user_id, self.last_id)
        self.out.pop(user_id, None)

    def make_owner(self, user_id: str) -> None:
        self.owner = user_id
        self.moderators = [name for name in self.moderators if name != user_id]
        self.add_member(user_id)
        self.note_change()

    def drop_member(self, user_id: str, why: str) -> None:
        self.members.pop(user_id, None)
        self.moderators = [name for name in self.moderators if name != user_id]
        self.out[user_id] = why


@dataclass
class Message:
    id: int
    author: str
    text: str = ""
    kind: str = FROM_MEMBER
    created: str = ""
    edited: str = ""
    deleted: bool = False
    thread: int = 0
    replies: list[int] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    documents: list[dict] = field(default_factory=list)
    key: str = ""
    state: str = DONE
    model: str = ""
    note: str = ""
    answers: int = 0

    def clear(self) -> None:
        self.text, self.files, self.documents, self.note, self.edited = "", [], [], "", ""
        self.deleted = True

    def holds_words(self, words: list[str]) -> bool:
        names = [entry.get("name", "") for entry in [*self.files, *self.documents]]
        held = "\n".join([self.text, *names]).casefold()
        return not self.deleted and all(word in held for word in words)


def _made_from(kind, item: dict):
    known = {entry.name for entry in fields(kind)}
    return kind(**{name: value for name, value in item.items() if name in known})


def _is_text(value) -> bool:
    return isinstance(value, str)


def _is_named(value) -> bool:
    return _is_text(value) and bool(value)


def _is_count(value) -> bool:
    return type(value) is int and value >= 0


def _is_change(value) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(map(_is_count, value))


def _is_list_of(fits: Callable) -> Callable:
    return lambda value: isinstance(value, list) and all(map(fits, value))


def _is_map_to(fits: Callable) -> Callable:
    return lambda value: isinstance(value, dict) and all(map(fits, value.values()))


CHANNEL_SHAPE = {
    "name": _is_named, "owner": _is_named, "topic": _is_text, "open": lambda value: isinstance(value, bool),
    "moderators": _is_list_of(_is_text), "members": _is_map_to(_is_count), "roles": _is_map_to(_is_count),
    "out": _is_map_to(_is_text), "endpoint_id": _is_text, "model": _is_text, "model_name": _is_text,
    "instructions": _is_text, "created": _is_text, "last_id": _is_count, "change": _is_count,
    "last_used": _is_text, "changes": _is_list_of(_is_change),
}


_is_list_of_files = _is_list_of(lambda held: isinstance(held, dict) and _is_text(held.get("id")) and _is_text(held.get("name")))
_is_list_of_documents = _is_list_of(
    lambda held: isinstance(held, dict) and _is_text(held.get("name")) and _is_text(held.get("text")))
MESSAGE_SHAPE = {
    "id": _is_count, "author": _is_text, "text": _is_text, "kind": _is_text, "created": _is_text, "edited": _is_text,
    "deleted": lambda value: isinstance(value, bool), "thread": _is_count, "replies": _is_list_of(_is_count),
    "files": _is_list_of_files, "documents": _is_list_of_documents, "key": _is_text, "state": _is_text, "model": _is_text,
    "note": _is_text, "answers": _is_count,
}
UNSET_PARTS = {name: value for name, value in asdict(Message(id=0, author="")).items() if name not in ("id", "author")}


def _write(path: str, data) -> None:
    require_writable(data)
    atomic_write_json(path, data)


def readable_document(document):
    if not holds_lone_surrogate(document):
        return document
    name = document.get("name") if isinstance(document, dict) else ""
    is_shown = _is_named(name) and not holds_lone_surrogate(name)
    return {"name": name if is_shown else "document", "text": DAMAGED_DOCUMENT}


def without_damaged_documents(item):
    if not isinstance(item, dict) or not isinstance(item.get("documents"), list):
        return item
    return {**item, "documents": [readable_document(document) for document in item["documents"]]}


def _require_messages(stored: list) -> None:
    for item in stored:
        wrong = [name for name, fits in MESSAGE_SHAPE.items() if not fits(item.get(name, UNSET_PARTS.get(name)))]
        if wrong:
            raise StoreHasWrongShape(f"these parts of a message are missing or wrong: {', '.join(wrong)}")


def _messages_from(stored: list) -> list[Message]:
    kept = [item for item in stored if isinstance(item, dict)]
    if holds_lone_surrogate(kept):
        kept = [without_damaged_documents(item) for item in kept]
        if holds_lone_surrogate(kept):
            raise StoreHasWrongShape("a message in it holds half of a character")
    _require_messages(kept)
    return [_made_from(Message, item) for item in kept]


def _whole_messages(text: str) -> Iterator[dict]:
    decoder, position = json.JSONDecoder(), text.find("{")
    while position >= 0:
        try:
            item, end = decoder.raw_decode(text, position)
        except (ValueError, RecursionError):
            position = text.find("{", position + 1)
            continue
        if _is_count(item.get("id")):
            yield item
        position = text.find("{", end)


def _is_nobodys(item: dict, known: set[str]) -> bool:
    return not isinstance(item.get("author"), str) or item["author"] not in known


def _without_author(item: dict) -> dict:
    return {**item, "author": "", "key": ""}


def _holds_no_words_of_a_member(item: dict) -> bool:
    return item.get("kind") == FROM_MODEL or not any(item.get(part) for part in ("text", "files", "documents"))


def _authors_in(path: str) -> list[str]:
    with open(path, encoding="utf-8", errors="replace") as handle:
        return [item["author"] for item in _whole_messages(handle.read()) if item.get("author")]


def _is_the_text_of(messages: list[dict], text: str) -> bool:
    try:
        return json.loads(text) == messages
    except (ValueError, RecursionError):
        return False


def _channel_from(item: dict, channel_id: str, highest_last_id: int) -> Channel:
    if holds_lone_surrogate(item):
        raise StoreHasWrongShape("a text in it holds half of a character")
    try:
        channel = _made_from(Channel, item)
    except TypeError as error:
        raise StoreHasWrongShape(f"it lacks a part of the channel ({error})") from error
    wrong = [name for name, fits in CHANNEL_SHAPE.items() if not fits(getattr(channel, name))]
    if channel.id != channel_id:
        wrong.append("id")
    if "last_id" not in wrong and channel.last_id > highest_last_id:
        wrong.append("last_id")
    if wrong:
        raise StoreHasWrongShape(f"these parts of the channel are missing or wrong: {', '.join(wrong)}")
    return channel


class OpenChannel:

    def __init__(self, store: "ChannelStore", channel: Channel):
        self.store = store
        self.channel = channel
        self.touched: dict[int, dict[int, Message]] = {}

    def _file_of(self, number: int) -> dict[int, Message]:
        if number not in self.touched:
            self.touched[number] = {message.id: message for message in self.store.messages_in(self.channel, number)}
        return self.touched[number]

    def message(self, message_id: int) -> Message | None:
        if not 0 < message_id <= self.channel.last_id:
            return None
        return self._file_of(file_number(message_id)).get(message_id)

    def changed(self, message: Message) -> None:
        self.channel.note_change(message.id)

    def add(self, message: Message) -> Message:
        listed = self._file_of(file_number(self.channel.last_id + 1))
        self.channel.last_id += 1
        message.id, message.created = self.channel.last_id, now_text()
        self.channel.last_used = message.created
        listed[message.id] = message
        self.changed(message)
        root = self.message(message.thread) if message.thread else None
        if root:
            root.replies.append(message.id)
            self.changed(root)
        return message

    def posted_before(self, author: str, key: str) -> Message | None:
        oldest = max(0, self.channel.last_id - REPEAT_WINDOW)
        return next((message for message_id in range(self.channel.last_id, oldest, -1)
                     if (message := self.message(message_id)) and message.author == author and message.key == key),
                    None) if key else None

    def edit(self, message: Message, text: str) -> None:
        message.text, message.edited = text, now_text()
        self.changed(message)

    def clear(self, message: Message) -> None:
        for held in message.files:
            self.store.files_of(self.channel.id, message.author).remove(held["id"])
        message.clear()
        self.changed(message)

    def write_messages(self) -> None:
        for number in sorted(self.touched, reverse=True):
            self.store.write_messages(self.channel, number, self.touched[number])

    def write(self) -> None:
        self.write_messages()
        self.store.write_state(self.channel)


def file_number(message_id: int) -> int:
    return (message_id - 1) // MESSAGES_PER_FILE


class ChannelStore:

    def __init__(self, data_dir: str):
        self.root = os.path.join(data_dir, CHANNELS_SUBDIR)

    def _folder(self, channel_id: str) -> str:
        if not CHANNEL_ID.fullmatch(channel_id or ""):
            raise NoSuchChannel(channel_id)
        return os.path.join(self.root, channel_id)

    def _state_path(self, channel_id: str) -> str:
        return os.path.join(self._folder(channel_id), STATE_FILE)

    def _messages_path(self, channel_id: str, number: int) -> str:
        return os.path.join(self._folder(channel_id), MESSAGES_SUBDIR, f"{number}.json")

    def ids(self) -> list[str]:
        if not os.path.isdir(self.root):
            return []
        return sorted(name for name in os.listdir(self.root) if CHANNEL_ID.fullmatch(name))

    def get(self, channel_id: str) -> Channel:
        path = self._state_path(channel_id)
        try:
            return json_kept_in_place(path, dict,
                                      lambda item: _channel_from(item, channel_id, self._highest_last_id(channel_id)))
        except FileNotFoundError as error:
            raise NoSuchChannel(channel_id) from error

    def _message_files(self, channel_id: str) -> list[int]:
        folder = os.path.join(self._folder(channel_id), MESSAGES_SUBDIR)
        names = os.listdir(folder) if os.path.isdir(folder) else []
        return sorted({int(named[1]) for name in names if (named := MESSAGES_FILE.match(name))})

    def _highest_last_id(self, channel_id: str) -> int:
        newest = max(self._message_files(channel_id), default=-1)
        return (newest + 1 + SPARE_MESSAGE_FILES) * MESSAGES_PER_FILE

    def damaged_ids(self) -> list[str]:
        damaged = []
        for channel_id in self.ids():
            try:
                self.get(channel_id)
            except NoSuchChannel:
                continue
            except OSError:
                damaged.append(channel_id)
        return damaged

    def ids_without_state(self) -> list[str]:
        return [channel_id for channel_id in self.ids()
                if not os.path.exists(self._state_path(channel_id)) and self._message_files(channel_id)]

    def readable(self) -> Iterator[Channel]:
        for channel_id in self.ids():
            try:
                yield self.get(channel_id)
            except NoSuchChannel:
                continue
            except OSError as error:
                logger.warning("channel %s was left out, its file could not be opened: %s", channel_id, error)

    def owned_by(self, user_id: str) -> list[Channel]:
        return [channel for channel in self.readable() if channel.owner == user_id]

    def held_by(self, user) -> list[Channel]:
        return [channel for channel in self.readable() if channel.holds(user)]

    def create(self, channel: Channel) -> Channel:
        channel.id, channel.created = uuid.uuid4().hex, now_text()
        channel.add_member(channel.owner)
        channel.note_change()
        with lock_for(self._state_path(channel.id)):
            os.makedirs(os.path.join(self._folder(channel.id), MESSAGES_SUBDIR))
            self.write_state(channel)
        return channel

    @contextmanager
    def changing(self, channel_id: str) -> Iterator[OpenChannel]:
        with lock_for(self._state_path(channel_id)):
            opened = OpenChannel(self, self.get(channel_id))
            before = opened.channel.change
            yield opened
            if opened.channel.change != before:
                opened.write()

    def close(self, channel_id: str) -> str:
        folder = self._folder(channel_id)
        closed = f"{channel_id}.{uuid.uuid4().hex}{DELETED_SUFFIX}"
        with lock_for(self._state_path(channel_id)):
            if not os.path.isdir(folder):
                raise NoSuchChannel(channel_id)
            os.rename(folder, os.path.join(self.root, closed))
        return closed

    def delete(self, channel_id: str) -> None:
        with suppress(NoSuchChannel):
            self.remove_closed(self.close(channel_id))

    def remove_if_empty(self, channel_id: str) -> None:
        folder = self._folder(channel_id)
        with lock_for(self._state_path(channel_id)):
            holds_files = any(names for _, _, names in os.walk(folder))
            if not holds_files:
                shutil.rmtree(folder, ignore_errors=True)

    def closed(self) -> list[str]:
        names = os.listdir(self.root) if os.path.isdir(self.root) else []
        return sorted(name for name in names if name.endswith(DELETED_SUFFIX))

    def remove_closed(self, name: str) -> None:
        path = os.path.join(self.root, name)
        with lock_for(self.root):
            if os.path.isdir(path):
                shutil.rmtree(path)

    def clear_deleted(self) -> None:
        for name in self.closed():
            try:
                self.remove_closed(name)
            except OSError as error:
                logger.warning("what is left of the deleted channel %s could not be removed: %s", name, error)

    def write_state(self, channel: Channel) -> None:
        _write(self._state_path(channel.id), asdict(channel))

    def write_messages(self, channel: Channel, number: int, listed: dict[int, Message]) -> None:
        os.makedirs(os.path.dirname(self._messages_path(channel.id, number)), exist_ok=True)
        _write(self._messages_path(channel.id, number), [asdict(listed[key]) for key in sorted(listed)])

    def _stored_messages(self, channel_id: str, number: int) -> list[Message]:
        return read_json_store(self._messages_path(channel_id, number), list, _messages_from) or []

    def messages_in(self, channel: Channel, number: int) -> list[Message]:
        known = [message for message in self._stored_messages(channel.id, number) if 0 < message.id <= channel.last_id]
        for message in known:
            message.replies = [reply for reply in message.replies if reply <= channel.last_id]
        return known

    def newest_first(self, channel: Channel, before: int = 0) -> Iterator[Message]:
        newest = min(before - 1, channel.last_id) if before else channel.last_id
        for number in range(file_number(newest) if newest > 0 else -1, -1, -1):
            for message in reversed(self.messages_in(channel, number)):
                if message.id <= newest:
                    yield message

    def message(self, channel: Channel, message_id: int) -> Message | None:
        found = self.some(channel, [message_id])
        return found[0] if found else None

    def some(self, channel: Channel, message_ids: list[int]) -> list[Message]:
        wanted = {message_id for message_id in message_ids if 0 < message_id <= channel.last_id}
        return [message for number in sorted({file_number(message_id) for message_id in wanted})
                for message in self.messages_in(channel, number) if message.id in wanted]

    def part(self, channel: Channel, before: int = 0) -> tuple[list[Message], int]:
        found, oldest = [], (min(before, channel.last_id + 1) if before else channel.last_id + 1)
        last_read_id = max(0, (file_number(max(oldest - 1, 1)) - FILES_READ_PER_PART + 1) * MESSAGES_PER_FILE)
        for message in self.newest_first(channel, oldest) if oldest > 1 else ():
            if message.id <= last_read_id:
                return found[::-1], last_read_id + 1
            oldest = message.id
            if not message.thread:
                found.append(message)
            if len(found) == MESSAGES_SHOWN:
                return found[::-1], oldest if oldest > 1 else 0
        return found[::-1], 0

    def thread_part(self, channel: Channel, root: Message, before: int = 0) -> tuple[list[Message], int]:
        earlier = [reply for reply in root.replies if not before or reply < before]
        shown = earlier[-MESSAGES_SHOWN:]
        replies = [message for message in self.some(channel, shown) if message.thread == root.id]
        return replies, shown[0] if len(earlier) > len(shown) else 0

    def unread(self, channel: Channel, user_id: str, read: int) -> int:
        oldest = max(read, channel.last_id - 2 * UNREAD_CAP)
        numbers = range(file_number(oldest + 1), file_number(channel.last_id) + 1) if channel.last_id > oldest else ()
        waiting = sum(1 for number in numbers for message in self.messages_in(channel, number)
                      if message.id > oldest and not message.deleted
                      and not (message.author == user_id and message.kind == FROM_MEMBER))
        return min(waiting, UNREAD_CAP)

    def files_of(self, channel_id: str, user_id: str) -> AttachmentStore:
        return AttachmentStore(os.path.join(self._folder(channel_id), FILES_SUBDIR, user_id))

    def _uploads(self, channel_id: str) -> list[str]:
        folder = os.path.join(self._folder(channel_id), FILES_SUBDIR)
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def used_bytes(self, user_id: str) -> int:
        return sum(self.files_of(channel_id, user_id).used_bytes() for channel_id in self.ids()
                   if user_id in self._uploads(channel_id))

    def prune_files(self) -> int:
        damaged = self.damaged_ids()
        return sum(self.files_of(channel_id, user_id).prune() for channel_id in self.ids() if channel_id not in damaged
                   for user_id in self._uploads(channel_id))

    def _forget_messages_of(self, opened: OpenChannel, user_id: str, accounts: list) -> None:
        for number in self._message_files(opened.channel.id):
            self._drop_posts_cut_by_a_crash(opened.channel, number, user_id)
            for message in self.messages_in(opened.channel, number):
                if message.author != user_id:
                    continue
                held = opened.message(message.id)
                if held.kind == FROM_MEMBER:
                    held.clear()
                held.author, held.key = "", ""
                opened.changed(held)
        self._forget_beside_the_files(opened.channel.id, {account.id for account in accounts} - {user_id})

    def _drop_posts_cut_by_a_crash(self, channel: Channel, number: int, user_id: str) -> None:
        if any(message.id > channel.last_id and message.author == user_id
               for message in self._stored_messages(channel.id, number)):
            self.write_messages(channel, number, {message.id: message for message in self.messages_in(channel, number)})

    def _forget_beside_the_files(self, channel_id: str, others: set[str]) -> None:
        folder = self._folder(channel_id)
        for place in (folder, os.path.join(folder, MESSAGES_SUBDIR)):
            for half_written in glob.glob(os.path.join(glob.escape(place), HALF_WRITTEN_FILES)):
                os.remove(half_written)
        for number in self._message_files(channel_id):
            for aside in set_aside_copies_of(self._messages_path(channel_id, number)):
                self._forget_in_a_damaged_file(aside, others)

    def _forget_in_a_damaged_file(self, path: str, others: set[str]) -> None:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        kept = [_without_author(item) if _is_nobodys(item, others) else item for item in _whole_messages(text)
                if not _is_nobodys(item, others) or _holds_no_words_of_a_member(item)]
        if _is_the_text_of(kept, text):
            return
        atomic_write_json(path, kept)
        logger.warning("the words of a deleted account were taken out of %s, which keeps %d whole messages", path, len(kept))

    def _forget_without_state(self, channel_id: str, user_id: str, accounts: list) -> None:
        opened = OpenChannel(self, Channel(id=channel_id, name="", last_id=self._highest_last_id(channel_id)))
        self._forget_messages_of(opened, user_id, accounts)
        opened.write_messages()
        if self._was_only_of(channel_id, user_id, accounts) and not self._holds_something_of_others(opened.channel, user_id):
            self.delete(channel_id)

    def _was_only_of(self, channel_id: str, user_id: str, accounts: list) -> bool:
        path = self._state_path(channel_id)
        copies = sorted(set_aside_copies_of(path))
        return bool(copies) and not os.path.lexists(path) and self._held_nobody_else(copies[-1], user_id, accounts)

    def _holds_something_of_others(self, channel: Channel, user_id: str) -> bool:
        numbers = self._message_files(channel.id)
        return (bool(set(self._uploads(channel.id)) - {user_id})
                or any(message.author for number in numbers for message in self.messages_in(channel, number))
                or any(_authors_in(aside) for number in numbers
                       for aside in set_aside_copies_of(self._messages_path(channel.id, number))))

    def _held_nobody_else(self, state_copy: str, user_id: str, accounts: list) -> bool:
        try:
            with open(state_copy, encoding="utf-8") as handle:
                item = json.load(handle)
        except (OSError, ValueError, RecursionError):
            return False
        if not isinstance(item, dict) or item.get("owner") != user_id:
            return False
        people = {name: item.get(name) for name in ("members", "roles", "out")}
        if not all(isinstance(held, dict) for held in people.values()):
            return False
        return not Channel(id="", name="", owner=user_id, **people).others_than(user_id, accounts)

    def _has_a_usable_state(self, channel_id: str) -> bool:
        path = self._state_path(channel_id)
        try:
            return read_json_store(path, dict, lambda item: _channel_from(
                item, channel_id, self._highest_last_id(channel_id))) is not None
        except OSError as error:
            logger.warning("channel %s goes on without its file, which could not be opened: %s", channel_id, error)
            return False

    def forget_account(self, user_id: str, accounts: list) -> list[str]:
        self.clear_deleted()
        touched, failures = [], []
        for channel_id in self.ids():
            try:
                if self._forget_account_in(channel_id, user_id, accounts):
                    touched.append(channel_id)
            except OSError as error:
                logger.error("the words of account %s could not be removed from channel %s: %s", user_id, channel_id, error)
                failures.append(error)
        if failures:
            raise failures[0]
        return touched

    def _forget_account_in(self, channel_id: str, user_id: str, accounts: list) -> bool:
        is_touched = False
        with lock_for(self._state_path(channel_id)):
            if self._has_a_usable_state(channel_id):
                with self.changing(channel_id) as opened:
                    is_touched = self._forget_in(opened, user_id, accounts)
            else:
                self._forget_without_state(channel_id, user_id, accounts)
            uploads = os.path.join(self._folder(channel_id), FILES_SUBDIR, user_id)
            if os.path.isdir(uploads):
                shutil.rmtree(uploads)
        return is_touched

    def _forget_in(self, opened: OpenChannel, user_id: str, accounts: list) -> bool:
        channel, before = opened.channel, opened.channel.change
        if channel.owner == user_id:
            if channel.others_than(user_id, accounts):
                raise ChannelIsShared(channel.id)
            self.delete(channel.id)
            return True
        self._forget_messages_of(opened, user_id, accounts)
        if user_id in channel.members or user_id in channel.out:
            channel.drop_member(user_id, LEFT)
            channel.out.pop(user_id)
            channel.note_change()
        return channel.change != before
