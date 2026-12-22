from __future__ import annotations

import asyncio
import logging
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import change_watch
import permissions
import routes
import user_data
from app_key_api import caller_address, presented_key
from auth import LOCKOUT_SECONDS, LoginLimiter
from generation_quota import GenerationQuota

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/hooks")
BAD_SECRET_MAX_FAILURES = 10
CALLS_PER_MINUTE = 30
BUSY_RETRY_SECONDS = 30
MAX_WAKES_AT_ONCE = 4
MAX_WAKES_AT_ONCE_PER_ACCOUNT = 2
NOT_VALID = "this webhook address or secret is not valid"
TOO_MANY_WAKES = "Too many webhook automations are asking a model right now, so this one was not started."
bad_secret_limiter = LoginLimiter(max_failures=BAD_SECRET_MAX_FAILURES, lockout_seconds=LOCKOUT_SECONDS)
hook_calls = GenerationQuota()
running_wakes: dict[asyncio.Task, str] = {}


def _answer(status: int, woke: bool, reason: str, retry_after: int = 0) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse({"woke": woke, "reason": reason}, status_code=status, headers=headers)


def _refuse_locked_out(request: Request) -> JSONResponse | None:
    wait = bad_secret_limiter.seconds_locked(caller_address(request))
    if not wait:
        return None
    return _answer(429, False, f"too many wrong webhook secrets from this address - try again in {wait} s", wait)


def _refuse_wrong_secret(request: Request) -> JSONResponse:
    bad_secret_limiter.record_failure(caller_address(request))
    logger.warning("refused a wrong webhook secret from %s", caller_address(request))
    return _answer(401, False, NOT_VALID)


def _hooked_task(user_id: str, task_id: str, secret: str):
    if not secret or not user_data.USER_ID_RE.match(user_id):
        return None
    if not routes._account_holds(user_id, permissions.needs_of_task((), ())):
        return None
    with user_data.run_as(user_id):
        task = routes.tasks.get(task_id)
    if not task or task.watch.get("kind") != change_watch.WEBHOOK:
        return None
    given = change_watch.token_digest(secret)
    return task if secrets.compare_digest(given, task.watch.get("token_digest", "")) else None


def _has_room_for_a_wake(account: str) -> bool:
    accounts = list(running_wakes.values())
    return len(accounts) < MAX_WAKES_AT_ONCE and accounts.count(account) < MAX_WAKES_AT_ONCE_PER_ACCOUNT


def _start_wake(task, change, key: str) -> None:
    wake = asyncio.create_task(routes.scheduler.wake(task, change))
    running_wakes[wake] = routes.tasks.path

    def finished(done: asyncio.Task) -> None:
        running_wakes.pop(done, None)
        change_watch.release(key)
        if not done.cancelled() and done.exception():
            logger.error("a webhook automation failed", exc_info=done.exception())

    wake.add_done_callback(finished)


def _receive(task, body: bytes) -> JSONResponse:
    key = change_watch.run_key(routes.tasks, task.id)
    if not change_watch.claim(key):
        return _answer(429, False, change_watch.BUSY, BUSY_RETRY_SECONDS)
    change = None
    try:
        change, answer = _judge(task, body, key)
    finally:
        if change is None:
            change_watch.release(key)
    if change:
        _start_wake(task, change, key)
    return answer


def _judge(task, body: bytes, key: str) -> tuple[change_watch.Change | None, JSONResponse]:
    states = change_watch.state_store(routes.tasks)
    try:
        value = change_watch.picked_value(change_watch.parsed_json(body), task.watch.get("field", ""))
    except change_watch.CheckFailed as error:
        return None, _answer(422, False, change_watch.note_failure(states, task.id, error))
    change = change_watch.compare(states, task.id, value, change_watch.source_of(task.watch))
    if change is None:
        return None, _answer(200, False, states.get(task.id).get("reason", ""))
    if not _has_room_for_a_wake(routes.tasks.path):
        return None, _answer(429, False, TOO_MANY_WAKES, BUSY_RETRY_SECONDS)
    refusal = change_watch.webhook_wakes.take(key, change_watch.WAKES_PER_MINUTE, change_watch.WAKES_PER_DAY)
    if refusal:
        reason = f"The value changed too often, so the model was not asked; try again in {refusal.retry_after_seconds} s."
        change_watch.note(states, task.id, "held", reason)
        return None, _answer(429, False, reason, refusal.retry_after_seconds)
    return change, _answer(202, True, change_watch.WAKING)


@router.post("/{user_id}/{task_id}")
async def receive_hook(user_id: str, task_id: str, request: Request):
    locked_out = _refuse_locked_out(request)
    if locked_out:
        return locked_out
    secret = presented_key(request)
    task = _hooked_task(user_id, task_id, secret)
    if task is None:
        return _refuse_wrong_secret(request)
    refusal = hook_calls.take(f"{user_id}/{task_id}", CALLS_PER_MINUTE, 0)
    if refusal:
        return _answer(429, False, "too many calls to this webhook", refusal.retry_after_seconds)
    body = await request.body()
    task = _hooked_task(user_id, task_id, secret)
    if task is None:
        return _answer(401, False, NOT_VALID)
    with user_data.run_as(user_id):
        if task.status != "active":
            return _answer(200, False, change_watch.PAUSED)
        return _receive(task, body)
