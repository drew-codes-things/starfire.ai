from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from croniter import croniter

import user_data
import work_scope
from task_store import ScheduledTask, TaskRun, TaskRunStore, TaskStore
from thread_store import LOST, LOST_NOTE, STOPPED

logger = logging.getLogger(__name__)

TICK_SECONDS = 30
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

def compute_next_run(schedule: str, scheduled_time: str = "", scheduled_day: str = "",
                      cron_expression: str = "", after: datetime | None = None) -> str:
    now = after or datetime.now(timezone.utc)

    if schedule == "cron":
        if not cron_expression:
            raise ValueError("cron_expression is required for schedule='cron'")
        return croniter(cron_expression, now).get_next(datetime).isoformat()

    hour, minute = 9, 0
    if scheduled_time:
        try:
            hour, minute = (int(p) for p in scheduled_time.split(":", 1))
        except ValueError:
            logger.warning("scheduled time %r is not HH:MM, so the task runs at %02d:%02d", scheduled_time, hour, minute)

    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if schedule == "once" or schedule == "daily":
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate.isoformat()

    if schedule == "weekly":
        target_weekday = _WEEKDAYS.index(scheduled_day.lower()) if scheduled_day.lower() in _WEEKDAYS else candidate.weekday()
        days_ahead = (target_weekday - candidate.weekday()) % 7
        candidate += timedelta(days=days_ahead)
        if candidate <= now:
            candidate += timedelta(days=7)
        return candidate.isoformat()

    raise ValueError(f"unknown schedule type: {schedule}")

@dataclass
class LiveRun:
    owner: str | None
    job: asyncio.Task
    scope: work_scope.WorkScope

    def stop(self) -> None:
        self.scope.stop()
        self.job.cancel()

live_runs: dict[str, LiveRun] = {}

def settle_lost_runs(task_runs: TaskRunStore) -> None:
    for run in task_runs.recent():
        if run.status == "running" and run.id not in live_runs:
            task_runs.update(run.id, status=LOST, note=LOST_NOTE, finished=datetime.now(timezone.utc).isoformat())

def _finish_run(task_runs: TaskRunStore, run_id: str, scope: work_scope.WorkScope, **changes) -> None:
    task_runs.update(run_id, finished=datetime.now(timezone.utc).isoformat(), steps=list(scope.steps), **changes)

async def _run_task(task: ScheduledTask, task_runs: TaskRunStore, chat_fn) -> None:
    started = datetime.now(timezone.utc).isoformat()
    parent = work_scope.current.get()
    run = task_runs.add(TaskRun(id="", task_id=task.id, started=started, status="running",
                                parent_id=parent.id if parent else ""))
    scope = work_scope.WorkScope(run.id)
    scope.on_change = lambda: task_runs.update(run.id, steps=list(scope.steps))

    async def work() -> str:
        return await chat_fn(task.endpoint_id, task.model, task.prompt,
                             task.enabled_mcp_servers, task.enabled_builtin_tools)

    with work_scope.entered(scope):
        job = asyncio.ensure_future(work())
    live = live_runs[run.id] = LiveRun(user_data.current_user_id.get(), job, scope)
    if parent:
        parent.when_stopped(live.stop)
    try:
        _finish_run(task_runs, run.id, scope, status="ok", output=await job)
    except asyncio.CancelledError:
        if not scope.stop_requested:
            raise
        _finish_run(task_runs, run.id, scope, status=STOPPED, note="; ".join(scope.could_not_stop))
        if asyncio.current_task().cancelling():
            raise
    except Exception as e:
        logger.warning("task %s (%s) failed: %s", task.id, task.name, e)
        _finish_run(task_runs, run.id, scope, status="error", output=str(e))
    finally:
        live_runs.pop(run.id, None)

class TaskScheduler:
    def __init__(self, tasks: TaskStore, task_runs: TaskRunStore, chat_fn, user_ids_fn=None):
        self.tasks = tasks
        self.task_runs = task_runs
        self.chat_fn = chat_fn
        self.user_ids_fn = user_ids_fn
        self._stop = asyncio.Event()

    async def run_loop(self):
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception as e:
                logger.warning("task scheduler tick failed: %s", e)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
            except asyncio.TimeoutError:
                logger.debug("task scheduler woke after %ss", TICK_SECONDS)

    def stop(self):
        self._stop.set()

    async def _tick(self):
        if self.user_ids_fn is None:
            await self._tick_current_user()
            return
        for user_id in self.user_ids_fn():
            with user_data.run_as(user_id):
                try:
                    await self._tick_current_user()
                except Exception as e:
                    logger.warning("task scheduler tick failed for user %s: %s", user_id, e)

    async def _tick_current_user(self):
        now = datetime.now(timezone.utc).isoformat()
        for task in self.tasks.list():
            if task.status != "active" or not task.next_run or task.next_run > now:
                continue
            await self.run_now(task)

    async def run_now(self, task: ScheduledTask) -> None:
        await _run_task(task, self.task_runs, self.chat_fn)
        updates = {
            "last_run": datetime.now(timezone.utc).isoformat(),
            "run_count": task.run_count + 1,
        }
        if task.schedule == "once":
            updates["status"] = "paused"
        else:
            updates["next_run"] = compute_next_run(task.schedule, task.scheduled_time,
                                                     task.scheduled_day, task.cron_expression)
        self.tasks.update(task.id, **updates)
