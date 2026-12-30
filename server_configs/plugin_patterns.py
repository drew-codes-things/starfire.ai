from __future__ import annotations

import asyncio
import json
import os
import sys
from collections import defaultdict
from collections.abc import Iterator
from weakref import WeakKeyDictionary

from host_sandbox import scrubbed_env

WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin_pattern_worker.py")
SECONDS_PER_LINE = 1.0
START_SECONDS = 15.0
TURNS_FOR_AN_ANSWER = 10
MAX_WORKERS_OF_AN_ACCOUNT = 4
MAX_IDLE_WORKERS = 4
WINDOWS_NEEDS = ("SYSTEMROOT",)
MAX_LINE_CHARS = 100_000
MAX_ANSWER_BYTES = 4 * 1024 * 1024


class PatternProblem(Exception):
    pass


def _require_a_short_line(line: str) -> None:
    if len(line) > MAX_LINE_CHARS:
        raise PatternProblem(f"a line is longer than {MAX_LINE_CHARS} characters")


def _within_the_limit(lines: list[str]) -> Iterator[list[str]]:
    some, size = [], 0
    for line in lines:
        _require_a_short_line(line)
        if some and size + len(line) > MAX_LINE_CHARS:
            yield some
            some, size = [], 0
        some.append(line)
        size += len(line) + 1
    if some:
        yield some


async def _let_an_answer_in(exchange: asyncio.Future) -> None:
    for _ in range(TURNS_FOR_AN_ANSWER):
        if exchange.done():
            return
        await asyncio.sleep(0)


class WorkedTime:

    def __init__(self):
        self.seconds = 0.0

    def __call__(self) -> float:
        return self.seconds


class _SharedWorkers:

    def __init__(self):
        self.runners = 0
        self.idle: list[asyncio.subprocess.Process] = []
        self.slots: defaultdict[str | None, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(MAX_WORKERS_OF_AN_ACCOUNT))


_workers_of_loops: WeakKeyDictionary[asyncio.AbstractEventLoop, _SharedWorkers] = WeakKeyDictionary()


class PatternRunner:

    def __init__(self, seconds_per_line: float = SECONDS_PER_LINE, worked: WorkedTime | None = None,
                 account_id: str | None = None):
        self._account_id = account_id
        self.seconds_per_line = seconds_per_line
        self._worked = worked or WorkedTime()
        self._workers: _SharedWorkers | None = None

    async def __aenter__(self) -> PatternRunner:
        return self

    async def __aexit__(self, *_exception) -> None:
        await self.close()

    async def is_in(self, pattern: str, text: str) -> bool:
        return await self.is_in_a_line(pattern, [text])

    async def is_in_a_line(self, pattern: str, lines: list[str]) -> bool:
        for some in _within_the_limit(lines):
            if (await self._ask({"pattern": pattern, "text": "", "lines": some, "replacement": None}))["found"]:
                return True
        return False

    async def replaced(self, pattern: str, replacement: str, text: str) -> str:
        _require_a_short_line(text)
        answer = await self._ask({"pattern": pattern, "text": text, "replacement": replacement})
        if "too_long" in answer:
            raise PatternProblem(f"the changed line is longer than {MAX_LINE_CHARS} characters")
        return answer["text"]

    async def _ask(self, job: dict) -> dict:
        workers = self._joined_workers()
        async with workers.slots[self._account_id]:
            worker = _idle_worker(workers) or await _started_worker()
            has_answered = False
            try:
                answer = await self._answer_of(worker, {**job, "max_chars": MAX_LINE_CHARS})
                has_answered = True
            finally:
                if has_answered and len(workers.idle) < MAX_IDLE_WORKERS:
                    workers.idle.append(worker)
                else:
                    await _ended(worker)
        self._worked.seconds += answer["seconds"]
        if "broken" in answer:
            raise PatternProblem(f"“{job['pattern']}” is not a pattern that can be used: {answer['broken']}")
        return answer

    async def _answer_of(self, worker: asyncio.subprocess.Process, job: dict) -> dict:
        exchange = asyncio.ensure_future(self._exchange(worker, job))
        try:
            await asyncio.wait({exchange}, timeout=self.seconds_per_line)
            await _let_an_answer_in(exchange)
            if not exchange.done():
                self._worked.seconds += self.seconds_per_line
                raise PatternProblem(f"a pattern took longer than {self.seconds_per_line:g} s on one line")
            return exchange.result()
        except (OSError, ValueError) as error:
            raise PatternProblem("the process that runs patterns stopped") from error
        finally:
            exchange.cancel()

    async def _exchange(self, worker: asyncio.subprocess.Process, job: dict) -> dict:
        worker.stdin.write(json.dumps(job).encode() + b"\n")
        await worker.stdin.drain()
        return json.loads(await worker.stdout.readline())

    def _joined_workers(self) -> _SharedWorkers:
        if self._workers is None:
            self._workers = _workers_of_loops.setdefault(asyncio.get_running_loop(), _SharedWorkers())
            self._workers.runners += 1
        return self._workers

    async def close(self) -> None:
        workers, self._workers = self._workers, None
        if workers is None:
            return
        workers.runners -= 1
        if workers.runners == 0:
            del _workers_of_loops[asyncio.get_running_loop()]
            for worker in workers.idle:
                await _ended(worker)


def _idle_worker(workers: _SharedWorkers) -> asyncio.subprocess.Process | None:
    while workers.idle:
        worker = workers.idle.pop()
        if worker.returncode is None:
            return worker
    return None


async def _started_worker() -> asyncio.subprocess.Process:
    worker = None
    try:
        worker = await asyncio.create_subprocess_exec(
            sys.executable, "-I", WORKER_SCRIPT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=scrubbed_env(WINDOWS_NEEDS), limit=MAX_ANSWER_BYTES)
        await asyncio.wait_for(worker.stdout.readline(), START_SECONDS)
    except (OSError, NotImplementedError, asyncio.TimeoutError) as error:
        await _ended(worker)
        raise PatternProblem("the process that runs patterns could not start") from error
    except asyncio.CancelledError:
        await _ended(worker)
        raise
    return worker


async def _ended(worker: asyncio.subprocess.Process | None) -> None:
    if worker is None:
        return
    if worker.returncode is None:
        try:
            worker.kill()
        except ProcessLookupError:
            pass
    await worker.wait()


async def _require_usable(patterns: list[str]) -> None:
    async with PatternRunner() as runner:
        for pattern in patterns:
            if await runner.is_in(pattern, ""):
                raise PatternProblem(f"“{pattern}” matches an empty text, so it would match everywhere")


def require_usable(patterns: list[str]) -> None:
    asyncio.run(_require_usable(patterns))
