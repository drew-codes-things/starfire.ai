from __future__ import annotations

import os
from dataclasses import asdict, dataclass

from atomic_io import atomic_write_json, holds_file_lock, read_json_store

MARKS_FILE = "channel_marks.json"


@dataclass
class Mark:
    read: int | None = None
    muted: bool = False


def _mark_from(item) -> Mark:
    if not isinstance(item, dict):
        return Mark()
    read = item.get("read")
    return Mark(read if isinstance(read, int) else None, item.get("muted") is True)


class ChannelMarkStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, MARKS_FILE)

    def all(self) -> dict[str, Mark]:
        return {channel_id: _mark_from(item) for channel_id, item in (read_json_store(self.path, dict) or {}).items()}

    def get(self, channel_id: str) -> Mark:
        return self.all().get(channel_id, Mark())

    def _save(self, marks: dict[str, Mark]) -> None:
        atomic_write_json(self.path, {channel_id: asdict(mark) for channel_id, mark in marks.items()})

    @holds_file_lock()
    def set(self, channel_id: str, read: int | None = None, muted: bool | None = None) -> Mark:
        marks = self.all()
        mark = marks.get(channel_id, Mark())
        if read is not None:
            mark.read = read
        if muted is not None:
            mark.muted = muted
        self._save({**marks, channel_id: mark})
        return mark

    @holds_file_lock()
    def forget(self, channel_id: str) -> None:
        marks = self.all()
        if marks.pop(channel_id, None):
            self._save(marks)
