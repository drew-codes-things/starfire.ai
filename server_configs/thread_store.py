from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone

from atomic_io import atomic_write_json, holds_file_lock, read_json_store

THREADS_FILE = "threads.json"
MAX_KEPT_THREADS = 100
REPLY = "reply"
QUESTION = "question"
RUNNING = "running"
FINISHED = "finished"
FAILED = "failed"
STOPPED = "stopped"
LOST = "lost"
LOST_NOTE = "starfire restarted while this was running, so the work was lost"


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ThreadRecord:
    id: str
    kind: str
    chat_id: str
    status: str = RUNNING
    started: str = field(default_factory=now_text)
    finished: str = ""
    steps: list[dict] = field(default_factory=list)
    note: str = ""
    asked_chat_id: str = ""
    question: str = ""
    answer: str = ""
    chain: list[str] = field(default_factory=list)
    depth: int = 0
    project_id: str = ""


FIELD_NAMES = frozenset(f.name for f in fields(ThreadRecord))


class ThreadStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, THREADS_FILE)

    def list(self) -> list[ThreadRecord]:
        raw = read_json_store(self.path, list)
        return [ThreadRecord(**{key: value for key, value in item.items() if key in FIELD_NAMES})
                for item in raw or []
                if isinstance(item, dict) and all(key in item for key in ("id", "kind", "chat_id"))]

    def get(self, thread_id: str) -> ThreadRecord | None:
        return next((record for record in self.list() if record.id == thread_id), None)

    def _save(self, records: list[ThreadRecord]) -> None:
        atomic_write_json(self.path, [asdict(record) for record in records])

    @holds_file_lock()
    def add(self, record: ThreadRecord) -> ThreadRecord:
        records = [*self.list(), record]
        excess = len(records) - MAX_KEPT_THREADS
        droppable = [r.id for r in records if r.status != RUNNING][:max(0, excess)]
        self._save([r for r in records if r.id not in droppable])
        return record

    @holds_file_lock()
    def keep_chats(self, chat_ids: set[str]) -> list[ThreadRecord]:
        records = self.list()
        return self._drop([r for r in records if not {r.chat_id, r.asked_chat_id or r.chat_id} <= chat_ids], records)

    @holds_file_lock()
    def drop_project_questions(self, project_id: str, chat_ids: set[str]) -> list[ThreadRecord]:
        records = self.list()
        return self._drop([r for r in records if r.kind == QUESTION
                           and (r.project_id == project_id or chat_ids & {r.chat_id, r.asked_chat_id})], records)

    def _drop(self, dropped: list[ThreadRecord], records: list[ThreadRecord]) -> list[ThreadRecord]:
        if dropped:
            self._save([r for r in records if r not in dropped])
        return dropped

    @holds_file_lock()
    def update(self, thread_id: str, **changes) -> bool:
        records = self.list()
        found = False
        for record in records:
            if record.id == thread_id:
                for key, value in changes.items():
                    setattr(record, key, value)
                found = True
        if found:
            self._save(records)
        return found
