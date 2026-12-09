from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from typing import AsyncIterator, Awaitable, Callable

from fastapi import HTTPException

import arty_devices

logger = logging.getLogger(__name__)

SESSION_PATH = f"{arty_devices.API_SUFFIX}/pc-session"
READING, REPLYING, BETWEEN_REPLIES, ENDED = "reading", "replying", "between_replies", "ended"
RENEW_EVERY_SECONDS = 10.0
RENEW_TIMEOUT_SECONDS = 3.0
FIRST_RETRY_SECONDS = 2.0
LONGEST_RETRY_SECONDS = 60.0
HOLDER_PREFIX = "starfire-"
CLIENT_ERRORS = range(400, 500)
TRY_AGAIN_STATUS = 429
ANSWERED_AS_IS = frozenset(CLIENT_ERRORS)
HOLDER_RANDOM_BYTES = 16
SSE_DATA_PREFIX = "data:"
TEXT_EVENTS = frozenset({"delta", "usage"})
STEP_EVENTS = frozenset({"tool_start", "tool_result"})

Tell = Callable[[str, str, str], Awaitable[bool]]


def new_holder() -> str:
    return f"{HOLDER_PREFIX}{secrets.token_hex(HOLDER_RANDOM_BYTES)}"


def event_of(chunk) -> dict:
    text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else str(chunk)
    line = text.strip()
    if not line.startswith(SSE_DATA_PREFIX):
        return {}
    try:
        event = json.loads(line[len(SSE_DATA_PREFIX):].strip())
    except json.JSONDecodeError:
        return {}
    return event if isinstance(event, dict) else {}


def state_after(event: dict) -> str | None:
    if event.keys() & TEXT_EVENTS:
        return REPLYING
    if event.keys() & STEP_EVENTS:
        return READING
    return None


async def tell_arty(holder: str, state: str, model: str) -> bool:
    body = {"holder": holder, "state": state, **({} if state == ENDED else {"model": model})}
    answer = await arty_devices.ask_brain("POST", SESSION_PATH, json_body=body, timeout=RENEW_TIMEOUT_SECONDS,
                                          passed_on=ANSWERED_AS_IS)
    return answer.get("leased") is True


def is_a_refusal(error: HTTPException) -> bool:
    return error.status_code in CLIENT_ERRORS and error.status_code != TRY_AGAIN_STATUS


class Renewals:
    def __init__(self, holder: str, model: str, tell: Tell | None = None, clock: Callable[[], float] = time.monotonic):
        self.holder = holder
        self.model = model
        self.tell = tell or tell_arty
        self.clock = clock
        self.leased = True
        self.sent_state: str | None = None
        self.sent_at: float | None = None
        self.failures = 0
        self.retry_at: float | None = None

    def is_fresh(self, state: str) -> bool:
        return state == self.sent_state and self.sent_at is not None and self.clock() - self.sent_at < RENEW_EVERY_SECONDS

    def is_waiting_to_retry(self) -> bool:
        return self.retry_at is not None and self.clock() < self.retry_at

    def is_quiet(self) -> bool:
        return self.sent_at is None or self.clock() - self.sent_at >= RENEW_EVERY_SECONDS

    async def note(self, state: str) -> None:
        if not self.leased or self.is_fresh(state) or self.is_waiting_to_retry():
            return
        self.sent_state, self.sent_at = state, self.clock()
        try:
            leased = await self.tell(self.holder, state, self.model)
        except HTTPException as error:
            if is_a_refusal(error):
                self.refused(error)
                return
            self.failed(str(error.detail))
            return
        except Exception as error:
            self.failed(repr(error))
            return
        self.failures, self.retry_at = 0, None
        self.leased = leased

    def refused(self, error: HTTPException) -> None:
        self.leased = False
        logger.warning("Arty refused the PC model session for %s (%s %s); not renewing it for this reply",
                       self.model, error.status_code, error.detail)

    def failed(self, why: str) -> None:
        self.failures += 1
        wait = min(FIRST_RETRY_SECONDS * 2 ** (self.failures - 1), LONGEST_RETRY_SECONDS)
        self.retry_at = self.clock() + wait
        self.sent_state = None
        logger.warning("Arty didn't take the PC model session for %s (%s); trying again in %.0f s",
                       self.model, why, wait)

    async def renew_if_quiet(self) -> None:
        if self.is_quiet():
            await self.note(READING)

    async def finish(self, state: str) -> None:
        if self.leased and (self.sent_state is not None or self.failures):
            self.retry_at = None
            await self.note(state)


async def keep_renewing(renewals: Renewals, every: float) -> None:
    while renewals.leased:
        await asyncio.sleep(every)
        await renewals.renew_if_quiet()


async def holding_the_pc_session(chunks: AsyncIterator[bytes], holder: str, model: str,
                                 renewals: Renewals | None = None,
                                 tick_seconds: float = RENEW_EVERY_SECONDS) -> AsyncIterator[bytes]:
    renewals = renewals or Renewals(holder, model)
    if arty_devices.missing_setup():
        renewals.leased = False
    finished = ENDED
    ticker = None
    try:
        await renewals.note(READING)
        ticker = asyncio.create_task(keep_renewing(renewals, tick_seconds))
        async for chunk in chunks:
            event = event_of(chunk)
            if event.get("error"):
                finished = ENDED
            elif event.get("done"):
                finished = BETWEEN_REPLIES
            if state := state_after(event):
                await renewals.note(state)
            yield chunk
    finally:
        try:
            if ticker is not None:
                ticker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ticker
            await renewals.finish(finished)
        finally:
            await chunks.aclose()
