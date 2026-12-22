from __future__ import annotations

import os

from atomic_io import atomic_write_json, holds_file_lock, read_json_store


class WatchStateStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "task_watch_state.json")

    def _load(self) -> dict:
        return read_json_store(self.path, dict) or {}

    def get(self, task_id: str) -> dict:
        state = self._load().get(task_id)
        return state if isinstance(state, dict) else {}

    @holds_file_lock()
    def update(self, task_id: str, **fields) -> None:
        states = self._load()
        states[task_id] = {**self.get(task_id), **fields}
        atomic_write_json(self.path, states)

    @holds_file_lock()
    def delete(self, task_id: str) -> None:
        states = self._load()
        if states.pop(task_id, None) is not None:
            atomic_write_json(self.path, states)
