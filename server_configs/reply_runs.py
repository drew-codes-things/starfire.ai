from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncIterator, Callable

import work_scope
from chat_stream import _sse_line
from citations import cited_sources

logger = logging.getLogger(__name__)

MAX_RUNNING_PER_ACCOUNT = 3
KEEP_FINISHED_SECONDS = 600
MAX_REPLY_BYTES = 8 * 1024 * 1024
MAX_KEPT_FINISHED_BYTES = 64 * 1024 * 1024
SSE_DATA_PREFIX = "data:"
TOO_LONG = "this reply grew too long to keep, so it was stopped"
BROKE_OFF = "the reply broke off on the server"
KEEP_STOPPED_TURNS_SECONDS = 600
MAX_STOPPED_TURNS_PER_ACCOUNT = 50


class TooManyReplies(RuntimeError):
    pass


class TurnStopped(RuntimeError):
    pass


class ChatIsBusy(RuntimeError):
    pass


@dataclass(eq=False)
class ChatHold:
    user_id: str
    session_id: str
    turn_id: str = ""
    outlives_the_request: bool = False


@dataclass
class ReplyRun:
    id: str
    user_id: str
    session_id: str
    reply_index: int
    turn_id: str = ""
    chunks: list[bytes] = field(default_factory=list)
    size: int = 0
    finished_at: float | None = None
    task: asyncio.Task | None = None
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    scope: work_scope.WorkScope | None = None

    @property
    def finished(self) -> bool:
        return self.finished_at is not None

    def summary(self) -> dict:
        return {"id": self.id, "reply_index": self.reply_index}


def _events(chunks: list[bytes]):
    for chunk in chunks:
        line = chunk.decode("utf-8", errors="replace").strip()
        if not line.startswith(SSE_DATA_PREFIX):
            continue
        try:
            event = json.loads(line[len(SSE_DATA_PREFIX):].strip())
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def finished_reply(chunks: list[bytes], model: str, endpoint_id: str = "") -> dict | None:
    parts: list[str] = []
    sources: list = []
    reply = {"role": "assistant", "model": model, **({"endpointId": endpoint_id} if endpoint_id else {})}
    for event in _events(chunks):
        if event.get("error"):
            return None
        if isinstance(event.get("delta"), str):
            parts.append(event["delta"])
        choice = event.get("model_choice")
        if isinstance(choice, dict) and isinstance(choice.get("model"), str):
            reply["model"] = choice["model"]
            if isinstance(choice.get("endpoint_id"), str) and choice["endpoint_id"]:
                reply["endpointId"] = choice["endpoint_id"]
            reply["auto"] = choice.get("role")
        if isinstance(event.get("sources"), list):
            sources.extend(event["sources"])
        if event.get("untrusted_read"):
            reply["untrustedRead"] = True
    if not "".join(parts):
        return None
    if cited := cited_sources("".join(parts), sources):
        reply["sources"] = cited
    return {**reply, "content": "".join(parts), "created": datetime.now(timezone.utc).isoformat()}


@dataclass
class PageTurn:
    scope: work_scope.WorkScope
    ended_at: float | None = None


class ReplyRuns:

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_running: int = MAX_RUNNING_PER_ACCOUNT,
                 keep_finished_seconds: float = KEEP_FINISHED_SECONDS, max_reply_bytes: int = MAX_REPLY_BYTES,
                 max_kept_bytes: int = MAX_KEPT_FINISHED_BYTES):
        self.clock = clock
        self.max_running = max_running
        self.keep_finished_seconds = keep_finished_seconds
        self.max_reply_bytes = max_reply_bytes
        self.max_kept_bytes = max_kept_bytes
        self._runs: dict[str, ReplyRun] = {}
        self._stopped_turns: dict[tuple[str, str], float] = {}
        self._page_turns: dict[tuple[str, str], PageTurn] = {}
        self._settling: set[asyncio.Task] = set()
        self._holds: dict[tuple[str, str], ChatHold] = {}

    def chat_is_busy(self, user_id: str, session_id: str) -> bool:
        return (user_id, session_id) in self._holds or self.running_for_session(user_id, session_id) is not None

    def hold_chat(self, user_id: str, session_id: str, turn_id: str = "") -> ChatHold:
        if self.chat_is_busy(user_id, session_id):
            raise ChatIsBusy(session_id)
        hold = ChatHold(user_id, session_id, turn_id)
        self._holds[(user_id, session_id)] = hold
        return hold

    def _is_held_by(self, hold: ChatHold) -> bool:
        return self._holds.get((hold.user_id, hold.session_id)) is hold

    def release_chat(self, hold: ChatHold) -> None:
        if self._is_held_by(hold):
            del self._holds[(hold.user_id, hold.session_id)]

    def release_chat_after(self, hold: ChatHold, answering: asyncio.Future) -> None:
        hold.outlives_the_request = True
        answering.add_done_callback(lambda _: self.release_chat(hold))

    def _release_chat_of_turn(self, user_id: str, turn_id: str) -> None:
        for hold in list(self._holds.values()):
            if (hold.user_id, hold.turn_id) == (user_id, turn_id):
                self.release_chat(hold)

    @contextmanager
    def ending_with_its_page(self, user_id: str, turn_id: str):
        self._forget_ended_page_turns(user_id)
        turn = PageTurn(work_scope.WorkScope(uuid.uuid4().hex, ends_with_its_reader=True))
        if self.turn_was_stopped(user_id, turn_id):
            turn.scope.stop()
        elif turn_id:
            self._page_turns[(user_id, turn_id)] = turn
        try:
            yield turn.scope
        finally:
            turn.ended_at = self.clock()

    def _forget_ended_page_turns(self, user_id: str) -> None:
        now = self.clock()
        ended = {key: turn for key, turn in self._page_turns.items() if turn.ended_at is not None}
        too_old = [key for key, turn in ended.items() if now - turn.ended_at > KEEP_STOPPED_TURNS_SECONDS]
        own = [key for key in ended if key[0] == user_id]
        for key in {*too_old, *own[:max(0, len(own) - MAX_STOPPED_TURNS_PER_ACCOUNT)]}:
            del self._page_turns[key]

    def _stop_page_turn(self, user_id: str, turn_id: str) -> bool:
        turn = self._page_turns.pop((user_id, turn_id), None)
        if not turn:
            return False
        turn.scope.stop()
        return turn.ended_at is None

    def _forget_old_stopped_turns(self) -> None:
        now = self.clock()
        for key, stopped_at in list(self._stopped_turns.items()):
            if now - stopped_at > KEEP_STOPPED_TURNS_SECONDS:
                del self._stopped_turns[key]

    def _forget_beyond_the_stopped_turn_cap(self, user_id: str) -> None:
        own = [key for key in self._stopped_turns if key[0] == user_id]
        for key in own[:max(0, len(own) - MAX_STOPPED_TURNS_PER_ACCOUNT)]:
            del self._stopped_turns[key]

    def turn_was_stopped(self, user_id: str, turn_id: str) -> bool:
        self._forget_old_stopped_turns()
        return bool(turn_id) and (user_id, turn_id) in self._stopped_turns

    def stop_turn(self, user_id: str, turn_id: str) -> bool:
        self._forget_old_stopped_turns()
        self._stopped_turns[(user_id, turn_id)] = self.clock()
        self._forget_beyond_the_stopped_turn_cap(user_id)
        self._release_chat_of_turn(user_id, turn_id)
        run = next((r for r in self._running(user_id) if r.turn_id == turn_id), None)
        if not run or not run.task:
            return self._stop_page_turn(user_id, turn_id)
        _cancel(run)
        return True

    def _forget_old(self) -> None:
        now = self.clock()
        for run_id, run in list(self._runs.items()):
            if run.finished and now - run.finished_at > self.keep_finished_seconds:
                del self._runs[run_id]
        self._forget_beyond_the_kept_byte_cap()

    def _forget_beyond_the_kept_byte_cap(self) -> None:
        finished = sorted((run for run in self._runs.values() if run.finished), key=lambda run: run.finished_at)
        kept_bytes = sum(run.size for run in finished)
        for run in finished:
            if kept_bytes <= self.max_kept_bytes:
                return
            kept_bytes -= run.size
            del self._runs[run.id]

    def _running(self, user_id: str) -> list[ReplyRun]:
        return [run for run in self._runs.values() if run.user_id == user_id and not run.finished]

    def start(self, user_id: str, session_id: str, reply_index: int, chunks: AsyncIterator[bytes],
              on_finished: Callable[[ReplyRun, bool], None], turn_id: str = "",
              hold: ChatHold | None = None) -> ReplyRun:
        self._forget_old()
        if self.turn_was_stopped(user_id, turn_id) or (hold and not self._is_held_by(hold)):
            raise TurnStopped(turn_id)
        if len(self._running(user_id)) >= self.max_running:
            raise TooManyReplies(f"at most {self.max_running} replies can be written at once; "
                                 "wait for one to finish or stop it")
        run = ReplyRun(id=uuid.uuid4().hex, user_id=user_id, session_id=session_id, reply_index=reply_index,
                       turn_id=turn_id)
        self._runs[run.id] = run
        if hold:
            self.release_chat(hold)
        run.scope = work_scope.WorkScope(run.id)
        with work_scope.entered(run.scope):
            run.task = asyncio.create_task(self._drive(run, chunks, on_finished))
        run.task.add_done_callback(lambda _: self._settle_if_never_started(run, chunks, on_finished))
        return run

    def _settle_if_never_started(self, run: ReplyRun, chunks: AsyncIterator[bytes],
                                 on_finished: Callable[[ReplyRun, bool], None]) -> None:
        if run.finished:
            return
        task = asyncio.get_running_loop().create_task(self._settle(run, chunks, on_finished))
        self._settling.add(task)
        task.add_done_callback(self._settling.discard)

    async def _settle(self, run: ReplyRun, chunks: AsyncIterator[bytes],
                      on_finished: Callable[[ReplyRun, bool], None]) -> None:
        await _close(chunks)
        _report_finish(on_finished, run, False)
        await self._finish(run)

    async def _add(self, run: ReplyRun, chunk: bytes) -> None:
        async with run.changed:
            run.chunks.append(chunk)
            run.size += len(chunk)
            run.changed.notify_all()

    async def _finish(self, run: ReplyRun) -> None:
        async with run.changed:
            run.finished_at = self.clock()
            run.changed.notify_all()

    async def _drive(self, run: ReplyRun, chunks: AsyncIterator[bytes],
                     on_finished: Callable[[ReplyRun, bool], None]) -> None:
        completed = False
        try:
            async for chunk in chunks:
                if run.size + len(chunk) > self.max_reply_bytes:
                    await self._add(run, _sse_line({"error": TOO_LONG}))
                    break
                await self._add(run, chunk)
            else:
                completed = True
        except asyncio.CancelledError:
            logger.info("reply %s was stopped", run.id)
            if run.scope.stop_requested:
                await self._add(run, _sse_line({"stopped": True}))
        except Exception:
            logger.exception("reply %s failed while it was being written", run.id)
            await self._add(run, _sse_line({"error": BROKE_OFF}))
        finally:
            await _close(chunks)
            _report_finish(on_finished, run, completed)
            await self._finish(run)

    def get(self, user_id: str, run_id: str) -> ReplyRun | None:
        self._forget_old()
        run = self._runs.get(run_id)
        return run if run and run.user_id == user_id else None

    def running_for_session(self, user_id: str, session_id: str) -> ReplyRun | None:
        self._forget_old()
        return next((run for run in self._running(user_id) if run.session_id == session_id), None)

    def stop(self, user_id: str, run_id: str) -> bool:
        run = self.get(user_id, run_id)
        if not run or run.finished or not run.task:
            return False
        _cancel(run)
        return True

    async def follow(self, run: ReplyRun) -> AsyncIterator[bytes]:
        sent = 0
        while True:
            async with run.changed:
                await run.changed.wait_for(lambda: len(run.chunks) > sent or run.finished)
                fresh, done = run.chunks[sent:], run.finished
            sent += len(fresh)
            for chunk in fresh:
                yield chunk
            if done:
                return


def _cancel(run: ReplyRun) -> None:
    run.scope.stop()
    run.task.cancel()


async def _close(chunks: AsyncIterator[bytes]) -> None:
    close = getattr(chunks, "aclose", None)
    if close is None:
        return
    try:
        await close()
    except Exception:
        logger.exception("closing a finished reply stream failed")


def _report_finish(on_finished: Callable[[ReplyRun, bool], None], run: ReplyRun, completed: bool) -> None:
    try:
        on_finished(run, completed)
    except Exception:
        logger.exception("saving reply %s to its chat failed", run.id)
