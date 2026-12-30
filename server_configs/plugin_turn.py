from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace

import content_screen
import private_text
from agent_loop import FAILED_AFTER_TOOLS_NOTE
from chat_stream import CUT_OFF_NOTE, THINKING_ONLY_NOTE
from plugin_file import (ONLY_LOWERED, AddFooter, AddPrefix, AddToSystemPrompt, Block, HideInReply, PluginError,
                         PluginFile, ReplaceInSystemPrompt, SetModel, SetSetting)
from plugin_patterns import PatternProblem, PatternRunner, WorkedTime
from plugin_store import PluginProblems, PluginStore
from remote_rules import sse_events, sse_line, sse_payload

logger = logging.getLogger(__name__)

PLUGINS_EVENT = "plugins"
LINE_BREAK = "\n"
PARAGRAPH_BREAK = "\n\n"
PATTERN_SECONDS_PER_REPLY = 5.0
NOTES_OF_STARFIRE = frozenset({CUT_OFF_NOTE, THINKING_ONLY_NOTE, FAILED_AFTER_TOOLS_NOTE})
UNCHECKED_MESSAGE = ("Not sent. A plugin that blocks messages could not check this one, so no model was asked. Send it "
                     "again, or ask an admin to repair or switch off the plugin under Settings, Plugins.")
UNCHECKED_LINE = "(This line is left out, because a plugin that hides text could not check it.)"
UNEXPECTED = "it stopped with an unexpected error ({kind})"


class PluginProblem(Exception):
    pass


@dataclass(frozen=True)
class TurnRequest:
    system: str | None
    messages: list[dict]
    options: dict | None = None
    model: object = None


@dataclass(frozen=True)
class Refusal:
    plugin: str
    reason: str
    plugin_id: str = ""


@dataclass(frozen=True)
class ActivePlugin:
    id: str
    file: PluginFile

    @property
    def hides(self) -> bool:
        return any(isinstance(step, HideInReply) for step in self.file.reply)


ChooseModel = Callable[[str], Awaitable[object]]


def with_a_prefix(messages: list[dict], prefix: str) -> list[dict]:
    newest = newest_user_message(messages)
    if newest is None:
        return messages
    changed = {**messages[newest], "content": f"{prefix}{LINE_BREAK}{messages[newest].get('content') or ''}"}
    return [*messages[:newest], changed, *messages[newest + 1:]]


def newest_user_message(messages: list[dict]) -> int | None:
    return next((index for index in range(len(messages) - 1, -1, -1) if messages[index].get("role") == "user"), None)


def with_a_setting(options: dict | None, name: str, value: int | float) -> dict:
    chosen = (options or {}).get(name)
    if name in ONLY_LOWERED and chosen is not None and chosen <= value:
        return options
    return {**(options or {}), name: value}


def changed_the_reply(saved: dict) -> bool:
    return bool(saved.get(PLUGINS_EVENT, {}).get("reply"))


class PluginRun:

    def __init__(self, data_dir: str, account_id: str | None, clock: Callable[[], float] | None = None):
        self._problems = PluginProblems(data_dir)
        self._account_id = account_id
        self._worked = WorkedTime()
        self._clock = clock or self._worked
        self._unusable_rule: Refusal | None = None
        self.plugins = self._active(data_dir, account_id)
        self._pattern_seconds: dict[str, float] = {}
        self._changed_request: list[str] = []
        self._changed_reply: list[str] = []
        self._blocked_by = ""
        self._failed: list[ActivePlugin] = []
        self._footers: list[str] = []
        self._told: dict | None = None

    def _active(self, data_dir: str, account_id: str | None) -> list[ActivePlugin]:
        active = []
        try:
            for held in PluginStore(data_dir).list():
                if not held.is_on_for(account_id):
                    continue
                try:
                    active.append(ActivePlugin(held.id, held.file()))
                except PluginError as error:
                    self._keep_problem(held.id, str(error))
                    self._unusable_rule = Refusal(held.name, UNCHECKED_MESSAGE, held.id)
        except OSError as error:
            logger.error("no chat is answered until the list of plugins can be read: %s", error)
            self._unusable_rule = Refusal("", UNCHECKED_MESSAGE)
        return active

    def _keep_problem(self, plugin_id: str, text: str) -> None:
        logger.warning("plugin %s did not run: %s", plugin_id, text)
        try:
            self._problems.add(plugin_id, text)
        except OSError as error:
            logger.warning("the problem of plugin %s could not be kept: %s", plugin_id, error)

    def _fail(self, plugin: ActivePlugin, error: Exception) -> None:
        if plugin in self._failed:
            return
        expected = isinstance(error, (PluginProblem, PatternProblem))
        self._failed.append(plugin)
        self._keep_problem(plugin.id, str(error) if expected else UNEXPECTED.format(kind=type(error).__name__))

    @property
    def changed_request(self) -> bool:
        return bool(self._changed_request)

    @property
    def are_on(self) -> bool:
        return bool(self.plugins)

    @property
    def may_change_the_answer(self) -> bool:
        return self.changed_request or any(plugin.file.reply for plugin in self.plugins)

    def summary(self) -> dict:
        found = {"blocked": self._blocked_by, "request": self._changed_request, "reply": self._changed_reply,
                 "failed": [plugin.file.name for plugin in self._failed], "footer": PARAGRAPH_BREAK.join(self._footers)}
        return {name: list(value) if isinstance(value, list) else value for name, value in found.items() if value}

    def news(self) -> list[bytes]:
        summary = self.summary()
        if summary == (self._told or {}):
            return []
        self._told = summary
        return [sse_line({PLUGINS_EVENT: summary})]

    def _pattern_runner(self) -> PatternRunner:
        return PatternRunner(worked=self._worked, account_id=self._account_id)

    async def _pattern_result(self, plugin: ActivePlugin, ask: Callable[..., Awaitable], *question):
        self._require_time_left(plugin)
        started = self._clock()
        try:
            result = await ask(*question)
        finally:
            self._pattern_seconds[plugin.id] = self._pattern_seconds.get(plugin.id, 0.0) + self._clock() - started
        self._require_time_left(plugin)
        return result

    def _require_time_left(self, plugin: ActivePlugin) -> None:
        if self._pattern_seconds.get(plugin.id, 0.0) > PATTERN_SECONDS_PER_REPLY:
            raise PluginProblem(f"its patterns took longer than {PATTERN_SECONDS_PER_REPLY:g} s for one reply")

    async def refusal_of(self, message: str) -> Refusal | None:
        return (await self.refusals_of([message]))[0]

    def may_block_a_message(self) -> bool:
        return self._unusable_rule is not None or any(isinstance(step, Block) for plugin in self.plugins for step in plugin.file.request)

    async def refusals_of(self, texts: list[str]) -> list[Refusal | None]:
        if self._unusable_rule:
            return [self._unusable_rule] * len(texts)
        async with self._pattern_runner() as patterns:
            if len(texts) > 1 and await self._all_pass(texts, patterns):
                return [None] * len(texts)
            newest_first = [await self._refusal_in(text, patterns) for text in reversed(texts)]
        return newest_first[::-1]

    async def _all_pass(self, texts: list[str], patterns: PatternRunner) -> bool:
        together = LINE_BREAK.join(texts)
        try:
            return not any([await self._block_that_matches(plugin, together, patterns) for plugin in self.plugins])
        except Exception as error:
            logger.info("the messages of a chat are checked one by one, because together they could not be: %s", error)
            return False

    async def _refusal_in(self, text: str, patterns: PatternRunner) -> Refusal | None:
        for plugin in self.plugins:
            try:
                block = await self._block_that_matches(plugin, text, patterns)
            except Exception as error:
                self._fail(plugin, error)
                return Refusal(plugin.file.name, UNCHECKED_MESSAGE, plugin.id)
            if block:
                return Refusal(plugin.file.name, f"Not sent. The plugin {plugin.file.name} stopped it: {block.reason}",
                               plugin.id)
        return None

    async def _block_that_matches(self, plugin: ActivePlugin, message: str, patterns: PatternRunner) -> Block | None:
        lines = list(filter(None, message.split(LINE_BREAK)))
        for block in (step for step in plugin.file.request if isinstance(step, Block)):
            if lines and await self._is_in_a_line(plugin, block.pattern, lines, patterns):
                return block
        return None

    async def _is_in_a_line(self, plugin: ActivePlugin, pattern: str, lines: list[str], patterns: PatternRunner) -> bool:
        try:
            return await self._pattern_result(plugin, patterns.is_in_a_line, pattern, lines)
        except PatternProblem:
            if len(lines) == 1:
                raise
        for line in lines:
            if await self._pattern_result(plugin, patterns.is_in, pattern, line):
                return True
        return False

    async def change_request(self, request: TurnRequest, choose_model: ChooseModel) -> TurnRequest:
        for plugin in self.plugins:
            try:
                changed = await self._requested_by(plugin, request, choose_model)
            except Exception as error:
                self._fail(plugin, error)
                continue
            if changed != request:
                self._changed_request.append(plugin.file.name)
            request = changed
        return request

    async def _requested_by(self, plugin: ActivePlugin, request: TurnRequest, choose_model: ChooseModel) -> TurnRequest:
        for step in plugin.file.request:
            if isinstance(step, AddToSystemPrompt):
                request = replace(request, system=PARAGRAPH_BREAK.join(filter(None, (request.system, step.text))))
            elif isinstance(step, ReplaceInSystemPrompt):
                request = replace(request, system=(request.system or "").replace(step.find, step.text) or None)
            elif isinstance(step, SetModel):
                request = replace(request, model=await choose_model(step.model))
            elif isinstance(step, SetSetting):
                request = replace(request, options=with_a_setting(request.options, step.setting, step.value))
            elif isinstance(step, AddPrefix):
                request = replace(request, messages=with_a_prefix(request.messages, step.text))
        return request

    def note_refusal(self, refusal: Refusal) -> None:
        self._blocked_by = refusal.plugin

    async def refused_reply(self, refusal: Refusal) -> AsyncIterator[bytes]:
        self.note_refusal(refusal)
        for event in (*self.news(), sse_line({"delta": refusal.reason}), sse_line({"done": True})):
            yield event

    def _note_changed_reply(self, plugin: ActivePlugin) -> None:
        if plugin.file.name not in self._changed_reply:
            self._changed_reply.append(plugin.file.name)

    async def changed_line(self, line: str, patterns: PatternRunner) -> str:
        for plugin in self.plugins:
            if not line or (plugin in self._failed and not plugin.hides):
                continue
            changed = line
            try:
                for step in plugin.file.reply:
                    if not isinstance(step, AddFooter) and changed:
                        changed = await self._pattern_result(plugin, patterns.replaced, step.pattern, step.text, changed)
            except Exception as error:
                self._fail(plugin, error)
                if plugin.hides:
                    self._note_changed_reply(plugin)
                    return UNCHECKED_LINE
                continue
            if changed != line:
                self._note_changed_reply(plugin)
            line = changed
        return line

    async def changed_text(self, text: str) -> str:
        async with self._pattern_runner() as patterns:
            return LINE_BREAK.join([await self.changed_line(line, patterns) for line in text.split(LINE_BREAK)])

    def footer(self) -> str:
        for plugin in self.plugins:
            texts = [step.text for step in plugin.file.reply if isinstance(step, AddFooter)]
            if texts and plugin not in self._failed:
                self._footers.extend(texts)
                self._note_changed_reply(plugin)
        return "".join(PARAGRAPH_BREAK + text for text in self._footers)

    async def changing_the_reply(self, generator, ending: Callable[[], str]) -> AsyncIterator[bytes]:
        patterns = self._pattern_runner()
        reply = _ReplyText(self, patterns, ending)
        try:
            for event in self.news():
                yield event
            async for chunk in generator:
                for event in sse_events(chunk):
                    for told in await reply.told_instead_of(event):
                        yield told
            for told in await reply.rest():
                yield told
        finally:
            await patterns.close()
            await generator.aclose()


class _ReplyText:

    def __init__(self, run: PluginRun, patterns: PatternRunner, ending: Callable[[], str]):
        self._run = run
        self._patterns = patterns
        self._ending = ending
        self._has_patterns = any(not isinstance(step, AddFooter) for plugin in run.plugins for step in plugin.file.reply)
        self._unfinished_line: list[str] = []
        self._line_was_ended_early = False
        self._wrote_an_answer = False
        self._is_closed = False

    async def told_instead_of(self, event: bytes) -> list[bytes]:
        payload = sse_payload(event) or {}
        delta = payload.get("delta")
        if delta == content_screen.REFUSAL_DELTA:
            self._unfinished_line, self._is_closed = [], True
            return [event]
        if delta in NOTES_OF_STARFIRE or payload.get("done"):
            return [*await self.rest(), *self._closing(), event]
        if isinstance(delta, str):
            return self._told(await self._added(delta))
        if "tool_start" in payload or "error" in payload:
            self._line_was_ended_early = any(self._unfinished_line)
            return [*await self.rest(), event]
        return [event]

    async def _added(self, delta: str) -> str:
        if not self._has_patterns:
            return delta
        start = LINE_BREAK if self._line_was_ended_early else ""
        self._line_was_ended_early = False
        self._unfinished_line.append(delta)
        if LINE_BREAK not in delta:
            return start
        *lines, unfinished = "".join(self._unfinished_line).split(LINE_BREAK)
        self._unfinished_line = [unfinished]
        return start + "".join([await self._changed(line) + LINE_BREAK for line in lines])

    async def rest(self) -> list[bytes]:
        line, self._unfinished_line = "".join(self._unfinished_line), []
        return self._told(await self._changed(line))

    async def _changed(self, line: str) -> str:
        if line and line in (private_text.DECLINE, *self._ending().split(LINE_BREAK)):
            self._is_closed = True
            return line
        return await self._run.changed_line(line, self._patterns)

    def _told(self, text: str) -> list[bytes]:
        self._wrote_an_answer = self._wrote_an_answer or bool(text.strip())
        return [*self._run.news(), *([sse_line({"delta": text})] if text else [])]

    def _closing(self) -> list[bytes]:
        if self._is_closed or not self._wrote_an_answer:
            return []
        self._is_closed = True
        return self._told(self._run.footer())
