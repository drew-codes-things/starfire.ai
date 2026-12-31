import asyncio
import atexit
import json
import logging
import os
import pickle
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from capped_replies import TooMuchInside
from host_sandbox import scrubbed_env
from work_scope import current_user_id

logger = logging.getLogger(__name__)

WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "long_check_worker.py")
NEEDED_TO_START = ("SYSTEMROOT", "LD_LIBRARY_PATH")
SECONDS_TO_START = 60.0
MOST_CHARS_AT_ONCE = 2_000
MOST_CHARS_IN_A_THREAD = 32_000
MOST_CHARS_CHECKED = 16 * 1024 * 1024
MOST_PROCESSOR_SECONDS = 600.0
MOST_SECONDS_FOR_A_CHECK = 1200.0
LONG_CHARS = 240_000
MOST_AT_ONCE_OVER = {0: 4, 64_000: 3, LONG_CHARS: 2}
CHARS_WORTH_A_SECOND_OF_WAITING = 1_000
IDLE_SECONDS = 60.0
TIMES_LONGER_FOR_THE_LAST = 10
SECONDS_BEFORE_A_TURN = 0.05
BYTES_OF_A_LENGTH = 8


class TooLongToCheck(TooMuchInside):
    pass


def framed(message) -> bytes:
    packed = pickle.dumps(message, pickle.HIGHEST_PROTOCOL)
    return len(packed).to_bytes(BYTES_OF_A_LENGTH, "big") + packed


def next_message(stream):
    length = int.from_bytes(stream.read(BYTES_OF_A_LENGTH), "big")
    packed = stream.read(length)
    if not length or len(packed) < length:
        raise EOFError("the other side stopped")
    return pickle.loads(packed)


def package_folders() -> list[str]:
    current = os.path.realpath(os.getcwd())
    return [folder for folder in sys.path if os.path.isabs(folder) and os.path.realpath(folder) != current]


def how_to_start_a_worker() -> dict:
    return {"args": [sys.executable, "-I", WORKER_SCRIPT, json.dumps(package_folders())],
            "env": scrubbed_env(NEEDED_TO_START), "cwd": os.path.dirname(WORKER_SCRIPT)}


def why_no_worker_starts() -> str:
    try:
        tried = subprocess.run(**how_to_start_a_worker(), stdin=subprocess.DEVNULL, capture_output=True, timeout=SECONDS_TO_START)
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)
    if tried.returncode == 0:
        return ""
    said = tried.stderr.decode(errors="replace").strip().splitlines()
    return said[-1] if said else f"it ended with {tried.returncode}"


_is_told = threading.Event()


def told_if_no_worker_starts() -> str:
    if _is_told.is_set():
        return ""
    reason = why_no_worker_starts()
    if not reason:
        return ""
    _is_told.set()
    told = (f"the program that checks long texts does not start, so every text over {MOST_CHARS_IN_A_THREAD} characters "
            f"is refused: {reason}")
    logger.error("%s", told)
    return told


class _Worker:

    def __init__(self):
        self.process = subprocess.Popen(**how_to_start_a_worker(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)

    def answer(self, job: bytes):
        self.process.stdin.write(job)
        self.process.stdin.flush()
        return next_message(self.process.stdout)

    def end(self) -> None:
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


class _Workers:

    def __init__(self):
        self.lock = threading.Lock()
        self.idle: list[tuple[_Worker, threading.Timer]] = []

    def taken(self) -> _Worker:
        while True:
            with self.lock:
                if not self.idle:
                    return _Worker()
                worker, ending = self.idle.pop()
            ending.cancel()
            if worker.process.poll() is None:
                return worker
            worker.end()

    def give_back(self, worker: _Worker) -> None:
        with self.lock:
            seconds = IDLE_SECONDS if self.idle else IDLE_SECONDS * TIMES_LONGER_FOR_THE_LAST
            ending = threading.Timer(seconds, self.end_if_idle, [worker])
            ending.daemon = True
            self.idle.append((worker, ending))
            ending.start()

    def end_if_idle(self, worker: _Worker) -> None:
        with self.lock:
            is_idle = any(each is worker for each, _ in self.idle)
            self.idle = [(each, ending) for each, ending in self.idle if each is not worker]
        if is_idle:
            worker.end()

    def end_the_idle(self) -> None:
        for worker, _ in list(self.idle):
            self.end_if_idle(worker)


_workers = _Workers()
atexit.register(_workers.end_the_idle)


class _Check:

    def __init__(self, check, given: tuple, size: int):
        self.job = (check, given, MOST_PROCESSOR_SECONDS)
        self.size = size
        self.is_long = size > LONG_CHARS
        self.member = current_user_id.get()
        self.due = time.monotonic() + size / CHARS_WORTH_A_SECOND_OF_WAITING
        self.answered = Future()
        self.lock = threading.Lock()
        self.worker: _Worker | None = None
        self.is_stopped = False

    def stop(self) -> None:
        with self.lock:
            self.is_stopped = True
            if self.worker:
                self.worker.process.kill()

    def answer(self):
        job = framed(self.job)
        worker = _workers.taken()
        with self.lock:
            self.worker = worker
            if self.is_stopped:
                worker.process.kill()
        too_slow = threading.Timer(MOST_SECONDS_FOR_A_CHECK, self.stop)
        too_slow.daemon = True
        too_slow.start()
        try:
            answered = worker.answer(job)
        except BaseException:
            worker.end()
            raise
        finally:
            too_slow.cancel()
            with self.lock:
                self.worker = None
        if self.is_stopped:
            worker.end()
        else:
            _workers.give_back(worker)
        return answered


class _Queue:

    def __init__(self):
        self.threads = ThreadPoolExecutor(max(MOST_AT_ONCE_OVER.values()), thread_name_prefix="long-check")
        self.lock = threading.Lock()
        self.waiting: list[_Check] = []
        self.running: list[_Check] = []

    def add(self, check: _Check) -> None:
        with self.lock:
            self.waiting.append(check)
            self.start_what_fits()

    def drop(self, check: _Check) -> None:
        with self.lock:
            if check in self.waiting:
                self.waiting.remove(check)
        check.stop()

    def fits(self, check: _Check) -> bool:
        if check.is_long and any(each.is_long and each.member == check.member for each in self.running):
            return False
        return all(check.size <= chars or sum(each.size > chars for each in self.running) < most
                   for chars, most in MOST_AT_ONCE_OVER.items())

    def turn_of(self, check: _Check) -> tuple[int, float]:
        return sum(each.member == check.member for each in self.running), check.due

    def start_what_fits(self) -> None:
        while fitting := [check for check in self.waiting if self.fits(check)]:
            first = min(fitting, key=self.turn_of)
            self.waiting.remove(first)
            self.running.append(first)
            self.threads.submit(self.run, first)

    def run(self, check: _Check) -> None:
        try:
            if check.answered.set_running_or_notify_cancel():
                check.answered.set_result(check.answer())
        except BaseException as error:
            check.answered.set_exception(error)
        finally:
            with self.lock:
                self.running.remove(check)
                self.start_what_fits()


_queue = _Queue()


async def _checked_in_a_process(check, given: tuple, size: int):
    waiting = _Check(check, given, size)
    _queue.add(waiting)
    try:
        value, error = await asyncio.wrap_future(waiting.answered)
    except asyncio.CancelledError:
        _queue.drop(waiting)
        raise
    except (OSError, EOFError) as error:
        await asyncio.to_thread(told_if_no_worker_starts)
        raise TooLongToCheck("the text could not be checked in time") from error
    if error:
        raise error
    return value


def chars_in(given) -> int:
    return sum(len(each) for each in given if isinstance(each, (str, bytes)))


async def checked_apart(check, *given, chars: int | None = None):
    size = chars_in(given) if chars is None else chars
    if size > MOST_CHARS_CHECKED:
        raise TooLongToCheck(f"a text of {size} characters is too long to be checked")
    if size > MOST_CHARS_IN_A_THREAD:
        return await _checked_in_a_process(check, given, size)
    return await asyncio.to_thread(check, *given)


class Turns:

    def __init__(self):
        self.since = time.monotonic()

    async def give(self) -> None:
        if time.monotonic() - self.since >= SECONDS_BEFORE_A_TURN:
            await asyncio.sleep(0)
            self.since = time.monotonic()
