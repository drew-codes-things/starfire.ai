from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import contextmanager
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

PASSWORD_CHANGED = "the password of this account was changed"
SIGNED_OUT_EVERYWHERE = "this account was signed out everywhere"
ACCOUNT_CLOSED = "this account was disabled or removed"
SECONDS_TO_END_CLEANLY = 4
SECONDS_TO_END_AT_ONCE = 2


class Ended(Exception):

    def __init__(self, change: str):
        super().__init__(change)
        self.change = change


def stopped(what: str, change: str) -> str:
    return f"{change}, so the {what} was stopped"


@dataclass(eq=False)
class Work:
    user_id: str | None
    end: Callable[[str], None]
    loop: asyncio.AbstractEventLoop
    goes_on_while_open: bool = False
    over: threading.Event = field(default_factory=threading.Event)


_open: set[Work] = set()
_changes: dict[str, list[str]] = {}
_guard = threading.Lock()


def begin(user_id: str | None, end: Callable[[str], None], goes_on_while_open: bool = False) -> Work:
    work = Work(user_id, end, asyncio.get_running_loop(), goes_on_while_open)
    with _guard:
        _open.add(work)
    return work


def _changes_of(user_id: str | None) -> list[str]:
    with _guard:
        return list(_changes.get(user_id, []))


def finish(work: Work) -> None:
    with _guard:
        _open.discard(work)
    work.over.set()


@contextmanager
def ending_this_task(user_id: str | None, goes_on_while_open: bool = False):
    task, reasons = asyncio.current_task(), []

    def end(reason: str) -> None:
        reasons.append(reason)
        task.cancel()

    work = begin(user_id, end, goes_on_while_open)
    try:
        yield
    except asyncio.CancelledError:
        if not reasons:
            raise
        for _ in reasons:
            task.uncancel()
        raise Ended(reasons[0]) from None
    finally:
        finish(work)


def ended_with_the_account(chunks: AsyncIterator[bytes], user_id: str | None, last_line: Callable[[str], bytes]):
    return _until_a_change(chunks, user_id, last_line, len(_changes_of(user_id)))


async def _until_a_change(chunks: AsyncIterator[bytes], user_id: str | None, last_line: Callable[[str], bytes],
                          changes_before: int):
    reasons = _changes_of(user_id)[changes_before:]
    reading: list[asyncio.Task] = []

    def end(reason: str) -> None:
        reasons.append(reason)
        for task in reading:
            task.cancel()

    work = begin(user_id, end)
    try:
        while not reasons:
            task = asyncio.current_task()
            reading.append(task)
            try:
                chunk = await anext(chunks)
            except StopAsyncIteration:
                return
            except asyncio.CancelledError:
                if not reasons:
                    raise
                for _ in reasons:
                    task.uncancel()
                break
            finally:
                reading.clear()
            yield chunk
        yield last_line(reasons[0])
    finally:
        try:
            await chunks.aclose()
        finally:
            finish(work)


async def awaited_by_the_account(chunks: AsyncIterator[bytes], user_id: str | None):
    work = begin(user_id, lambda _: None)
    try:
        async for chunk in chunks:
            yield chunk
    finally:
        try:
            await chunks.aclose()
        finally:
            finish(work)


def _still_open(user_id: str, account_is_closed: bool) -> list[Work]:
    with _guard:
        return [work for work in _open
                if work.user_id == user_id and (account_is_closed or not work.goes_on_while_open)]


def _tell_to_end(work: Work, reason: str) -> None:
    try:
        work.loop.call_soon_threadsafe(work.end, reason)
    except RuntimeError:
        finish(work)


def _end_within(seconds: float, user_id: str, reason: str) -> bool:
    deadline, told = time.monotonic() + seconds, set()
    while still_open := _still_open(user_id, reason == ACCOUNT_CLOSED):
        for work in still_open:
            if work not in told:
                told.add(work)
                _tell_to_end(work, reason)
        if not still_open[0].over.wait(max(0.0, deadline - time.monotonic())):
            return False
    return True


def end_everything_of(user_id: str, reason: str) -> None:
    with _guard:
        _changes.setdefault(user_id, []).append(reason)
    if not (_end_within(SECONDS_TO_END_CLEANLY, user_id, reason) or _end_within(SECONDS_TO_END_AT_ONCE, user_id, reason)):
        logger.warning("%d reply or stream of account %s was told to end and did not in time",
                       len(_still_open(user_id, reason == ACCOUNT_CLOSED)), user_id)
