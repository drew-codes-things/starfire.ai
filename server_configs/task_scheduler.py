from __future__ import annotations

import asyncio
import functools
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from croniter import croniter

import account_work
import change_watch
import user_data
import work_scope
from task_store import ScheduledTask, TaskRun, TaskRunStore, TaskStore
from thread_store import LOST, LOST_NOTE, STOPPED

logger = logging.getLogger(__name__)

TICK_SECONDS = 30
MAX_RUNS_AT_ONCE = 6
MAX_RUNS_AT_ONCE_PER_ACCOUNT = 2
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

def _stop_runs_of(owner: str | None) -> None:
    for live in list(live_runs.values()):
        if live.owner == owner:
            live.stop()

def settle_lost_runs(task_runs: TaskRunStore) -> None:
    for run in task_runs.recent():
        if run.status == "running" and run.id not in live_runs:
            task_runs.update(run.id, status=LOST, note=LOST_NOTE, finished=datetime.now(timezone.utc).isoformat())

def _finish_run(task_runs: TaskRunStore, run_id: str, scope: work_scope.WorkScope, **changes) -> None:
    task_runs.update(run_id, finished=datetime.now(timezone.utc).isoformat(), steps=list(scope.steps), **changes)

def _nothing_to_settle() -> None:
    return None

def _any_account_may_run(user_id: str | None) -> bool:
    return True

async def _run_task(task: ScheduledTask, task_runs: TaskRunStore, chat_fn,
                    may_run_fn: Callable[[str | None], bool] = _any_account_may_run, **settings) -> bool:
    owner = user_data.current_user_id.get()
    may_go_on = functools.partial(may_run_fn, owner)
    work = account_work.begin(owner, lambda _: _stop_runs_of(owner), goes_on_while_open=True, may_go_on=may_go_on)
    try:
        return await _registered_run(task, task_runs, chat_fn, may_go_on, **settings)
    finally:
        account_work.finish(work)

async def _registered_run(task: ScheduledTask, task_runs: TaskRunStore, chat_fn, may_go_on: Callable[[], bool],
                          prompt: str = "", settle: Callable[[], None] = _nothing_to_settle, **options) -> bool:
    started = datetime.now(timezone.utc).isoformat()
    parent = work_scope.current.get()
    run = task_runs.add(TaskRun(id="", task_id=task.id, started=started, status="running",
                                parent_id=parent.id if parent else ""))
    scope = work_scope.WorkScope(run.id, may_go_on=may_go_on)
    scope.on_change = lambda: task_runs.update(run.id, steps=list(scope.steps))

    async def work() -> str:
        return await chat_fn(task.endpoint_id, task.model, prompt or task.prompt,
                             task.enabled_mcp_servers, task.enabled_builtin_tools, **options)

    with work_scope.entered(scope):
        job = asyncio.ensure_future(work())
    live = live_runs[run.id] = LiveRun(user_data.current_user_id.get(), job, scope)
    if parent:
        parent.when_stopped(live.stop)
    try:
        _finish_run(task_runs, run.id, scope, status="ok", output=await job)
    except asyncio.CancelledError:
        if not scope.stop_requested:
            _settle_if_its_page_says_stop_later(parent, settle)
            raise
        _finish_stopped_run(task_runs, run.id, scope)
        if asyncio.current_task().cancelling():
            settle()
            raise
    except Exception as e:
        if not scope.stop_requested:
            logger.warning("task %s (%s) failed: %s", task.id, task.name, e)
            _finish_run(task_runs, run.id, scope, status="error", output=str(e))
            return False
        logger.info("task %s (%s) failed while it was being stopped: %s", task.id, task.name, e)
        _finish_stopped_run(task_runs, run.id, scope)
    finally:
        live_runs.pop(run.id, None)
    settle()
    return True

def _finish_stopped_run(task_runs: TaskRunStore, run_id: str, scope: work_scope.WorkScope) -> None:
    _finish_run(task_runs, run_id, scope, status=STOPPED, note="; ".join(scope.could_not_stop))

def _settle_if_its_page_says_stop_later(parent: work_scope.WorkScope | None, settle: Callable[[], None]) -> None:
    if parent and parent.ends_with_its_reader:
        parent.when_stopped(settle)

class TaskScheduler:
    def __init__(self, tasks: TaskStore, task_runs: TaskRunStore, chat_fn, user_ids_fn=None,
                 may_run_fn=_any_account_may_run):
        self.tasks = tasks
        self.task_runs = task_runs
        self.chat_fn = chat_fn
        self.user_ids_fn = user_ids_fn
        self.may_run_fn = may_run_fn
        self._stop = asyncio.Event()
        self._started: set[str] = set()
        self._slots = asyncio.Semaphore(MAX_RUNS_AT_ONCE)
        self._account_slots = defaultdict(lambda: asyncio.Semaphore(MAX_RUNS_AT_ONCE_PER_ACCOUNT))

    async def run_loop(self):
        ticks: set[asyncio.Task] = set()

        def tick_ended(tick: asyncio.Task) -> None:
            ticks.discard(tick)
            if not tick.cancelled() and tick.exception():
                logger.warning("task scheduler tick failed: %s", tick.exception())

        try:
            while not self._stop.is_set():
                tick = asyncio.create_task(self._tick())
                ticks.add(tick)
                tick.add_done_callback(tick_ended)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
                except asyncio.TimeoutError:
                    logger.debug("task scheduler woke after %ss", TICK_SECONDS)
        finally:
            for tick in ticks:
                tick.cancel()
            await asyncio.gather(*ticks, return_exceptions=True)

    def stop(self):
        self._stop.set()

    async def _tick(self):
        if self.user_ids_fn is None:
            await asyncio.gather(*self._start_due_tasks())
            return
        runs = []
        for user_id in self.user_ids_fn():
            with user_data.run_as(user_id):
                try:
                    runs += self._start_due_tasks()
                except Exception as e:
                    logger.warning("task scheduler tick failed for user %s: %s", user_id, e)
        await asyncio.gather(*runs)

    def _start_due_tasks(self) -> list[asyncio.Task]:
        runs = []
        for task in self.tasks.list():
            key = change_watch.run_key(self.tasks, task.id)
            if key in self._started or not self._is_due(task):
                continue
            self._started.add(key)
            run = asyncio.create_task(self._run_in_turn(task.id))
            run.add_done_callback(lambda _finished, key=key: self._started.discard(key))
            runs.append(run)
        return runs

    def _is_due(self, task: ScheduledTask | None) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        return task is not None and task.status == "active" and bool(task.next_run) and task.next_run <= now

    async def _run_in_turn(self, task_id: str) -> None:
        async with self._account_slots[self.tasks.path], self._slots:
            try:
                task = self.tasks.get(task_id)
                if self._is_due(task):
                    await self._run_due_task(task)
            except Exception as e:
                logger.warning("scheduled task %s failed: %s", task_id, e)

    async def _run_due_task(self, task: ScheduledTask) -> None:
        if task.schedule == change_watch.WEBHOOK_SCHEDULE:
            await self._retry_webhook(task)
        else:
            await self.run_now(task)

    async def run_now(self, task: ScheduledTask) -> str:
        if not task.watch:
            record = functools.partial(self._record_run, task, woke=True)
            if not await _run_task(task, self.task_runs, self.chat_fn, self.may_run_fn, settle=record):
                record()
            return ""
        if task.watch.get("kind") == change_watch.WEBHOOK:
            return change_watch.BY_WEBHOOK
        key = change_watch.run_key(self.tasks, task.id)
        if not change_watch.claim(key):
            return change_watch.BUSY
        try:
            return await self._check_then_wake(task)
        finally:
            change_watch.release(key)

    async def _check_then_wake(self, task: ScheduledTask) -> str:
        states = change_watch.state_store(self.tasks)
        value, failure, change = "", None, None
        try:
            value = await change_watch.fetched_value(task.watch)
        except change_watch.CheckFailed as error:
            failure = error
        if not self._still_wanted(task):
            return change_watch.PAUSED if self.tasks.get(task.id) else ""
        if failure:
            change_watch.note_failure(states, task.id, failure)
        else:
            change = change_watch.compare(states, task.id, value, change_watch.source_of(task.watch))
        if change:
            await self.wake(task, change)
        else:
            self._record_run(task, woke=False)
        return states.get(task.id).get("reason", "")

    def _still_wanted(self, task: ScheduledTask) -> bool:
        current = self.tasks.get(task.id)
        return current is not None and current.status in ("active", task.status)

    async def wake(self, task: ScheduledTask, change: change_watch.Change) -> None:
        if not self._still_wanted(task):
            return
        states = change_watch.state_store(self.tasks)
        change_watch.begin(states, change)
        next_try = self._next_try(task, change)
        self.tasks.update(task.id, next_run=next_try)
        ran = await _run_task(task, self.task_runs, self.chat_fn, self.may_run_fn, prompt=change.prompt(task.prompt),
                              settle=functools.partial(self._settle_change, task, change),
                              woken=True, web_chosen=bool(task.watch.get("web")))
        if ran or self.tasks.get(task.id) is None:
            return
        change_watch.not_delivered(states, change)
        self._record_run(task, woke=True)
        self.tasks.update(task.id, next_run=next_try)

    def _settle_change(self, task: ScheduledTask, change: change_watch.Change) -> None:
        states = change_watch.state_store(self.tasks)
        if self.tasks.get(task.id) is None or not change_watch.is_latest_try(states, change):
            return
        change_watch.delivered(states, change)
        self._record_run(task, woke=True)

    def _next_try(self, task: ScheduledTask, change: change_watch.Change) -> str:
        if change_watch.may_retry_soon(task.watch, change):
            return change_watch.retry_time(change)
        return self._next_scheduled_run(task)

    def _next_scheduled_run(self, task: ScheduledTask) -> str:
        if task.schedule == change_watch.WEBHOOK_SCHEDULE:
            return ""
        return compute_next_run(task.schedule, task.scheduled_time, task.scheduled_day, task.cron_expression)

    async def _retry_webhook(self, task: ScheduledTask) -> None:
        key = change_watch.run_key(self.tasks, task.id)
        if not change_watch.claim(key):
            return
        try:
            states = change_watch.state_store(self.tasks)
            change = change_watch.undelivered(states, task.id, change_watch.source_of(task.watch))
            if change:
                await self.wake(task, change)
            else:
                self.tasks.update(task.id, next_run="")
        finally:
            change_watch.release(key)

    def _record_run(self, task: ScheduledTask, woke: bool) -> None:
        updates = {}
        if woke:
            current = self.tasks.get(task.id)
            updates = {"last_run": datetime.now(timezone.utc).isoformat(),
                       "run_count": (current or task).run_count + 1}
        if task.schedule == "once":
            updates["status"] = "paused"
        else:
            updates["next_run"] = self._next_scheduled_run(task)
        self.tasks.update(task.id, **updates)
