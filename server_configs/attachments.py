from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from urllib.parse import quote

import httpx

from atomic_io import atomic_write_json, holds_file_lock, lock_for, make_folder, open_new_file
from capped_replies import asked_with_a_cap
from providers import _detect_provider, build_headers, build_models_url
from remote_text import with_ordinary_encoding
from temporary_files import KEEP_TEMPORARY_SECONDS, ids_something_kept_names, is_a_number, remove_unless_kept

logger = logging.getLogger(__name__)

KINDS = ("image", "audio", "video")
MAX_BYTES = {"image": 20 * 1024 * 1024, "audio": 300 * 1024 * 1024, "video": 300 * 1024 * 1024}
KEEP_SECONDS = 30 * 24 * 3600
REMOTE_ID_LIFETIME_SECONDS = 20 * 3600
UPLOAD_TIMEOUT_SECONDS = 300
UPLOAD_DEADLINE_SECONDS = 3600
CHUNK_BYTES = 1024 * 1024
FILE_REFUSED = "{label} did not accept {name}. Try another file or ask an administrator."
ID_RE = re.compile(r"^[0-9a-f]{32}$")


class AttachmentError(ValueError):
    pass


class FileRefused(AttachmentError):
    def __init__(self, label: str, name: str, original: str):
        super().__init__(FILE_REFUSED.format(label=label, name=name))
        self.original = original


class AttachmentNoRoom(AttachmentError):
    pass


@dataclass
class Attachment:
    id: str
    name: str
    mime: str
    kind: str
    size: int
    created: float
    remote_ids: dict = field(default_factory=dict)
    temporary_chat: str = ""
    used: float = 0

    def as_record(self) -> dict:
        record = asdict(self)
        if not self.temporary_chat:
            del record["temporary_chat"], record["used"]
        return record

    def is_sound(self, expected_id: str) -> bool:
        return self.id == expected_id and isinstance(self.temporary_chat, str) \
            and is_a_number(self.created) and is_a_number(self.used)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "mime": self.mime, "kind": self.kind, "size": self.size}


IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})


def kind_of(mime: str) -> str | None:
    mime = (mime or "").lower()
    family = mime.split("/", 1)[0]
    if family == "image" and mime not in IMAGE_TYPES:
        return None
    return family if family in KINDS else None


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f/\\]", "_", os.path.basename(name or "")).strip() or "attachment"
    return cleaned[:200]


class AttachmentStore:

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.root = os.path.join(data_dir, "attachments")
        make_folder(self.root)

    def _paths(self, attachment_id: str) -> tuple[str, str]:
        if not ID_RE.match(attachment_id or ""):
            raise AttachmentError("bad attachment id")
        base = os.path.join(self.root, attachment_id)
        return base, base + ".json"

    def used_bytes(self) -> int:
        return sum(entry.stat().st_size for entry in os.scandir(self.root) if entry.is_file())

    async def save(self, name: str, mime: str, chunks, room_bytes: int | None = None,
                   temporary_chat: str = "") -> Attachment:
        kind = kind_of(mime)
        if not kind:
            raise AttachmentError(f"{mime or 'this file type'} can't be attached - use PNG, JPEG, GIF or WebP "
                                  "images, audio or video")
        attachment = Attachment(id=uuid.uuid4().hex, name=safe_name(name), mime=mime.lower(), kind=kind,
                                size=0, created=time.time(), temporary_chat=temporary_chat)
        data_path, meta_path = self._paths(attachment.id)
        limit = MAX_BYTES[kind]
        try:
            with open_new_file(data_path) as out:
                async for chunk in chunks:
                    attachment.size += len(chunk)
                    if attachment.size > limit:
                        raise AttachmentError(f"{attachment.name} is over the {limit // (1024 * 1024)} MB limit "
                                              f"for {kind}")
                    if room_bytes is not None and attachment.size > room_bytes:
                        raise AttachmentNoRoom(f"there's no room left for {attachment.name}")
                    out.write(chunk)
        except BaseException:
            if os.path.exists(data_path):
                os.remove(data_path)
            raise
        if not attachment.size:
            os.remove(data_path)
            raise AttachmentError(f"{attachment.name} is empty")
        atomic_write_json(meta_path, attachment.as_record())
        return attachment

    def get(self, attachment_id: str) -> Attachment:
        _, meta_path = self._paths(attachment_id)
        if not os.path.exists(meta_path):
            raise AttachmentError("that attachment has expired - attach the file again")
        with open(meta_path, "r", encoding="utf-8") as f:
            return Attachment(**json.load(f))

    def data_path(self, attachment_id: str) -> str:
        return self._paths(attachment_id)[0]

    def read_bytes(self, attachment: Attachment) -> bytes:
        with open(self.data_path(attachment.id), "rb") as f:
            return f.read()

    def _save_record(self, attachment: Attachment) -> None:
        atomic_write_json(self._paths(attachment.id)[1], attachment.as_record())

    @holds_file_lock("root")
    def remember_remote_id(self, attachment: Attachment, base_url: str, remote_id: str) -> None:
        attachment.remote_ids[base_url] = {"id": remote_id, "at": time.time()}
        current = self.get(attachment.id)
        current.remote_ids = attachment.remote_ids
        self._save_record(current)

    def is_gone(self, attachment_id: str) -> bool:
        return not all(os.path.exists(path) for path in self._paths(attachment_id))

    def remove(self, attachment_id: str) -> None:
        for path in self._paths(attachment_id):
            if os.path.exists(path):
                os.remove(path)

    def give_to_temporary_chat(self, attachment_id: str, chat: str) -> None:
        if self.get(attachment_id).temporary_chat == chat:
            return
        searched = {}
        if ids_something_kept_names(self.data_dir, {attachment_id}, searched):
            return
        with lock_for(self.root):
            if ids_something_kept_names(self.data_dir, {attachment_id}, searched):
                return
            attachment = self.get(attachment_id)
            attachment.temporary_chat = chat
            self._save_record(attachment)

    @holds_file_lock("root")
    def keep(self, ids: set[str]) -> None:
        for attachment_id in ids:
            if not ID_RE.match(attachment_id) or self.is_gone(attachment_id):
                continue
            try:
                attachment = self.get(attachment_id)
            except (ValueError, TypeError) as error:
                logger.warning("could not read attachment %s, so its mark stays: %s", attachment_id, error)
                continue
            if attachment.temporary_chat:
                attachment.temporary_chat = ""
                self._save_record(attachment)

    @holds_file_lock("root")
    def note_use(self, chat: str, ids: set[str], now: float) -> None:
        for attachment in self._readable():
            if attachment.temporary_chat and (attachment.temporary_chat == chat or attachment.id in ids):
                attachment.used = now
                self._save_record(attachment)

    def _readable(self) -> list[Attachment]:
        found = []
        for entry in os.listdir(self.root):
            if not entry.endswith(".json"):
                continue
            attachment_id = entry[:-5]
            try:
                attachment = self.get(attachment_id)
                if not attachment.is_sound(attachment_id):
                    raise ValueError("its record is damaged")
                found.append(attachment)
            except (AttachmentError, ValueError, OSError, TypeError) as error:
                logger.warning("could not read attachment %s while pruning, so it is kept: %s", attachment_id, error)
        return found

    def _remove_all(self, over: list[Attachment]) -> int:
        for attachment in over:
            self.remove(attachment.id)
        return len(over)

    def _remove_temporary(self, is_over: Callable[[Attachment], bool]) -> int:
        def marked() -> list[Attachment]:
            return [attachment for attachment in self._readable() if attachment.temporary_chat and is_over(attachment)]
        return remove_unless_kept(self.data_dir, lock_for(self.root), marked, self.keep, self._remove_all)

    def end_temporary_chat(self, chat: str) -> int:
        return self._remove_temporary(lambda attachment: attachment.temporary_chat == chat)

    def prune_temporary(self, now: float) -> int:
        return self._remove_temporary(
            lambda attachment: now - max(attachment.created, attachment.used) >= KEEP_TEMPORARY_SECONDS)

    def prune(self, now: float | None = None) -> int:
        now = now or time.time()
        return self._remove_all([attachment for attachment in self._readable()
                                 if not attachment.temporary_chat and now - attachment.created >= KEEP_SECONDS])


def without_gone_files(messages: list[dict], store: AttachmentStore) -> tuple[list[dict], list[str]]:
    gone = [attachment_id for attachment_id in dict.fromkeys(
        attachment_id for message in messages for attachment_id in message.get("attachments") or [])
        if store.is_gone(attachment_id)]
    if not gone:
        return messages, []
    return [{**message, "attachments": [kept for kept in message["attachments"] if kept not in gone]}
            if message.get("attachments") else message for message in messages], gone


def files_url(base_url: str) -> str:
    return build_models_url(base_url)[: -len("/models")] + "/files"


async def _file_chunks(path: str):
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK_BYTES):
            yield chunk


async def upload_to_endpoint(store: AttachmentStore, attachment: Attachment, base_url: str,
                             api_key: str | None, label: str) -> str:
    cached = attachment.remote_ids.get(base_url)
    if cached and time.time() - cached["at"] < REMOTE_ID_LIFETIME_SECONDS:
        return cached["id"]
    headers = {**build_headers(api_key, base_url), "Content-Type": attachment.mime,
               "X-Filename": quote(attachment.name)}
    headers["Content-Length"] = str(attachment.size)
    async with httpx.AsyncClient(timeout=httpx.Timeout(UPLOAD_TIMEOUT_SECONDS, connect=10.0)) as client:
        response = await asked_with_a_cap(client, "POST", files_url(base_url), headers=headers,
                                          max_seconds=UPLOAD_DEADLINE_SECONDS,
                                          content=_file_chunks(store.data_path(attachment.id)))
    if response.status_code in (404, 405):
        raise AttachmentError(f"{label} can't take {attachment.kind} files - send them to Arty instead")
    if response.is_error:
        raise FileRefused(label, attachment.name, f"{response.status_code}: {with_ordinary_encoding(response).text}")
    remote_id = response.json().get("id")
    if not remote_id:
        raise AttachmentError(f"{label} didn't return an id for {attachment.name}")
    store.remember_remote_id(attachment, base_url, remote_id)
    return remote_id


def _image_part(provider: str, attachment: Attachment, encoded: str) -> dict:
    if provider == "anthropic":
        return {"type": "image", "source": {"type": "base64", "media_type": attachment.mime, "data": encoded}}
    return {"type": "image_url", "image_url": {"url": f"data:{attachment.mime};base64,{encoded}"}}


async def expand_attachments(messages: list[dict], store: AttachmentStore, base_url: str,
                             api_key: str | None, label: str) -> list[dict]:
    provider = _detect_provider(base_url)
    expanded = []
    for message in messages:
        ids = message.get("attachments") or []
        plain = {k: v for k, v in message.items() if k != "attachments"}
        if not ids:
            expanded.append(plain)
            continue
        text = plain.get("content") or ""
        images, parts = [], []
        for attachment_id in ids:
            attachment = store.get(attachment_id)
            if attachment.kind == "image":
                encoded = base64.b64encode(store.read_bytes(attachment)).decode()
                if provider == "ollama":
                    images.append(encoded)
                else:
                    parts.append(_image_part(provider, attachment, encoded))
                continue
            if provider != "openai":
                raise AttachmentError(f"{label} can't take {attachment.kind} files - send them to Arty instead")
            remote_id = await upload_to_endpoint(store, attachment, base_url, api_key, label)
            parts.append({"type": "file", "file": {"file_id": remote_id, "filename": attachment.name}})
        if images:
            plain["images"] = images
        if parts:
            plain["content"] = [{"type": "text", "text": text}] + parts
        expanded.append(plain)
    return expanded
