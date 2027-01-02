from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

import access
import account_work
import auth_routes
import channel_live
import channel_owners
import channel_rules
import channel_talk
import chat_context
import permissions
import routes
import thread_routes
import user_data
from attachments import AttachmentError, safe_name
from auto_model import AUTO
from channel_marks import Mark
from channel_store import (DONE, FAILED, FROM_MEMBER, FROM_MODEL, HELD_BACK, LEFT, MODERATOR, OWNER,
                           REMOVED, WHOLE_CHANNEL, WRITING, Channel, ChannelStore, Message, NoSuchChannel, OpenChannel,
                           file_number, without_damaged_documents)
from chat_stream import _sse_line, fixed_context_for
from config import config
from generation_quota import MinuteLimit
from model_failures import ModelFailed
from reply_runs import ChatIsBusy, ReplyRun, TooManyReplies
from writable_text import WritableBody, holds_unseen, refuse_unwritable

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/channels")

MAX_NAME_CHARS = 80
MAX_TOPIC_CHARS = 500
MAX_MESSAGE_CHARS = 16_000
MAX_FILES = 10
MAX_DOCUMENT_NAME_CHARS = 200
MAX_KEY_CHARS = 64
MAX_OWNED = 50
MAX_MEMBERS = 500
MAX_FOUND = 50
MAX_SEARCH_CHARS = 200
MESSAGES_SEARCHED = 20_000
EXPORT_PIECE_CHARS = 64_000
MESSAGES_TOLD = 200
MAX_CANDIDATES = 50
VISIBLE_CATEGORIES = frozenset("LNPS")
ANSWER_NEEDS = frozenset({permissions.CHAT, permissions.USE_CHANNELS})
UNKNOWN_CHANNEL = "there is no such channel"
UNKNOWN_MESSAGE = "there is no such message"
ONLY_THE_OWNER = "only the owner of this channel may do that"
ONLY_MODERATORS = "only the owner and the moderators of this channel may do that"
OWNER_STAYS = "the owner cannot leave or be removed; make someone else the owner first"
WAS_REMOVED = "you were removed from this channel; its owner or a moderator can add you again"
MESSAGE_IS_GONE = "that message was deleted"
NOT_YOURS = "you can only change your own messages"
NO_CHAT = "your role does not allow asking a model"
OWN_TOOLS = "that model brings its own memory and tools, so it cannot answer in a channel; pick another model"
NO_CONNECTION = "the model of this channel is not available any more; its owner can pick another one"
STOPPED = "the answer was stopped"
BROKE_OFF = "the answer broke off"
COULD_NOT_ANSWER = "the model could not answer"
HELD_BACK_EVENT = "held_back"
MODEL_FAILED_EVENT = "model_failed"
LEFT_OUT_OF_EXPORT = ("the data file of this channel is missing or damaged, so starfire cannot tell whether you are in it "
                      "and left it out; ask an admin")
MESSAGES_LEFT_OUT = "some messages of this channel could not be read, so they are missing here; ask an admin"

message_limit = MinuteLimit()
answers_being_written: dict[tuple[str, int], tuple[str, str]] = {}


class NewChannelBody(WritableBody):
    name: str
    topic: str = Field(default="", max_length=MAX_TOPIC_CHARS)
    open: bool = False


class ChannelBody(WritableBody):
    name: str | None = None
    topic: str | None = Field(default=None, max_length=MAX_TOPIC_CHARS)
    open: bool | None = None
    owner: str | None = None
    endpoint_id: str | None = None
    model: str | None = None
    model_name: str | None = None
    instructions: str | None = Field(default=None, max_length=routes.MAX_SYSTEM_PROMPT_CHARS)


class MembersBody(WritableBody):
    accounts: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)
    roles: list[str] = Field(default_factory=list, max_length=MAX_MEMBERS)


class DocumentBody(BaseModel):
    name: str = Field(max_length=MAX_DOCUMENT_NAME_CHARS)
    text: str


class MessageBody(WritableBody):
    text: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    thread: int = 0
    key: str = Field(default="", max_length=MAX_KEY_CHARS)
    files: list[str] = Field(default_factory=list, max_length=MAX_FILES)
    documents: list[DocumentBody] = Field(default_factory=list, max_length=MAX_FILES)

    @model_validator(mode="before")
    @classmethod
    def _notes_damaged_documents(cls, body):
        return without_damaged_documents(body)


class EditBody(WritableBody):
    text: str = Field(max_length=MAX_MESSAGE_CHARS)


class MarksBody(WritableBody):
    read: int | None = Field(default=None, ge=0)
    muted: bool | None = None


@dataclass
class Reader:
    user: object
    accounts: dict

    def name_of(self, user_id: str) -> str:
        return channel_talk.shown_name(self.accounts.get(user_id))

    def names(self) -> dict[str, str]:
        return {user_id: channel_talk.shown_name(user) for user_id, user in self.accounts.items()}


def channels() -> ChannelStore:
    return ChannelStore(config.data_dir)


def _account() -> str:
    return user_data.current_user_id.get()


def _reader() -> Reader:
    accounts = {user.id: user for user in auth_routes.users.list()}
    return Reader(accounts.get(_account()), accounts)


def _being_removed() -> bool:
    return channel_owners.is_closed(_account())


def _require_held(channel: Channel, user) -> None:
    if not channel.holds(user) or _being_removed():
        raise HTTPException(404, UNKNOWN_CHANNEL)


def _channel_or_404(channel_id: str, reader: Reader) -> Channel:
    try:
        channel = channels().get(channel_id)
    except NoSuchChannel as error:
        raise HTTPException(404, UNKNOWN_CHANNEL) from error
    _require_held(channel, reader.user)
    return channel


@contextmanager
def _changing_as_anyone(channel_id: str) -> Iterator[OpenChannel]:
    try:
        with channels().changing(channel_id) as opened:
            before = opened.channel.change
            yield opened
    except NoSuchChannel as error:
        raise HTTPException(404, UNKNOWN_CHANNEL) from error
    if opened.channel.change != before:
        channel_live.announce(channel_id)


def _require_owner(channel: Channel, user) -> None:
    if channel.standing_of(user.id) != OWNER:
        raise HTTPException(403, ONLY_THE_OWNER)


def _moderates(channel: Channel, user) -> bool:
    return channel.standing_of(user.id) in (OWNER, MODERATOR)


def _require_moderator(channel: Channel, user) -> None:
    if not _moderates(channel, user):
        raise HTTPException(403, ONLY_MODERATORS)


@contextmanager
def _changing(channel_id: str, reader: Reader) -> Iterator[OpenChannel]:
    with _changing_as_anyone(channel_id) as opened:
        _require_held(opened.channel, reader.user)
        yield opened


def _take_change() -> None:
    wait = message_limit.seconds_to_wait(_account(), config.channel_messages_per_minute)
    if wait:
        raise HTTPException(429, f"this account can send {config.channel_messages_per_minute} messages and changes a "
                                 f"minute to channels; try again in {wait} seconds", headers={"Retry-After": str(wait)})


def _holds_visible(name: str) -> bool:
    return any(unicodedata.category(character)[0] in VISIBLE_CATEGORIES for character in name)


def _one_line_name(name: str) -> str:
    kept = name.strip()
    if not _holds_visible(kept) or len(kept) > MAX_NAME_CHARS or holds_unseen(kept):
        raise HTTPException(400, f"give the channel a name of 1 to {MAX_NAME_CHARS} characters on one line, without "
                                 "invisible ones")
    return kept


def _unread(channel: Channel, reader: Reader, read: int) -> int:
    try:
        return channels().unread(channel, reader.user.id, read)
    except OSError as error:
        logger.warning("the unread messages of channel %s were not counted: %s", channel.id, error)
        return 0


def _listed_view(channel: Channel, reader: Reader, mark) -> dict:
    is_member = channel.holds(reader.user)
    view = {"id": channel.id, "name": channel.name, "topic": channel.topic, "open": channel.open, "member": is_member}
    if not is_member:
        return view
    read = channel.joined_at(reader.user) if mark.read is None else min(mark.read, channel.last_id)
    return {**view, "standing": channel.standing_of(reader.user.id), "muted": mark.muted, "read": read,
            "unread": _unread(channel, reader, read), "last_id": channel.last_id,
            "change": channel.change}


def _member_views(channel: Channel, reader: Reader) -> list[dict]:
    held = [user for user in reader.accounts.values() if channel.holds(user)]
    return sorted(({"id": user.id, "name": channel_talk.shown_name(user), "standing": channel.standing_of(user.id),
                    "by_role": "" if user.id in channel.members else user.role} for user in held),
                  key=lambda view: view["name"].casefold())


def _channel_view(channel: Channel, reader: Reader) -> dict:
    owned = channel.standing_of(reader.user.id) == OWNER
    return {**_listed_view(channel, reader, routes.channel_marks.get(channel.id)),
            "model": channel.model, "model_name": channel.model_name, "instructions": channel.instructions,
            "endpoint_id": channel.endpoint_id if owned else "", "members": _member_views(channel, reader),
            "roles": [{"id": role, "name": access.role_name(role)} for role in channel.roles]}


def _state_of(channel: Channel, message: Message, reader: Reader) -> tuple[str, str]:
    if message.state == HELD_BACK:
        return FAILED, message.note if message.author == reader.user.id else COULD_NOT_ANSWER
    if message.state == WRITING and (channel.id, message.id) not in answers_being_written:
        return FAILED, BROKE_OFF
    return message.state, message.note


def _message_view(channel: Channel, message: Message, reader: Reader) -> dict:
    state, note = _state_of(channel, message, reader)
    return {"id": message.id, "kind": message.kind, "mine": message.author == reader.user.id,
            "name": channel.model_name if message.kind == FROM_MODEL else reader.name_of(message.author),
            "asked_by": reader.name_of(message.author) if message.kind == FROM_MODEL else "",
            "text": message.text, "created": message.created, "edited": message.edited, "deleted": message.deleted,
            "thread": message.thread, "replies": len(message.replies), "files": message.files,
            "documents": message.documents, "state": state, "note": note, "model": message.model,
            "answers": message.answers}


def _views(channel: Channel, messages: list[Message], reader: Reader) -> list[dict]:
    return [_message_view(channel, message, reader) for message in messages]


@router.get("")
def list_channels():
    reader, marks = _reader(), routes.channel_marks.all()
    listed = [channel for channel in channels().readable()
              if channel.holds(reader.user) or (channel.open and channel.out.get(reader.user.id) != REMOVED)]
    views = [_listed_view(channel, reader, marks.get(channel.id, Mark())) for channel in listed]
    return {"channels": sorted(views, key=lambda view: view["name"].casefold()),
            "may_create": routes._account_may(_account(), permissions.MAKE_CHANNELS)}


@router.post("")
def create_channel(body: NewChannelBody):
    _take_change()
    reader, store = _reader(), channels()
    if sum(1 for channel in store.readable() if channel.owner == reader.user.id) >= MAX_OWNED:
        raise HTTPException(409, f"one account can own at most {MAX_OWNED} channels")
    channel = store.create(Channel(id="", name=_one_line_name(body.name), topic=body.topic.strip(), open=body.open,
                                   owner=reader.user.id))
    if _being_removed():
        store.delete(channel.id)
        raise HTTPException(404, UNKNOWN_CHANNEL)
    channel_live.announce(channel.id)
    return _channel_view(channel, reader)


def _notices(told: set[str], known: set[str], user) -> Iterator[bytes]:
    if channel_live.EVERY_CHANNEL in told:
        known.clear()
        known.update(channel.id for channel in channels().held_by(user))
        yield _sse_line({"reset": True})
        return
    for channel_id in sorted(told):
        try:
            channel = channels().get(channel_id)
        except (NoSuchChannel, OSError):
            channel = None
        if channel and channel.holds(user):
            known.add(channel_id)
            yield _sse_line({"channel": channel_id, "change": channel.change})
        elif channel_id in known:
            known.discard(channel_id)
            yield _sse_line({"gone": channel_id})


async def _news(user_id: str, still_signed_in):
    def may_go_on() -> bool:
        return routes._account_holds(user_id, frozenset({permissions.USE_CHANNELS}))

    def end(_reason: str) -> None:
        listener.end()
        account_work.finish(work)

    listener = channel_live.listen(user_id)
    work = account_work.begin(user_id, end, may_go_on=may_go_on)
    try:
        known = {channel.id for channel in channels().held_by(auth_routes.users.find_by_id(user_id))}
        yield _sse_line({"ready": True})
        while True:
            told = await listener.news(routes.HEARTBEAT_SECONDS)
            if listener.is_over or not may_go_on() or not still_signed_in():
                return
            for line in _notices(told, known, auth_routes.users.find_by_id(user_id)):
                yield line
            if not told:
                yield routes.HEARTBEAT_LINE
    finally:
        account_work.finish(work)
        channel_live.stop_listening(listener)


@router.get("/events")
async def follow_channels(request: Request):
    if channel_live.is_full_for(_account()):
        raise HTTPException(429, f"at most {channel_live.MAX_STREAMS_PER_ACCOUNT} pages of one account can follow "
                                 "channels at once")
    return routes._event_stream(_news(_account(), routes._sign_in_of(request).is_current))


def _matching(store: ChannelStore, channel: Channel, words: list[str]) -> tuple[list[Message], bool]:
    matching = []
    for number, message in enumerate(store.newest_first(channel)):
        if number >= MESSAGES_SEARCHED or len(matching) > MAX_FOUND:
            return matching, True
        if message.holds_words(words):
            matching.append(message)
    return matching, False


@router.get("/search")
def search_channels(q: str = "", channel: str = ""):
    words = q[:MAX_SEARCH_CHARS].casefold().split()
    if not words:
        raise HTTPException(400, "type something to search for")
    reader, store = _reader(), channels()
    searched = [_channel_or_404(channel, reader)] if channel else store.held_by(reader.user)
    found, left_out = [], False
    for held in searched:
        try:
            matching, is_part = _matching(store, held, words)
        except OSError as error:
            logger.warning("channel %s was left out of a search: %s", held.id, error)
            matching, is_part = [], True
        found += [(held, message) for message in matching]
        left_out = left_out or is_part
    found.sort(key=lambda pair: pair[1].created, reverse=True)
    return {"found": [{"channel": held.id, "channel_name": held.name, **_message_view(held, message, reader)}
                      for held, message in found[:MAX_FOUND]], "more": left_out or len(found) > MAX_FOUND}


def _still_held(channel_id: str, user_id: str) -> bool:
    try:
        return channels().get(channel_id).holds(auth_routes.users.find_by_id(user_id))
    except NoSuchChannel:
        return False


def _exported(channel: Channel, reader: Reader, still_signed_in) -> Iterator[str]:
    for piece in _in_pieces(_parts_of(channel, reader)):
        may_read = still_signed_in() and routes._account_holds(reader.user.id, frozenset({permissions.USE_CHANNELS}))
        if not (may_read and _still_held(channel.id, reader.user.id)):
            raise RuntimeError("the account lost the channel while it was being exported")
        yield piece


def _in_pieces(parts: Iterator[str]) -> Iterator[str]:
    held, size = [], 0
    for part in parts:
        held.append(part)
        size += len(part)
        if size >= EXPORT_PIECE_CHARS:
            yield "".join(held)
            held, size = [], 0
    yield "".join(held)


def _parts_of(channel: Channel, reader: Reader) -> Iterator[str]:
    view = _channel_view(channel, reader)
    kept = {name: view[name] for name in ("id", "name", "topic", "open", "model", "model_name", "instructions")}
    kept["members"] = [{"name": member["name"], "standing": member["standing"]} for member in view["members"]]
    yield json.dumps(kept)[:-1] + ', "messages": ['
    separator, store, is_whole = "", channels(), True
    for number in range(file_number(max(channel.last_id, 1)) + 1):
        try:
            messages = store.messages_in(channel, number)
        except OSError as error:
            logger.warning("an export of channel %s lacks messages: %s", channel.id, error)
            messages, is_whole = [], False
        for message in messages:
            yield separator + json.dumps(_message_view(channel, message, reader))
            separator = ", "
    yield "]}" if is_whole else f'], "problem": {json.dumps(MESSAGES_LEFT_OUT)}}}'


def _left_out_views(store: ChannelStore) -> list[dict]:
    return [{"id": channel_id, "problem": LEFT_OUT_OF_EXPORT}
            for channel_id in sorted({*store.damaged_ids(), *store.ids_without_state()})]


def _all_exported(held: list[Channel], reader: Reader, still_signed_in, left_out=()) -> Iterator[str]:
    yield '{"channels": ['
    for index, channel in enumerate(held):
        yield ", " if index else ""
        yield from _exported(channel, reader, still_signed_in)
    yield f'], "left_out": {json.dumps(left_out)}}}'


def _download(parts: Iterator[str], filename: str) -> StreamingResponse:
    return StreamingResponse(parts, media_type="application/json",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/export")
def export_every_channel(request: Request):
    reader, store = _reader(), channels()
    parts = _all_exported(store.held_by(reader.user), reader, routes._sign_in_of(request).is_current,
                          _left_out_views(store))
    return _download(parts, "starfire-channels.json")


@router.get("/{channel_id}/export")
def export_channel(channel_id: str, request: Request):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    parts = _exported(channel, reader, routes._sign_in_of(request).is_current)
    return _download(parts, f"starfire-channel-{channel.id}.json")


@router.get("/{channel_id}")
def read_channel(channel_id: str):
    reader = _reader()
    return _channel_view(_channel_or_404(channel_id, reader), reader)


def _usable_model_name(name: str) -> str:
    if not channel_talk.MODEL_NAME.fullmatch(name) or holds_unseen(name):
        raise HTTPException(400, "the model's name in the channel is 1 to 40 letters, digits, dots, - or _, and starts "
                                 "and ends with a letter or digit")
    return name


def _model_endpoint(endpoint_id: str, model: str):
    endpoint = routes.endpoints.get(endpoint_id) if endpoint_id and model else None
    if not endpoint:
        raise HTTPException(400, NO_CONNECTION)
    if model == AUTO or routes._brings_own_tools(model) or routes._is_the_arty_connection(endpoint):
        raise HTTPException(400, OWN_TOOLS)
    routes._require_model(model, endpoint)
    return endpoint


def _set_model(channel: Channel, body: ChannelBody) -> None:
    if body.model is not None:
        if body.model:
            _model_endpoint(body.endpoint_id or "", body.model)
        channel.model, channel.endpoint_id = body.model, (body.endpoint_id or "") if body.model else ""
    if body.model_name is not None:
        channel.model_name = _usable_model_name(body.model_name.strip()) if body.model_name.strip() else ""
    if bool(channel.model) != bool(channel.model_name):
        raise HTTPException(400, "pick a model and give it a name people can address with @, or leave both empty")
    if body.instructions is not None:
        channel.instructions = body.instructions.strip()


def _hand_over(channel: Channel, new_owner_id: str) -> None:
    if new_owner_id == channel.owner:
        return
    former = channel.owner
    channel_owners.give(channel, new_owner_id, auth_routes.users.list())
    channel.moderators.append(former)


@router.patch("/{channel_id}")
def change_channel(channel_id: str, body: ChannelBody):
    _take_change()
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        channel = opened.channel
        _require_moderator(channel, reader.user)
        if body.model_fields_set - {"name", "topic"}:
            _require_owner(channel, reader.user)
        if body.name is not None:
            channel.name = _one_line_name(body.name)
        if body.topic is not None:
            channel.topic = body.topic.strip()
        if body.open is not None:
            channel.open = body.open
        _set_model(channel, body)
        if body.owner is not None:
            _hand_over(channel, body.owner)
        channel.note_change()
    return _channel_view(channel, reader)


@router.delete("/{channel_id}")
def delete_channel(channel_id: str):
    reader = _reader()
    channels().clear_deleted()
    with _changing(channel_id, reader) as opened:
        _require_owner(opened.channel, reader.user)
        closed = channels().close(channel_id)
    channel_live.announce(channel_id)
    channel_owners.finish_deletion(channels(), closed)
    return {"ok": True}


@router.post("/{channel_id}/join")
def join_channel(channel_id: str):
    _take_change()
    reader = _reader()
    with _changing_as_anyone(channel_id) as opened:
        channel = opened.channel
        if not channel.holds(reader.user):
            if not channel.open or _being_removed():
                raise HTTPException(404, UNKNOWN_CHANNEL)
            if channel.out.get(reader.user.id) == REMOVED:
                raise HTTPException(403, WAS_REMOVED)
            _require_room_for(channel, 1)
            channel.add_member(reader.user.id)
            channel.note_change()
    return _channel_view(channel, reader)


@router.post("/{channel_id}/leave")
def leave_channel(channel_id: str):
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        _drop(opened.channel, reader.user.id, LEFT)
    routes.channel_marks.forget(channel_id)
    return {"ok": True}


def _drop(channel: Channel, user_id: str, why: str) -> None:
    if user_id == channel.owner:
        raise HTTPException(409, OWNER_STAYS)
    channel.drop_member(user_id, why)
    channel.note_change()


@router.put("/{channel_id}/marks")
def mark_channel(channel_id: str, body: MarksBody):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    read = None if body.read is None else min(body.read, channel.last_id)
    return _listed_view(channel, reader, routes.channel_marks.set(channel_id, read, body.muted))


@router.get("/{channel_id}/candidates")
def list_candidates(channel_id: str, q: str = ""):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    _require_moderator(channel, reader.user)
    wanted = q.casefold().strip()
    accounts = [{"id": user.id, "name": channel_talk.shown_name(user)} for user in reader.accounts.values()
                if user.id not in channel.members and permissions.USE_CHANNELS in access.permissions_of(user)]
    named = sorted((view for view in accounts if wanted in view["name"].casefold()),
                   key=lambda view: view["name"].casefold())
    made = [{"id": role.id, "name": role.name} for role in access.custom_roles().list()]
    built_in = [{"id": role, "name": role} for role in permissions.BUILT_IN_ROLES]
    return {"accounts": named[:MAX_CANDIDATES], "more": len(named) > MAX_CANDIDATES,
            "roles": [role for role in [*built_in, *made] if role["id"] not in channel.roles]}


def _require_room_for(channel: Channel, more: int) -> None:
    if len(channel.members) + len(channel.roles) + more > MAX_MEMBERS:
        raise HTTPException(409, f"a channel can have at most {MAX_MEMBERS} members")


@router.post("/{channel_id}/members")
def add_members(channel_id: str, body: MembersBody):
    _take_change()
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        channel = opened.channel
        _require_moderator(channel, reader.user)
        if any(user_id not in reader.accounts for user_id in body.accounts):
            raise HTTPException(400, "there is no such account")
        if any(access.role_problem(role) for role in body.roles):
            raise HTTPException(400, "there is no such role")
        _require_room_for(channel, len(set(body.accounts) - set(channel.members)) + len(set(body.roles) - set(channel.roles)))
        for user_id in body.accounts:
            channel.add_member(user_id)
        for role in body.roles:
            channel.roles.setdefault(role, channel.last_id)
        channel.note_change()
    return _channel_view(channel, reader)


@router.delete("/{channel_id}/members/{member_id}")
def remove_member(channel_id: str, member_id: str):
    _take_change()
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        channel = opened.channel
        _require_moderator(channel, reader.user)
        if member_id in channel.roles:
            del channel.roles[member_id]
            channel.note_change()
        elif not channel.holds(reader.accounts.get(member_id)):
            raise HTTPException(404, "that is not a member of this channel")
        else:
            if member_id in channel.moderators:
                _require_owner(channel, reader.user)
            _drop(channel, member_id, REMOVED)
    return _channel_view(channel, reader)


@router.put("/{channel_id}/moderators/{member_id}")
def add_moderator(channel_id: str, member_id: str):
    _take_change()
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        channel = opened.channel
        _require_owner(channel, reader.user)
        if not channel.holds(reader.accounts.get(member_id)) or member_id == channel.owner:
            raise HTTPException(400, "only another member can become a moderator")
        channel.add_member(member_id)
        if member_id not in channel.moderators:
            channel.moderators.append(member_id)
        channel.note_change()
    return _channel_view(channel, reader)


@router.delete("/{channel_id}/moderators/{member_id}")
def remove_moderator(channel_id: str, member_id: str):
    _take_change()
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        channel = opened.channel
        if member_id != reader.user.id:
            _require_owner(channel, reader.user)
        channel.moderators = [name for name in channel.moderators if name != member_id]
        channel.note_change()
    return _channel_view(channel, reader)


@router.get("/{channel_id}/messages")
def read_messages(channel_id: str, before: int = 0):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    messages, earlier = channels().part(channel, max(0, before))
    return {"messages": _views(channel, messages, reader), "before": earlier, "change": channel.change}


@router.get("/{channel_id}/messages/{message_id}/thread")
def read_thread(channel_id: str, message_id: int, before: int = 0):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    root = channels().message(channel, message_id)
    if not root or root.thread:
        raise HTTPException(404, UNKNOWN_MESSAGE)
    replies, earlier = channels().thread_part(channel, root, max(0, before))
    return {"root": _message_view(channel, root, reader), "messages": _views(channel, replies, reader),
            "before": earlier, "change": channel.change}


@router.get("/{channel_id}/changes")
def read_changes(channel_id: str, since: int):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    changed = channel.changed_since(since)
    if changed is None:
        return {"reset": True, "change": channel.change}
    messages = channels().some(channel, changed)
    return {"change": channel.change, "messages": _views(channel, messages, reader),
            "channel": _channel_view(channel, reader) if WHOLE_CHANNEL in changed else None}


@router.post("/{channel_id}/files")
async def add_file(channel_id: str, file: UploadFile):
    _take_change()
    reader = _reader()
    _channel_or_404(channel_id, reader)
    refuse_unwritable(file.filename)
    await channel_rules.require_allowed(reader.user.id, [safe_name(file.filename)])
    store = channels().files_of(channel_id, reader.user.id)
    kept = await routes.save_upload(store, file)
    try:
        _channel_or_404(channel_id, _reader())
    except HTTPException:
        store.remove(kept.id)
        channels().remove_if_empty(channel_id)
        raise
    return kept.public()


@router.get("/{channel_id}/messages/{message_id}/files/{file_id}")
def read_file(channel_id: str, message_id: int, file_id: str):
    channel = _channel_or_404(channel_id, _reader())
    message = channels().message(channel, message_id)
    if not message or not any(held["id"] == file_id for held in message.files):
        raise HTTPException(404, UNKNOWN_MESSAGE)
    store = channels().files_of(channel_id, message.author)
    try:
        held = store.get(file_id)
    except AttachmentError as error:
        raise HTTPException(404, "that file has expired") from error
    return FileResponse(store.data_path(held.id), media_type=held.mime, filename=held.name,
                        content_disposition_type="inline", headers=routes._stored_file_headers(held.mime))


def _files_to_post(channel_id: str, user_id: str, file_ids: list[str]) -> list[dict]:
    if not file_ids:
        return []
    store = channels().files_of(channel_id, user_id)
    try:
        return [store.get(file_id).public() for file_id in dict.fromkeys(file_ids)]
    except AttachmentError as error:
        raise HTTPException(400, str(error)) from error


def _checked_post(body: MessageBody) -> str:
    text = body.text.strip()
    if not (text or body.files or body.documents):
        raise HTTPException(400, "write a message first")
    if sum(len(document.text) for document in body.documents) > routes.MAX_DOCUMENT_CONTEXT_CHARS:
        raise HTTPException(413, f"text files in one message can hold at most {routes.MAX_DOCUMENT_CONTEXT_CHARS} "
                                 "characters")
    return text


async def _require_allowed_post(channel_id: str, body: MessageBody, text: str, reader: Reader) -> None:
    files = await asyncio.to_thread(_files_to_post, channel_id, reader.user.id, body.files)
    documents = [part for document in body.documents for part in (document.name, document.text)]
    await channel_rules.require_allowed(reader.user.id, [text, *(held["name"] for held in files), *documents])


def _post(channel_id: str, body: MessageBody, text: str, reader: Reader) -> tuple[Channel, Message, bool]:
    with _changing(channel_id, reader) as opened:
        already = opened.posted_before(reader.user.id, body.key)
        if already:
            return opened.channel, already, False
        root = opened.message(body.thread) if body.thread else None
        if body.thread and (not root or root.thread or root.deleted):
            raise HTTPException(409, "the message you are answering is no longer there")
        message = opened.add(Message(
            id=0, author=reader.user.id, text=text, thread=body.thread, key=body.key,
            files=_files_to_post(channel_id, reader.user.id, body.files),
            documents=[{"name": document.name, "text": document.text} for document in body.documents]))
    return opened.channel, message, True


@router.post("/{channel_id}/messages")
async def post_message(channel_id: str, body: MessageBody, request: Request):
    text, reader = _checked_post(body), _reader()
    _channel_or_404(channel_id, reader)
    _take_change()
    routes.require_room(config.data_dir, 0, config.min_free_disk_mb, "that message")
    await _require_allowed_post(channel_id, body, text, reader)
    await asyncio.to_thread(routes.keep_files_used_in, text)
    channel, message, is_new = await asyncio.to_thread(_post, channel_id, body, text, reader)
    refusal = ""
    if is_new and channel_talk.addresses(text, channel.model_name):
        refusal = await _asked_model(channel, message, reader, routes._sign_in_of(request).is_current)
    return {"message": _message_view(channel, message, reader), "change": channel.change, "model_refused": refusal}


async def _asked_model(channel: Channel, question: Message, reader: Reader, still_signed_in) -> str:
    try:
        await _start_answer(channel, question, reader, still_signed_in)
    except HTTPException as refusal:
        return str(refusal.detail)
    except NoSuchChannel:
        return UNKNOWN_CHANNEL
    return ""


def _reason_to_close(channel_id: str, user_id: str, still_signed_in):
    account_reason = routes._reason_to_close(user_id, still_signed_in, ANSWER_NEEDS)

    def reason() -> str:
        return account_reason() or ("" if _still_held(channel_id, user_id) else "you left this channel")
    return reason


def _what_the_model_reads(channel: Channel, question: Message) -> list[Message]:
    store = channels()
    if question.thread:
        root = store.message(channel, question.thread)
        earlier = [reply for reply in root.replies if reply <= question.id][-MESSAGES_TOLD:]
        return [root, *store.some(channel, earlier)]
    found, before = [], question.id + 1
    while before and len(found) < MESSAGES_TOLD:
        part, before = store.part(channel, before)
        found = [*part, *found]
    return found


async def _answer_stream(endpoint, model: str, system: str, messages: list[dict]):
    user_id = _account()
    try:
        text = await thread_routes.answer_without_tools(
            endpoint, model, system, messages, "", lambda: routes._account_holds(user_id, ANSWER_NEEDS))
    except ModelFailed as failure:
        yield _sse_line({"error": COULD_NOT_ANSWER, MODEL_FAILED_EVENT: str(failure)})
        return
    except (RuntimeError, HTTPException) as failure:
        logger.warning("a model did not answer in a channel: %s", failure)
        yield _sse_line({"error": COULD_NOT_ANSWER})
        return
    text, refusal = await channel_rules.checked_answer(_with_whole_characters(text))
    yield _sse_line({HELD_BACK_EVENT: refusal.reason} if refusal else {"delta": text})
    yield _sse_line({"done": True})


async def _start_answer(channel: Channel, question: Message, reader: Reader, still_signed_in) -> None:
    if not routes._account_may(reader.user.id, permissions.CHAT):
        raise HTTPException(403, NO_CHAT)
    endpoint_id, model = routes._renamed_or_refused(channel.endpoint_id, channel.model)
    endpoint = _model_endpoint(endpoint_id, model)
    await routes._require_connection_up(endpoint)
    await routes._require_listed_model(endpoint, model)
    routes._take_generation()
    try:
        instructions = channel_talk.instructions_for(channels().get(channel.id))
        allowed = await channel_rules.allowed_for_the_model(_what_the_model_reads(channel, question), instructions)
        _require_held(channels().get(channel.id), auth_routes.users.find_by_id(reader.user.id))
        window = chat_context.trim_window(fixed_context_for(endpoint.base_url, model), None)
        messages = channel_talk.conversation(allowed, reader.names(), window)
        run = routes.reply_runs.start(
            reader.user.id, f"channel:{channel.id}:{question.id}:{uuid.uuid4().hex}", -1,
            _answer_stream(endpoint, model, instructions, messages),
            lambda ended, completed: _keep_answer(channel.id, ended, completed),
            reason_to_close=_reason_to_close(channel.id, reader.user.id, still_signed_in),
            recheck_seconds=routes.ACCOUNT_RECHECK_SECONDS)
    except (TooManyReplies, ChatIsBusy) as error:
        routes._give_back_generation()
        raise HTTPException(429, str(error)) from error
    except (HTTPException, NoSuchChannel):
        routes._give_back_generation()
        raise
    _announce_answer(channel.id, question, model, run)


def _announce_answer(channel_id: str, question: Message, model: str, run: ReplyRun) -> None:
    try:
        with _changing_as_anyone(channel_id) as opened:
            answer = opened.add(Message(id=0, author=run.user_id, kind=FROM_MODEL, state=WRITING, model=model,
                                        thread=question.thread, answers=question.id))
            answers_being_written[(channel_id, answer.id)] = (run.user_id, run.id)
    except HTTPException:
        routes.reply_runs.stop(run.user_id, run.id)
        raise


def _answer_id_of(channel_id: str, run: ReplyRun) -> int | None:
    return next((answer_id for (held_in, answer_id), written_by in answers_being_written.items()
                 if held_in == channel_id and written_by == (run.user_id, run.id)), None)


def _with_whole_characters(text: str) -> str:
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _events_of(run: ReplyRun) -> list[dict]:
    return [json.loads(chunk.decode().removeprefix("data:")) for chunk in run.chunks]


def _told_in(run: ReplyRun, name: str) -> str:
    return next((event[name] for event in _events_of(run) if name in event), "")


def _why_held_back(run: ReplyRun) -> str:
    return _told_in(run, HELD_BACK_EVENT)


def _text_and_note(run: ReplyRun, completed: bool) -> tuple[str, str]:
    text = _with_whole_characters("".join(event.get("delta", "") for event in _events_of(run)))
    if completed and text.strip():
        return text, ""
    if run.stopped or run.closed_because:
        return "", STOPPED
    return "", _told_in(run, MODEL_FAILED_EVENT).rstrip(".") or COULD_NOT_ANSWER


def _keep_answer(channel_id: str, run: ReplyRun, completed: bool) -> None:
    answer_id = _answer_id_of(channel_id, run)
    if answer_id is None:
        return
    text, note = _text_and_note(run, completed)
    state = FAILED if note else DONE
    held_back = _why_held_back(run)
    if held_back:
        state, note = HELD_BACK, held_back.rstrip(".")
    try:
        with _changing_as_anyone(channel_id) as opened:
            answer = opened.message(answer_id)
            if answer and not answer.deleted:
                answer.text, answer.note, answer.state = text, note, state
                opened.changed(answer)
    except HTTPException:
        logger.info("the answer to channel %s was dropped, because the channel is gone", channel_id)
    finally:
        answers_being_written.pop((channel_id, answer_id), None)


def _stop_answer(channel_id: str, message_id: int) -> bool:
    written_by = answers_being_written.get((channel_id, message_id))
    return bool(written_by) and routes.reply_runs.stop(*written_by)


def _own_or_moderated(opened: OpenChannel, message_id: int, reader: Reader) -> Message:
    message = opened.message(message_id)
    if not message:
        raise HTTPException(404, UNKNOWN_MESSAGE)
    if message.author != reader.user.id and not _moderates(opened.channel, reader.user):
        raise HTTPException(403, NOT_YOURS)
    return message


@router.post("/{channel_id}/messages/{message_id}/stop")
async def stop_answer(channel_id: str, message_id: int):
    reader = _reader()
    channel = _channel_or_404(channel_id, reader)
    _own_or_moderated(OpenChannel(channels(), channel), message_id, reader)
    return {"stopped": _stop_answer(channel_id, message_id)}


@router.patch("/{channel_id}/messages/{message_id}")
async def edit_message(channel_id: str, message_id: int, body: EditBody):
    _take_change()
    reader, text = _reader(), body.text.strip()
    _channel_or_404(channel_id, reader)
    await channel_rules.require_allowed(reader.user.id, [text])
    await asyncio.to_thread(routes.keep_files_used_in, text)
    return await asyncio.to_thread(_edit, channel_id, message_id, text, reader)


def _edit(channel_id: str, message_id: int, text: str, reader: Reader) -> dict:
    with _changing(channel_id, reader) as opened:
        message = opened.message(message_id)
        if not message:
            raise HTTPException(404, UNKNOWN_MESSAGE)
        if message.kind != FROM_MEMBER or message.author != reader.user.id:
            raise HTTPException(403, NOT_YOURS)
        if message.deleted:
            raise HTTPException(409, MESSAGE_IS_GONE)
        if not (text or message.files or message.documents):
            raise HTTPException(400, "write a message first")
        opened.edit(message, text)
    return _message_view(opened.channel, message, reader)


@router.delete("/{channel_id}/messages/{message_id}")
async def delete_message(channel_id: str, message_id: int):
    reader = _reader()
    with _changing(channel_id, reader) as opened:
        message = _own_or_moderated(opened, message_id, reader)
        if not message.deleted:
            opened.clear(message)
    _stop_answer(channel_id, message_id)
    return _message_view(opened.channel, message, reader)
