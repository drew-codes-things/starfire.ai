from __future__ import annotations

import os
import uuid
from dataclasses import asdict, dataclass, field

from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from watch_state import WatchStateStore

VALID_SCHEDULES = {"once", "daily", "weekly", "cron"}
WEBHOOK_SCHEDULE = "webhook"

@dataclass
class ScheduledTask:
    id: str
    name: str
    prompt: str
    schedule: str
    scheduled_time: str = ""
    scheduled_day: str = ""
    cron_expression: str = ""
    status: str = "active"
    endpoint_id: str = ""
    model: str = ""
    enabled_mcp_servers: list[str] = field(default_factory=list)
    enabled_builtin_tools: list[str] = field(default_factory=list)
    next_run: str = ""
    last_run: str = ""
    run_count: int = 0
    watch: dict = field(default_factory=dict)

@dataclass
class TaskRun:
    id: str
    task_id: str
    started: str
    finished: str = ""
    status: str = "running"
    output: str = ""
    steps: list[dict] = field(default_factory=list)
    note: str = ""
    parent_id: str = ""

def _as_older_versions_can_read(task: ScheduledTask) -> dict:
    if task.schedule == WEBHOOK_SCHEDULE:
        return {**asdict(task), "next_run": "", "webhook_retry": task.next_run}
    return asdict(task)

class TaskStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "tasks.json")

    def _load(self) -> list[ScheduledTask]:
        raw = read_json_store(self.path, list)
        if raw is None:
            return []
        tasks = []
        for item in raw:
            if not isinstance(item, dict) or "id" not in item or "prompt" not in item:
                continue
            tasks.append(ScheduledTask(
                id=item["id"], name=item.get("name", ""), prompt=item["prompt"],
                schedule=item.get("schedule", "once"),
                scheduled_time=item.get("scheduled_time", ""),
                scheduled_day=item.get("scheduled_day", ""),
                cron_expression=item.get("cron_expression", ""),
                status=item.get("status", "active"),
                endpoint_id=item.get("endpoint_id", ""), model=item.get("model", ""),
                enabled_mcp_servers=item.get("enabled_mcp_servers", []),
                enabled_builtin_tools=item.get("enabled_builtin_tools", []),
                next_run=item.get("webhook_retry") or item.get("next_run", ""), last_run=item.get("last_run", ""),
                run_count=item.get("run_count", 0),
                watch=item.get("watch") or {},
            ))
        return tasks

    def _save(self, tasks: list[ScheduledTask]) -> None:
        atomic_write_json(self.path, [_as_older_versions_can_read(t) for t in tasks])

    def list(self) -> list[ScheduledTask]:
        return self._load()

    def get(self, task_id: str) -> ScheduledTask | None:
        for t in self._load():
            if t.id == task_id:
                return t
        return None

    @holds_file_lock()
    def add(self, task: ScheduledTask) -> ScheduledTask:
        if not task.id:
            task.id = uuid.uuid4().hex[:12]
        tasks = self._load()
        tasks.append(task)
        self._save(tasks)
        return task

    @holds_file_lock()
    def update(self, task_id: str, **fields) -> bool:
        tasks = self._load()
        found = False
        for t in tasks:
            if t.id == task_id:
                for k, v in fields.items():
                    if hasattr(t, k):
                        setattr(t, k, v)
                found = True
        if found:
            self._save(tasks)
        return found

    @holds_file_lock()
    def delete(self, task_id: str) -> bool:
        tasks = self._load()
        remaining = [t for t in tasks if t.id != task_id]
        if len(remaining) == len(tasks):
            return False
        self._save(remaining)
        WatchStateStore(os.path.dirname(self.path)).delete(task_id)
        return True

class TaskRunStore:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "task_runs.json")

    def _load(self) -> list[TaskRun]:
        raw = read_json_store(self.path, list)
        if raw is None:
            return []
        runs = []
        for item in raw:
            if not isinstance(item, dict) or "id" not in item or "task_id" not in item:
                continue
            runs.append(TaskRun(
                id=item["id"], task_id=item["task_id"], started=item.get("started", ""),
                finished=item.get("finished", ""), status=item.get("status", "running"),
                output=item.get("output", ""), steps=item.get("steps") or [], note=item.get("note", ""),
                parent_id=item.get("parent_id", ""),
            ))
        return runs

    def _save(self, runs: list[TaskRun]) -> None:
        atomic_write_json(self.path, [asdict(r) for r in runs])

    @holds_file_lock()
    def add(self, run: TaskRun) -> TaskRun:
        if not run.id:
            run.id = uuid.uuid4().hex[:12]
        runs = self._load()
        runs.append(run)
        self._save(runs)
        return run

    @holds_file_lock()
    def update(self, run_id: str, **fields) -> bool:
        runs = self._load()
        found = False
        for r in runs:
            if r.id == run_id:
                for k, v in fields.items():
                    if hasattr(r, k):
                        setattr(r, k, v)
                found = True
        if found:
            self._save(runs)
        return found

    def for_task(self, task_id: str, limit: int = 20) -> list[TaskRun]:
        runs = [r for r in self._load() if r.task_id == task_id]
        return sorted(runs, key=lambda r: r.started, reverse=True)[:limit]

    def recent(self, limit: int = 50) -> list[TaskRun]:
        runs = self._load()
        return sorted(runs, key=lambda r: r.started, reverse=True)[:limit]
