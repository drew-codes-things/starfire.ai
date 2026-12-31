from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

import chat_stream
from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from capped_replies import asked_with_a_cap
from check_questions import AREAS, CALLS, FIRST_QUESTIONS, MORE_QUESTIONS, READING, Answer, Question
from model_activity import ModelActivity
from model_capabilities import CAREFUL, FULL, NONE
from pinned_addresses import client_for
from providers import _ollama_api_root, build_headers

logger = logging.getLogger(__name__)

RESULTS_FILE = "model_checks.json"
MOST_MISSES = 2
CLEARLY_FAILED_MISSES = 3
QUESTION_SECONDS = 90.0
RUN_SECONDS = 900.0
LOOK_AGAIN_SECONDS = 5.0
LOADED_LIST_SECONDS = 5.0
SLOW_LOOK_SECONDS = 1.0
TRY_AGAIN_SECONDS = 6 * 3600.0
MOST_TRIES = 3
RESULT_WITHOUT_A_BUILD_SECONDS = 30 * 24 * 3600.0
MAX_WAITING = 200
MAX_WAITING_PER_CONNECTION = 50
MAX_ANSWER_TOKENS = 2048
MAX_ANSWER_BYTES = 256 * 1024
MAX_PROBLEM_CHARS = 200
TIERS_A_CHECK_GIVES = (NONE, CAREFUL, FULL)
AREAS_TOOLS_NEED = (CALLS, READING)
HAS_NO_TOOL_SUPPORT = re.compile(r"does not support tools", re.IGNORECASE)
WAITING, RUNNING, NEEDS_THE_BUTTON = "waiting", "running", "needs_the_button"
TOO_SLOW = "the model took too long to answer"
BROKE_OFF = "the check could not read what the model server sent"
KEEPS_CHANGING = "the model changed while it was checked"
UNREADABLE_CALL = {"name": "", "arguments": None}

Key = tuple[str, str]


class QuestionFailed(Exception):
    pass


class HasNoToolSupport(Exception):
    pass


@dataclass(frozen=True)
class Target:
    base_url: str
    api_key: str | None
    provider: str
    model: str
    build: str = ""
    uses_memory_here: bool = True
    runs_elsewhere_by_its_name: bool = False
    addresses: tuple[str, ...] = ()
    runs_by_itself: bool = False


@dataclass(frozen=True)
class CheckResult:
    build: str
    tier: str
    finished: float
    areas: dict[str, list[int]] = field(default_factory=dict)
    was_given_up: bool = False


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_result(raw) -> CheckResult | None:
    if not isinstance(raw, dict) or raw.get("tier") not in TIERS_A_CHECK_GIVES or not isinstance(raw.get("build"), str):
        return None
    if not isinstance(raw.get("finished"), (int, float)) or isinstance(raw["finished"], bool):
        return None
    told = raw.get("areas") if isinstance(raw.get("areas"), dict) else {}
    areas = {area: counts for area, counts in told.items()
             if area in AREAS and isinstance(counts, list) and len(counts) == 2 and all(map(_is_count, counts))}
    return CheckResult(raw["build"], raw["tier"], float(raw["finished"]), areas, raw.get("was_given_up") is True)


class ModelCheckStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, RESULTS_FILE)

    def _load(self) -> dict:
        return read_json_store(self.path, dict) or {}

    def get(self, endpoint_id: str, model: str) -> CheckResult | None:
        of_the_connection = self._load().get(endpoint_id)
        return _read_result(of_the_connection.get(model)) if isinstance(of_the_connection, dict) else None

    @holds_file_lock()
    def save(self, endpoint_id: str, model: str, result: CheckResult, known_endpoints: set[str]) -> None:
        kept = {known: results for known, results in self._load().items()
                if known in known_endpoints and isinstance(results, dict)}
        kept.setdefault(endpoint_id, {})[model] = {"build": result.build, "tier": result.tier,
                                                   "finished": result.finished, "areas": result.areas,
                                                   "was_given_up": result.was_given_up}
        atomic_write_json(self.path, kept)


def _belongs_to(result: CheckResult, listed: dict | None, now: float) -> bool:
    if listed is None or result.build != listed.get("build", ""):
        return False
    return bool(result.build) or 0 <= now - result.finished < RESULT_WITHOUT_A_BUILD_SECONDS


def measured_tier(result: CheckResult | None, listed: dict | None, now: float) -> str | None:
    if result is None:
        return None
    if result.tier == FULL:
        return FULL if _belongs_to(result, listed, now) else None
    told_build = (listed or {}).get("build", "")
    return CAREFUL if told_build and told_build != result.build else result.tier


def is_settled(result: CheckResult | None, listed: dict | None, now: float) -> bool:
    return result is not None and (result.was_given_up or _belongs_to(result, listed, now))


@dataclass
class Progress:
    build: str
    right: dict[str, list[bool]] = field(default_factory=lambda: {area: [] for area in AREAS})
    seconds: float = 0.0

    def _misses(self, area: str) -> int:
        return self.right[area].count(False)

    def _is_narrow(self, area: str) -> bool:
        return 0 < self._misses(area) < CLEARLY_FAILED_MISSES

    def next_question(self) -> Question | None:
        for area in AREAS:
            asked = len(self.right[area])
            if asked < len(FIRST_QUESTIONS[area]):
                return FIRST_QUESTIONS[area][asked]
        for area in AREAS:
            asked_again = len(self.right[area]) - len(FIRST_QUESTIONS[area])
            if asked_again < len(MORE_QUESTIONS[area]) and (asked_again > 0 or self._is_narrow(area)):
                return MORE_QUESTIONS[area][asked_again]
        return None

    def note(self, question: Question, is_right: bool) -> None:
        self.right[question.area].append(is_right)

    def tier(self) -> str:
        failed = {area for area in AREAS if self._misses(area) > MOST_MISSES}
        if failed.intersection(AREAS_TOOLS_NEED):
            return NONE
        return CAREFUL if failed else FULL

    def counts(self) -> dict[str, list[int]]:
        return {area: [answers.count(True), len(answers)] for area, answers in self.right.items()}


async def ask(target: Target, question: Question) -> Answer:
    options = {"num_predict": MAX_ANSWER_TOKENS} if target.provider == "ollama" else None
    pinned = {"addresses": target.addresses} if target.addresses else {}
    text, calls = [], []
    async for kind, payload in chat_stream._stream_from(target.base_url, target.api_key, target.model, question.messages,
                                                        question.system, options, question.tools,
                                                        max_bytes=MAX_ANSWER_BYTES, **pinned):
        if kind == "delta":
            text.append(payload)
        elif kind == "tool_calls":
            calls.extend(payload)
        elif kind == "error" and HAS_NO_TOOL_SUPPORT.search(str(payload)):
            raise HasNoToolSupport(str(payload))
        elif kind == "error" and payload == chat_stream.CUT_CALL:
            calls.append(UNREADABLE_CALL)
        elif kind == "error":
            raise QuestionFailed(chat_stream.plain_reason(payload)[:MAX_PROBLEM_CHARS])
    return Answer("".join(text), tuple(calls))


def _loaded_names(told) -> set[str] | None:
    loaded = told.get("models") if isinstance(told, dict) else None
    if not isinstance(loaded, list):
        return None
    return {name for entry in loaded if isinstance(entry, dict) for name in (entry.get("name"), entry.get("model"))
            if isinstance(name, str)}


async def _models_in_memory(target: Target) -> set[str] | None:
    try:
        async with client_for(target.addresses, timeout=LOADED_LIST_SECONDS) as client:
            answer = await asyncio.wait_for(
                asked_with_a_cap(client, "GET", f"{_ollama_api_root(target.base_url)}/ps",
                                 headers=build_headers(target.api_key, target.base_url)), LOADED_LIST_SECONDS)
        answer.raise_for_status()
        return _loaded_names(answer.json())
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError, RecursionError) as error:
        logger.debug("could not read which models are loaded: %s", type(error).__name__)
        return None


async def is_loaded(target: Target, activity: ModelActivity) -> bool:
    if not target.uses_memory_here:
        return True
    answered_last = activity.answered_last_with(target.base_url, target.model)
    if target.provider != "ollama":
        return answered_last
    in_memory = await _models_in_memory(target)
    if in_memory is None:
        return False
    needs_no_memory = target.runs_elsewhere_by_its_name and answered_last and not in_memory
    return target.model in in_memory or needs_no_memory


class ModelChecks:

    def __init__(self, store_fn: Callable[[], ModelCheckStore], target_fn: Callable[[str, str, bool], Awaitable[Target | None]],
                 known_endpoints_fn: Callable[[], set[str]], activity: ModelActivity,
                 clock: Callable[[], float] = time.time):
        self.store_fn = store_fn
        self.target_fn = target_fn
        self.known_endpoints_fn = known_endpoints_fn
        self.activity = activity
        self.clock = clock
        self._new: dict[Key, None] = {}
        self._waiting: dict[Key, bool] = {}
        self._for_the_button: dict[Key, None] = {}
        self._tries: dict[Key, int] = {}
        self._progress: dict[Key, Progress] = {}
        self._problems: dict[Key, tuple[str, float]] = {}
        self._running: Key | None = None
        self._question: asyncio.Task | None = None
        self._stop = asyncio.Event()
        activity.when_somebody_writes(self._stop_the_question)

    def _stop_the_question(self) -> None:
        question = self._question
        if question is not None and not question.done():
            question.get_loop().call_soon_threadsafe(question.cancel)

    def _has_room_for(self, endpoint_id: str) -> bool:
        in_line = [*self._new, *self._waiting]
        of_the_connection = [key for key in (*in_line, *self._for_the_button) if key[0] == endpoint_id]
        return len(in_line) < MAX_WAITING and len(of_the_connection) < MAX_WAITING_PER_CONNECTION

    def want(self, endpoint_id: str, model: str) -> None:
        key = (endpoint_id, model)
        _, failed_at = self._problems.get(key, ("", None))
        waits_to_retry = failed_at is not None and self.clock() - failed_at < TRY_AGAIN_SECONDS
        is_known = key in self._new or key in self._waiting or key in self._for_the_button
        if not is_known and not waits_to_retry and self._has_room_for(endpoint_id):
            self._new[key] = None

    def start_over(self, endpoint_id: str, model: str) -> None:
        key = (endpoint_id, model)
        self._forget(key)
        self._problems.pop(key, None)
        self._tries.pop(key, None)
        self._waiting = {key: True, **self._waiting}
        if self._running == key:
            self._stop_the_question()

    def start_those_that_need_the_button(self, endpoint_id: str) -> int:
        started = [key for key in self._for_the_button if key[0] == endpoint_id]
        for key in reversed(started):
            self.start_over(*key)
        return len(started)

    def state_of(self, endpoint_id: str, model: str) -> str:
        key = (endpoint_id, model)
        if self._running == key:
            return RUNNING
        if key in self._for_the_button:
            return NEEDS_THE_BUTTON
        return WAITING if key in self._new or key in self._waiting else ""

    def problem_of(self, endpoint_id: str, model: str) -> str:
        return self._problems.get((endpoint_id, model), ("", 0.0))[0]

    def _forget(self, key: Key) -> None:
        for line in (self._new, self._waiting, self._for_the_button, self._progress):
            line.pop(key, None)

    def _give_up_after_the_last_try(self, key: Key, build: str) -> bool:
        self._tries[key] = self._tries.get(key, 0) + 1
        if self._tries[key] < MOST_TRIES:
            return False
        self._forget(key)
        self._tries.pop(key)
        before = self.store_fn().get(*key)
        tier = NONE if before is not None and before.tier == NONE else CAREFUL
        self.store_fn().save(*key, CheckResult(build, tier, self.clock(), was_given_up=True), self.known_endpoints_fn())
        return True

    def _note_a_failed_try(self, key: Key, problem: str) -> None:
        progress = self._progress.get(key)
        self._forget(key)
        self._problems[key] = (problem, self.clock())
        self._give_up_after_the_last_try(key, progress.build if progress else "")

    def _note_a_change(self, key: Key, build: str) -> bool:
        self._progress.pop(key, None)
        has_ended = self._give_up_after_the_last_try(key, build)
        if has_ended:
            self._problems[key] = (KEEPS_CHANGING, self.clock())
        return has_ended

    async def check_one(self) -> None:
        await self._take_each(list(self._new), self._put_in_its_line)
        await self._take_each(list(self._waiting), self._check_if_ready)

    async def _take_each(self, keys: list[Key], step: Callable[[Key], Awaitable[bool]]) -> None:
        slow_connections = set()
        for key in keys:
            if key[0] in slow_connections:
                continue
            started = time.monotonic()
            try:
                is_enough = await step(key)
            except Exception as error:
                logger.exception("the check of %s broke off", key[1])
                self._note_a_failed_try(key, f"{BROKE_OFF} ({type(error).__name__})")
                is_enough = False
            if is_enough:
                return
            if time.monotonic() - started > SLOW_LOOK_SECONDS:
                slow_connections.add(key[0])

    async def _put_in_its_line(self, key: Key) -> bool:
        target = await self.target_fn(*key, False)
        was_still_new = key in self._new
        self._new.pop(key, None)
        if target is not None and was_still_new:
            self._wait_in_line(key, target)
        return False

    def _wait_in_line(self, key: Key, target: Target) -> None:
        if target.runs_by_itself:
            self._waiting[key] = False
        else:
            self._waiting.pop(key, None)
            self._for_the_button[key] = None

    async def _check_if_ready(self, key: Key) -> bool:
        if not self.activity.is_quiet():
            return True
        target = await self.target_fn(*key, False)
        if target is not None and not await is_loaded(target, self.activity):
            return False
        target = target and await self.target_fn(*key, True)
        if target is None:
            self._forget(key)
            return False
        if not self._waiting.get(key, False) and not target.runs_by_itself:
            self._wait_in_line(key, target)
            return False
        self._running = key
        try:
            await self._go_on(key, target)
        finally:
            self._running = None
            self._let_the_others_go_first(key)
        return True

    def _let_the_others_go_first(self, key: Key) -> None:
        if key in self._waiting:
            self._waiting[key] = self._waiting.pop(key)

    async def _go_on(self, key: Key, target: Target) -> None:
        begun = self._progress.get(key)
        if begun is not None and begun.build != target.build and self._note_a_change(key, target.build):
            return
        progress = self._progress.setdefault(key, Progress(target.build))
        try:
            while question := progress.next_question():
                if not await is_loaded(target, self.activity) or not self.activity.is_quiet():
                    return
                answer = await self._answer_or_none(target, question, progress)
                if answer is None or self._progress.get(key) is not progress:
                    return
                progress.note(question, question.is_right(answer))
        except HasNoToolSupport:
            await self._finish(key, progress, NONE)
        except QuestionFailed as problem:
            logger.info("the check of %s was given up: %s", target.model, problem)
            self._note_a_failed_try(key, str(problem))
        else:
            await self._finish(key, progress, progress.tier())

    async def _answer_or_none(self, target: Target, question: Question, progress: Progress) -> Answer | None:
        time_left = min(QUESTION_SECONDS, RUN_SECONDS - progress.seconds)
        if time_left <= 0:
            raise QuestionFailed(TOO_SLOW)
        started = time.monotonic()
        self._question = asyncio.ensure_future(ask(target, question))
        try:
            done, _ = await asyncio.wait({self._question}, timeout=time_left)
            if not done:
                raise QuestionFailed(TOO_SLOW)
            return None if self._question.cancelled() else self._question.result()
        finally:
            progress.seconds += time.monotonic() - started
            self._question.cancel()

    async def _finish(self, key: Key, progress: Progress, tier: str) -> None:
        target = await self.target_fn(*key, True)
        if target is not None and target.build != progress.build:
            self._note_a_change(key, target.build)
            return
        self._forget(key)
        self._problems.pop(key, None)
        self._tries.pop(key, None)
        if target is None:
            return
        self.store_fn().save(*key, CheckResult(progress.build, tier, self.clock(), progress.counts()),
                             self.known_endpoints_fn())
        logger.info("the check of %s ended: tool level %s", target.model, tier)

    async def run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.check_one()
            except Exception:
                logger.exception("checking a model failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=LOOK_AGAIN_SECONDS)
            except asyncio.TimeoutError:
                logger.debug("the model check woke after %ss", LOOK_AGAIN_SECONDS)

    def stop(self) -> None:
        self._stop.set()
        self._stop_the_question()
