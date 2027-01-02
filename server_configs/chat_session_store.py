from __future__ import annotations

import copy
import hashlib
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from atomic_io import atomic_write_json, holds_file_lock, read_json_store

TAG_QUERY_PREFIX = "tag:"
MAX_TAG_LENGTH = 32
MAX_KEPT_REPLY_DIGESTS = 1000
MAX_KEPT_COMPACTIONS = 5
UNTITLED_CHAT = "New chat"
ADDED_ANSWER_FIELD = "answerId"
SERVER_ONLY_FIELDS = frozenset({"id", "starfire_replies", "compactions", "used_tools",
                                "loaded_groups"})

def reply_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()

def digests_in(value) -> list[str]:
    return [digest for digest in value if isinstance(digest, str)] if isinstance(value, list) else []

def is_cut_short_note_of(run_id: str, message) -> bool:
    return bool(run_id) and isinstance(message, dict) and message.get("cutShort") is True and message.get("runId") == run_id

def is_the_start_of(title: str, text: str) -> bool:
    return text.strip().encode("utf-16-le", "surrogatepass").startswith(title.encode("utf-16-le", "surrogatepass"))

def normalize_tag(tag: str) -> str:
    return " ".join(str(tag).strip().lower().split())[:MAX_TAG_LENGTH]

@dataclass
class ChatSession:
    id: str
    title: str = "New chat"
    messages: list[dict] = field(default_factory=list)
    endpoint_id: str = ""
    model: str = ""
    pinned: bool = False
    parent_session_id: str = ""
    branch_point: int = -1
    folder_id: str = ""
    project_id: str = ""
    archived: bool = False
    tags: list[str] = field(default_factory=list)
    system_prompt: str | None = None
    params: dict | None = None
    untrusted_content: bool = False
    starfire_replies: list[str] = field(default_factory=list)
    compactions: list[dict] = field(default_factory=list)
    used_tools: list[str] = field(default_factory=list)
    loaded_groups: dict[str, str] = field(default_factory=dict)
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ChatSessionStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "chat_sessions.json")
        self.before_saving_messages: Callable[[list[dict]], None] = lambda messages: None

    def _load(self) -> list[ChatSession]:
        raw = read_json_store(self.path, list)
        if raw is None:
            return []
        sessions = []
        for item in raw:
            if not isinstance(item, dict) or "id" not in item:
                continue
            sessions.append(ChatSession(
                id=item["id"], title=item.get("title", "New chat"),
                messages=item.get("messages") or [], endpoint_id=item.get("endpoint_id", ""),
                model=item.get("model", ""), pinned=item.get("pinned", False),
                parent_session_id=item.get("parent_session_id", ""),
                branch_point=item.get("branch_point", -1),
                folder_id=item.get("folder_id", ""), project_id=item.get("project_id") or "",
                archived=item.get("archived", False),
                tags=item.get("tags") or [],
                system_prompt=item.get("system_prompt"), params=item.get("params"),
                untrusted_content=item.get("untrusted_content") is True,
                starfire_replies=digests_in(item.get("starfire_replies")),
                compactions=[c for c in item.get("compactions") or [] if isinstance(c, dict)],
                used_tools=[t for t in item.get("used_tools") or [] if isinstance(t, str)],
                loaded_groups={g: k for g, k in (item.get("loaded_groups") or {}).items() if isinstance(k, str)},
                created=item.get("created", ""), updated=item.get("updated", ""),
            ))
        return sessions

    def branches_of(self, session_id: str) -> list[ChatSession]:
        return sorted((s for s in self._load() if s.parent_session_id == session_id),
                      key=lambda s: s.updated, reverse=True)

    def _save(self, sessions: list[ChatSession]) -> None:
        atomic_write_json(self.path, [asdict(s) for s in sessions])

    def list(self, query: str = "", archived: bool = False) -> list[ChatSession]:
        sessions = [s for s in self._load() if s.archived == archived]
        query = query.strip().lower()
        if query.startswith(TAG_QUERY_PREFIX):
            tag = normalize_tag(query[len(TAG_QUERY_PREFIX):])
            sessions = [s for s in sessions if tag in s.tags]
        elif query:
            sessions = [
                s for s in sessions
                if query in s.title.lower() or any(query in (m.get("content") or "").lower() for m in s.messages)
            ]
        sessions = sorted(sessions, key=lambda s: s.updated, reverse=True)
        return sorted(sessions, key=lambda s: s.pinned, reverse=True)

    def all(self) -> list[ChatSession]:
        return self._load()

    def tag_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for s in self._load():
            for tag in s.tags:
                counts[tag] = counts.get(tag, 0) + 1
        return dict(sorted(counts.items()))

    def get(self, session_id: str) -> ChatSession | None:
        for s in self._load():
            if s.id == session_id:
                return s
        return None

    def add(self, title: str = "New chat", messages: list[dict] | None = None,
            parent_session_id: str = "", branch_point: int = -1, **extra) -> ChatSession:
        return self.add_many([dict(title=title, messages=messages, parent_session_id=parent_session_id,
                                   branch_point=branch_point, **extra)])[0]

    @holds_file_lock()
    def add_many(self, items: list[dict]) -> list[ChatSession]:
        self.before_saving_messages([item.get("messages") for item in items])
        sessions = self._load()
        created = []
        for item in items:
            session = ChatSession(id=uuid.uuid4().hex[:12])
            for key, value in item.items():
                if key not in SERVER_ONLY_FIELDS and hasattr(session, key) and value is not None:
                    setattr(session, key, value)
            session.title = session.title or "New chat"
            session.tags = sorted({normalize_tag(t) for t in session.tags if normalize_tag(t)})
            created.append(session)
        sessions.extend(created)
        self._save(sessions)
        return created

    def clone(self, session_id: str, messages: list[dict]) -> ChatSession | None:
        source = self.get(session_id)
        if not source:
            return None
        return self.add(title=f"Clone of {source.title}", messages=copy.deepcopy(messages),
                        endpoint_id=source.endpoint_id, model=source.model, folder_id=source.folder_id,
                        project_id=source.project_id, tags=list(source.tags), system_prompt=source.system_prompt,
                        params=copy.deepcopy(source.params), untrusted_content=source.untrusted_content)

    @holds_file_lock()
    def update(self, session_id: str, **fields) -> bool:
        sessions = self._load()
        found = False
        for s in sessions:
            if s.id == session_id:
                if fields.get("messages"):
                    self.before_saving_messages(fields["messages"])
                for k, v in fields.items():
                    if v is not None and hasattr(s, k):
                        setattr(s, k, v)
                if fields.get("tags") is not None:
                    s.tags = sorted({normalize_tag(t) for t in s.tags if normalize_tag(t)})
                s.updated = datetime.now(timezone.utc).isoformat()
                found = True
        if found:
            self._save(sessions)
        return found

    @holds_file_lock()
    def forget_a_title_taken_from(self, session_id: str, texts: list[str]) -> None:
        session = self.get(session_id)
        if session and session.title and any(is_the_start_of(session.title, text) for text in texts):
            self.update(session_id, title=UNTITLED_CHAT)

    @holds_file_lock()
    def update_keeping_answers(self, session_id: str, removed_answers: list[str], **fields) -> list[dict] | None:
        session = self.get(session_id)
        if not session:
            return None
        kept = []
        if fields.get("messages") is not None:
            messages = list(fields["messages"])
            expected = [*removed_answers, *(m.get(ADDED_ANSWER_FIELD) for m in messages)]
            for index, message in enumerate(session.messages):
                if message.get(ADDED_ANSWER_FIELD) and message[ADDED_ANSWER_FIELD] not in expected:
                    kept.append({"index": min(index, len(messages)), "message": message})
                    messages.insert(index, message)
            fields["messages"] = messages
        return kept if self.update(session_id, **fields) else None

    @holds_file_lock()
    def append_message(self, session_id: str, message: dict, untrusted_content: bool = False) -> bool:
        sessions = self._load()
        session = next((s for s in sessions if s.id == session_id), None)
        if not session:
            return False
        self.before_saving_messages([message])
        session.messages.append(message)
        session.untrusted_content = session.untrusted_content or untrusted_content
        session.updated = datetime.now(timezone.utc).isoformat()
        self._save(sessions)
        return True

    @holds_file_lock()
    def place_reply(self, session_id: str, reply_index: int, reply: dict, trusted: bool = False,
                    run_id: str = "") -> bool:
        sessions = self._load()
        session = next((s for s in sessions if s.id == session_id), None)
        if not session or reply_index < 1 or len(session.messages) < reply_index:
            return False
        placed = session.messages[reply_index:reply_index + 1]
        if placed and not is_cut_short_note_of(run_id, placed[0]):
            return False
        asked = session.messages[reply_index - 1]
        if not isinstance(asked, dict) or asked.get("role") != "user":
            return False
        self.before_saving_messages([reply])
        session.messages[reply_index:reply_index + 1] = [reply]
        if trusted:
            session.starfire_replies = [*session.starfire_replies, reply_digest(str(reply.get("content") or ""))][
                -MAX_KEPT_REPLY_DIGESTS:]
        session.updated = datetime.now(timezone.utc).isoformat()
        self._save(sessions)
        return True

    @holds_file_lock()
    def compact(self, session_id: str, older: list[dict], summary: dict) -> bool:
        sessions = self._load()
        session = next((s for s in sessions if s.id == session_id), None)
        if not session or not older or session.messages[:len(older)] != older:
            return False
        session.compactions = [*session.compactions,
                               {"at": datetime.now(timezone.utc).isoformat(), "messages": older, "summary": summary}][-MAX_KEPT_COMPACTIONS:]
        session.messages = [summary, *session.messages[len(older):]]
        session.updated = datetime.now(timezone.utc).isoformat()
        self._save(sessions)
        return True

    @holds_file_lock()
    def undo_compaction(self, session_id: str) -> int:
        sessions = self._load()
        session = next((s for s in sessions if s.id == session_id), None)
        if not session or not session.compactions:
            return 0
        latest = session.compactions[-1]
        if not session.messages or session.messages[0] != latest.get("summary"):
            return 0
        session.messages = [*latest["messages"], *session.messages[1:]]
        session.compactions = session.compactions[:-1]
        digest = reply_digest(str(latest["summary"].get("content") or ""))
        session.starfire_replies = [d for d in session.starfire_replies if d != digest]
        session.updated = datetime.now(timezone.utc).isoformat()
        self._save(sessions)
        return len(latest["messages"])

    @holds_file_lock()
    def delete(self, session_id: str) -> bool:
        sessions = self._load()
        remaining = [s for s in sessions if s.id != session_id]
        if len(remaining) == len(sessions):
            return False
        self._save(remaining)
        return True

    @holds_file_lock()
    def set_archived_all(self, archived: bool) -> int:
        sessions = self._load()
        changed = [s for s in sessions if s.archived != archived]
        for s in changed:
            s.archived = archived
        if changed:
            self._save(sessions)
        return len(changed)

    @holds_file_lock()
    def delete_all(self) -> int:
        count = len(self._load())
        self._save([])
        return count

    def in_project(self, project_id: str) -> list[ChatSession]:
        return [s for s in self._load() if s.project_id == project_id]

    @holds_file_lock()
    def release_project(self, project_id: str) -> int:
        sessions = self._load()
        released = [s for s in sessions if s.project_id == project_id]
        for s in released:
            s.project_id = ""
        if released:
            self._save(sessions)
        return len(released)

    @holds_file_lock()
    def delete_project_chats(self, project_id: str) -> int:
        sessions = self._load()
        remaining = [s for s in sessions if s.project_id != project_id]
        if len(remaining) != len(sessions):
            self._save(remaining)
        return len(sessions) - len(remaining)

    @holds_file_lock()
    def clear_folder(self, folder_id: str) -> None:
        sessions = self._load()
        moved = [s for s in sessions if s.folder_id == folder_id]
        for s in moved:
            s.folder_id = ""
        if moved:
            self._save(sessions)
