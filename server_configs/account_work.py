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
RIGHTS_LOST = "the role of this account no longer allows this"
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
    may_go_on: Callable[[], bool] | None = None
    over: threading.Event = field(default_factory=threading.Event)


_open: set[Work] = set()
_changes: dict[str, list[str]] = {}
_guard = threading.Lock()


def begin(user_id: str | None, end: Callable[[str], None], goes_on_while_open: bool = False,
          may_go_on: Callable[[], bool] | None = None) -> Work:
    work = Work(user_id, end, asyncio.get_running_loop(), goes_on_while_open, may_go_on)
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
def ending_this_task(user_id: str | None):
    task, reasons = asyncio.current_task(), []

    def end(reason: str) -> None:
        reasons.append(reason)
        task.cancel()

    work = begin(user_id, end)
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
    closing: list[asyncio.Task] = []

    async def close() -> None:
        try:
            await chunks.aclose()
        finally:
            finish(work)

    def end(reason: str) -> None:
        reasons.append(reason)
        if reading:
            reading[0].cancel()
        elif not closing:
            closing.append(asyncio.ensure_future(close()))

    work = begin(user_id, end)
    try:
        while not reasons:
            reading.append(asyncio.current_task())
            try:
                chunk = await anext(chunks)
            except StopAsyncIteration:
                return
            except asyncio.CancelledError:
                if not reasons:
                    raise
                for _ in reasons:
                    reading[0].uncancel()
                break
            finally:
                reading.clear()
            yield chunk
        yield last_line(reasons[0])
    finally:
        if closing:
            await asyncio.wait(closing)
        else:
            await close()


async def awaited_by_the_account(chunks: AsyncIterator[bytes], user_id: str | None):
    reader_is_busy = False

    def end(_: str) -> None:
        if reader_is_busy:
            finish(work)

    work = begin(user_id, end)
    try:
        async for chunk in chunks:
            reader_is_busy = True
            yield chunk
            reader_is_busy = False
    finally:
        try:
            await chunks.aclose()
        finally:
            finish(work)


def _still_open(user_id: str, account_is_closed: bool) -> list[Work]:
    with _guard:
        return [work for work in _open
                if work.user_id == user_id and (account_is_closed or not work.goes_on_while_open)]


def _without_its_rights() -> list[Work]:
    with _guard:
        checked = [work for work in _open if work.may_go_on]
    return [work for work in checked if not (work.over.is_set() or work.may_go_on())]


def _end_if_still_open(work: Work, reason: str) -> None:
    if not work.over.is_set():
        work.end(reason)


def _tell_to_end(work: Work, reason: str) -> None:
    try:
        work.loop.call_soon_threadsafe(_end_if_still_open, work, reason)
    except RuntimeError:
        finish(work)


def _end_within(seconds: float, left: Callable[[], list[Work]], reason: str) -> bool:
    deadline, told = time.monotonic() + seconds, set()
    while still_open := left():
        for work in still_open:
            if work not in told:
                told.add(work)
                _tell_to_end(work, reason)
        if not still_open[0].over.wait(max(0.0, deadline - time.monotonic())):
            return False
    return True


def _end_all(left: Callable[[], list[Work]], reason: str) -> None:
    if not (_end_within(SECONDS_TO_END_CLEANLY, left, reason) or _end_within(SECONDS_TO_END_AT_ONCE, left, reason)):
        for work in left():
            logger.warning("a reply, run or stream of account %s was told to end and did not in time", work.user_id)


def end_everything_of(user_id: str, reason: str) -> None:
    with _guard:
        _changes.setdefault(user_id, []).append(reason)
    _end_all(lambda: _still_open(user_id, reason == ACCOUNT_CLOSED), reason)


def end_what_lost_its_rights() -> None:
    _end_all(_without_its_rights, RIGHTS_LOST)


@contextmanager
def ending_everything_of(user_id: str, reason: str):
    try:
        yield
    finally:
        end_everything_of(user_id, reason)
