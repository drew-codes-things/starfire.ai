from __future__ import annotations

import atexit
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from auth import SessionStore, accepted_session_token, all_session_tokens

logger = logging.getLogger(__name__)

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MARKS_FILE = "open_replies.json"
PROCESSES_DIR = "running_servers"
LOCKED_BYTE = 1 << 30
CUT_SHORT_NOTE = "(This reply was cut short because the server stopped while writing it.)"
SIGNED_OUT_STOPPED_REPLY = "your sign-in ended (signed out, or the password was changed elsewhere), so the reply was stopped"


def _lock_at_once(handle) -> bool:
    try:
        if os.name == "nt":
            handle.seek(LOCKED_BYTE)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _sign_path(data_dir: str, process_id: str) -> str:
    return os.path.join(data_dir, PROCESSES_DIR, os.path.basename(process_id))


def _remove_sign(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        logger.debug("the sign of life %s could not be removed", path)


class SignOfLife:

    def __init__(self, data_dir: str):
        self.process_id = uuid.uuid4().hex
        self.path = _sign_path(data_dir, self.process_id)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.handle = open(self.path, "a+b")
        if not _lock_at_once(self.handle):
            raise OSError(f"could not lock {self.path}")
        atexit.register(self.end)

    def end(self) -> None:
        self.handle.close()
        _remove_sign(self.path)


_signs: dict[str, SignOfLife] = {}


def this_process(data_dir: str) -> str:
    folder = os.path.realpath(data_dir)
    if folder not in _signs:
        try:
            _signs[folder] = SignOfLife(folder)
        except OSError as error:
            logger.warning("other server processes cannot see that this one runs: %s", error)
            return ""
    return _signs[folder].process_id


def other_process_is_running(data_dir: str, process_id: str) -> bool:
    if not process_id or process_id == this_process(data_dir):
        return False
    path = _sign_path(os.path.realpath(data_dir), process_id)
    try:
        with open(path, "r+b") as handle:
            if not _lock_at_once(handle):
                return True
    except OSError:
        return False
    _remove_sign(path)
    return False


class ReplyMarks:

    def __init__(self, user_dir: str):
        self.path = os.path.join(user_dir, MARKS_FILE)

    def _load(self) -> dict:
        return read_json_store(self.path, dict) or {}

    @holds_file_lock()
    def get(self, session_id: str) -> dict | None:
        mark = self._load().get(session_id)
        return mark if isinstance(mark, dict) else None

    @holds_file_lock()
    def open(self, session_id: str, run_id: str, reply_index: int, process_id: str) -> None:
        marks = self._load()
        marks[session_id] = {"run_id": run_id, "reply_index": reply_index, "process": process_id}
        atomic_write_json(self.path, marks)

    @holds_file_lock()
    def keep_answer(self, session_id: str, run_id: str, question: dict) -> None:
        marks = self._load()
        if (marks.get(session_id) or {}).get("run_id") != run_id:
            return
        marks[session_id]["question"] = question
        atomic_write_json(self.path, marks)

    @holds_file_lock()
    def close(self, session_id: str, run_id: str) -> None:
        marks = self._load()
        if (marks.get(session_id) or {}).get("run_id") != run_id:
            return
        del marks[session_id]
        atomic_write_json(self.path, marks)


def cut_short_reply(mark: dict) -> dict:
    question = mark.get("question")
    return {"role": "assistant", "content": CUT_SHORT_NOTE, "cutShort": True, "runId": mark.get("run_id", ""),
            **({"question": question} if question else {}), "created": datetime.now(timezone.utc).isoformat()}


def settle_cut_short(marks: ReplyMarks, chats, session_id: str, is_being_written: Callable[[dict], bool]) -> None:
    mark = marks.get(session_id)
    if not mark or is_being_written(mark):
        return
    chats.place_reply(session_id, mark.get("reply_index", -1), cut_short_reply(mark))
    marks.close(session_id, mark.get("run_id", ""))


@dataclass(frozen=True)
class SignIn:
    sessions: SessionStore
    token: str | None
    user_id: str | None

    def is_current(self) -> bool:
        return self.token is None or self.sessions.user_id_for(self.token) == self.user_id


def sign_in_of(request, sessions: SessionStore, user_id: str | None) -> SignIn:
    token = accepted_session_token(request, sessions) if all_session_tokens(request) else None
    return SignIn(sessions, token, user_id)


def rewrites_what_is_being_answered(sent: list[dict], stored: list[dict], reply_index: int) -> bool:
    if reply_index < 1:
        return False
    if len(sent) > reply_index + 1:
        return True
    return _words(sent[:reply_index]) != _words(stored[:reply_index])


def _words(messages: list[dict]) -> list[tuple]:
    return [(message.get("role"), message.get("content")) for message in messages]
