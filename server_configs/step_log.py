from __future__ import annotations

import json
import re
import time
from pathlib import PurePosixPath

import builtin_tools
import content_screen
import remote_rules
import reply_steps
from chat_stream import ARTY_STEPS_KIND as ARTY_EVENT
from step_notes import APPROVED_EVENT, NOTE_EVENT, READING_A_PAGE, SEARCHING_THE_WEB
from reply_steps import DONE, FAILED, MAX_STEPS, OPEN_STATES, REFUSED, RUNNING, STOPPED, WAITING, PrivateText

ROUND_EVENT = "step_round"
TOOL_EVENT = "step_tool"
INNER_EVENTS = (ARTY_EVENT, ROUND_EVENT, TOOL_EVENT, NOTE_EVENT, APPROVED_EVENT)
MAX_FOLLOWED_STEPS = 500
MAX_PATH_CHARS = 4096
MILLISECONDS = 1000
WEB_SOURCE_KINDS = ("web", "snippet")
ERROR_START = "error"
EXIT_CODE = re.compile(r"\(exit code (-?\d+)\)")
NOTHING_FOUND = ("no results found", "no matching passages found")
REFUSED_WORDS = ("was not run", "were not run", "the user rejected", "did not approve", "only an admin account can use",
                 "is not enabled for this chat", "the user said no in Arty Desktop")
WAITS_FOR_YOU = ("shell_pending", "question", "screen_request", "browser_request", "control_request")
WAITING_OVER = "question_closed"
THINKING_FIRST, THINKING_AFTER_TOOLS = "Thinking about your message", "Thinking about what came back"
WRITING = "Writing the reply"

QUERY = "query"
TOOL_WORDS = {
    "search_web": (*SEARCHING_THE_WEB, QUERY),
    "deep_research": ("search", "Researching on the web", "Researched on the web", QUERY),
    "find_image": ("search", "Looking for a picture", "Looked for a picture", QUERY),
    "search_documents": ("file", "Searching your documents", "Searched your documents", QUERY),
    "generate_image": ("other", "Making a picture", "Made a picture", ""),
    "generate_audio": ("other", "Making a sound file", "Made a sound file", ""),
    "generate_video": ("other", "Making a video", "Made a video", ""),
    "generate_document": ("file", "Making a document", "Made a document", ""),
    "edit_file": ("file", "Changing a file", "Changed a file", ""),
    "run_shell": ("computer", "Running a command", "Ran a command", ""),
    "github_cli": ("code", "Using GitHub", "Used GitHub", ""),
    "look_at_screen": ("computer", "Looking at your screen", "Looked at your screen", ""),
    "control_my_pc": ("computer", "Using your computer", "Used your computer", ""),
    "ask_user": ("other", "Asking you a question", "Asked you a question", ""),
}
READING_AND_CHANGING = {
    "manage_memory": (("memory", "Looking in your memory", "Looked in your memory", ""),
                      ("memory", "Changing your memory", "Changed your memory", "")),
    "manage_notes": (("file", "Looking at your notes", "Looked at your notes", ""),
                     ("file", "Changing your notes", "Changed your notes", "")),
    "manage_tasks": (("job", "Looking at your automations", "Looked at your automations", ""),
                     ("job", "Changing your automations", "Changed your automations", "")),
    "manage_email": (("mail", "Checking your mail", "Checked your mail", ""),
                     ("mail", "Changing your mail", "Changed your mail", "")),
}
SENDING_MAIL = ("mail", "Sending an email", "Sent an email", "")
SENDING_ACTIONS = ("send", "reply")
CONNECTED_TOOL = ("other", "Using a connected tool", "Used a connected tool", "")
UNKNOWN_TOOL = ("other", "Using a tool", "Used a tool", "")
OPENING_A_PAGE = ("computer", "Opening a page in your browser", "Opened a page in your browser")
FETCH_TOOL = "__fetch"
EDIT_TOOL, DOCUMENT_TOOL = "edit_file", "generate_document"
STAGED_EDIT = "Prepared a file change for you to approve"


def _words_of(name: str, arguments: dict) -> tuple[str, str, str, str]:
    if name in READING_AND_CHANGING:
        if name == "manage_email" and arguments.get("action") in SENDING_ACTIONS:
            return SENDING_MAIL
        return READING_AND_CHANGING[name][1 if builtin_tools.changes_state(name, arguments) else 0]
    return TOOL_WORDS.get(name, CONNECTED_TOOL if builtin_tools.is_mcp_tool(name) else UNKNOWN_TOOL)


def _file_name(path) -> str:
    if not isinstance(path, str) or len(path) > MAX_PATH_CHARS:
        return ""
    return PurePosixPath(reply_steps.shown_text(path, MAX_PATH_CHARS).replace("\\", "/")).name


def _detail_of(name: str, arguments: dict, detail_field: str, was_offered: bool) -> str:
    if name == EDIT_TOOL:
        return _file_name(arguments.get("path"))
    if builtin_tools.is_mcp_tool(name):
        return name.split("__", 2)[-1] if was_offered else ""
    return arguments.get(detail_field) if detail_field else ""


def tool_event(name: str, arguments, was_offered: bool = True) -> dict:
    arguments = arguments if isinstance(arguments, dict) else {}
    reads_a_page = was_offered and builtin_tools.is_mcp_tool(name) and name.endswith(FETCH_TOOL)
    if name == builtin_tools.BROWSER_TOOL or reads_a_page:
        kind, label, done_label = OPENING_A_PAGE if name == builtin_tools.BROWSER_TOOL else READING_A_PAGE
        detail = reply_steps.site_of(arguments.get("url"))
    else:
        kind, label, done_label, detail_field = _words_of(name, arguments)
        detail = _detail_of(name, arguments, detail_field, was_offered)
    return {TOOL_EVENT: {"kind": kind, "label": label, "done_label": done_label,
                         "detail": detail if isinstance(detail, str) else ""}}


def _state_of(name: str, result: str) -> str:
    exit_code = EXIT_CODE.match(result) if name == "run_shell" else None
    if exit_code:
        return DONE if int(exit_code.group(1)) == 0 else FAILED
    if not result.startswith(ERROR_START):
        return DONE
    return REFUSED if any(words in result for words in REFUSED_WORDS) else FAILED


def _fields_of(result: str) -> dict:
    try:
        fields = json.loads(result)
    except ValueError:
        return {}
    return fields if isinstance(fields, dict) else {}


def _edit_outcome(result: str) -> tuple[str, str]:
    outcome = _fields_of(result)
    if outcome.get("staged"):
        return DONE, STAGED_EDIT
    return ("", "") if outcome.get("applied") is not False else (FAILED, "")


class StepLog:

    def __init__(self, private: PrivateText = reply_steps.NOTHING_PRIVATE, clock=time.monotonic):
        self._private = private
        self._clock = clock
        self._started = clock()
        self._steps: list[dict] = []
        self._shown: list[dict] = []
        self._next_id = 1
        self._own: dict | None = None
        self._own_this_round: list[dict] = []
        self._tool: dict | None = None
        self._done_label = ""
        self._notes: dict[str, dict] = {}
        self._arty: dict[int, dict] = {}
        self._told_by_arty = False
        self._round_started = 0
        self._tools_ran = False

    def elapsed(self) -> int:
        return max(0, round((self._clock() - self._started) * MILLISECONDS))

    def _add(self, raw: dict) -> dict:
        step = {"id": self._next_id, "start_ms": self.elapsed(), "ms": None, **raw}
        self._next_id += 1
        self._steps.append(step)
        return step

    def _close(self, step: dict | None, state: str = DONE) -> None:
        if step and step["state"] in OPEN_STATES:
            step.update(state=state, ms=max(0, self.elapsed() - step["start_ms"]))

    def _start_own(self, kind: str, label: str) -> None:
        self._close(self._own)
        self._own = self._add({"kind": kind, "label": label, "state": RUNNING})
        self._own_this_round.append(self._own)

    def start_round(self) -> None:
        if self._own and self._own["kind"] == "thinking" and self._own["state"] == RUNNING:
            return
        self._arty, self._own_this_round, self._round_started = {}, [], self.elapsed()
        self._start_own("thinking", THINKING_AFTER_TOOLS if self._tools_ran else THINKING_FIRST)

    def write(self) -> bool:
        is_writing = self._own and self._own["kind"] == "writing" and self._own["state"] == RUNNING
        if self._arty or is_writing:
            return False
        self._start_own("writing", WRITING)
        return True

    def start_tool(self, raw: dict) -> None:
        self._close(self._own)
        self._tools_ran, self._notes = True, {}
        self._done_label = raw["done_label"]
        self._tool = self._add({"kind": raw["kind"], "label": raw["label"], "detail": raw["detail"], "state": RUNNING})

    def _end_notes(self, has_failed: bool) -> None:
        for note in self._notes.values():
            self._close(note, FAILED if has_failed else DONE)
            if has_failed:
                note[reply_steps.UNWORKED_FIELD] = 0

    def finish_tool(self, name: str, result: str) -> None:
        if not self._tool:
            return
        state, label = _edit_outcome(result) if name == EDIT_TOOL else ("", "")
        state = state or _state_of(name, result)
        self._end_notes(has_failed=state != DONE)
        if state == DONE:
            self._tool["label"] = label or self._done_label
            if result in NOTHING_FOUND:
                self._tool["results"] = 0
            if name == DOCUMENT_TOOL:
                self._tool["detail"] = _file_name(_fields_of(result).get("filename"))
        self._close(self._tool, state)

    def wait_for_the_person(self, waiting: bool) -> None:
        if self._tool and self._tool["state"] in OPEN_STATES:
            self._tool["state"] = WAITING if waiting else RUNNING

    def note(self, raw: dict) -> None:
        held = self._notes.get(raw["key"])
        shown = {name: value for name, value in raw.items() if name not in ("key", "state")}
        if held is None:
            held = self._notes[raw["key"]] = self._add({**shown, "state": RUNNING})
        held.update(shown)
        if raw["state"] not in OPEN_STATES:
            self._close(held, raw["state"])

    def add_pages(self, sources: list) -> None:
        if not self._tool or self._tool["kind"] != "search" or self._notes:
            return
        found = {source["url"]: {"title": source.get("title"), "url": source["url"]} for source in sources
                 if isinstance(source, dict) and source.get("kind") in WEB_SOURCE_KINDS and isinstance(source.get("url"), str)}
        if found:
            self._tool.update(pages=list(found.values()), results=len(found))

    def _drop(self, gone: list[dict]) -> None:
        self._steps = [step for step in self._steps if not any(step is each for each in gone)]

    def _take_arty_step(self, raw) -> dict | None:
        step = reply_steps.clean_step(raw, self._private)
        number = raw.get("id") if step else None
        if step is None or isinstance(number, bool) or not isinstance(number, int):
            return None
        held = self._arty.get(number)
        if held is None:
            if len(self._steps) >= MAX_FOLLOWED_STEPS:
                return None
            held = self._arty[number] = self._add({})
        kept = {"id": held["id"]}
        step.pop(reply_steps.UNWORKED_FIELD, None)
        held.clear()
        held.update(kept, **{**step, "start_ms": step["start_ms"] + self._round_started})
        return held

    def take_arty(self, payload: dict) -> None:
        timeline = payload.get("timeline")
        whole = isinstance(timeline, dict) and isinstance(timeline.get("steps"), list)
        listed = timeline["steps"][:MAX_FOLLOWED_STEPS] if whole else [payload.get("step")]
        taken = [step for step in map(self._take_arty_step, listed) if step]
        if not taken:
            return
        self._told_by_arty = True
        self._drop(self._own_this_round)
        self._own, self._own_this_round = None, []
        if whole:
            self._drop([step for step in self._arty.values() if not any(step is kept for kept in taken)])

    def forget_words(self) -> None:
        self._close(self._own)
        self._steps = [reply_steps.without_words(step) for step in self._steps]
        self._own = self._tool = None
        self._arty, self._notes, self._own_this_round = {}, {}, []

    def finish(self, failed: bool) -> None:
        self._close(self._own, FAILED if failed else DONE)
        if failed and self._tool and self._tool["state"] in OPEN_STATES:
            self._end_notes(has_failed=True)
        for step in self._steps:
            self._close(step, FAILED if failed else STOPPED)

    def _cleaned(self, step: dict) -> dict:
        return {"id": step["id"], **reply_steps.clean_step(step, self._private)}

    def _limited(self) -> list[dict]:
        shown, rest = self._steps[:MAX_STEPS], self._steps[MAX_STEPS:]
        named_step = reply_steps.newest_going_on if self._told_by_arty else reply_steps.newest_open
        running = named_step(rest)
        return reply_steps.limited([*map(self._cleaned, shown),
                                    *(self._cleaned(step) if step is running else reply_steps.without_words(step) for step in rest)],
                                   named_step, sum(map(reply_steps.is_emptied, self._steps[MAX_STEPS - 1:])) if self._told_by_arty else 0)

    def whole(self) -> dict:
        self._shown = self._limited()
        return {"steps": {"steps": self._shown, "ms": self.elapsed()}}

    def changes(self) -> list[dict]:
        before, now = self._shown, self._limited()
        self._shown = now
        if [step["id"] for step in now[:len(before)]] != [step["id"] for step in before]:
            return [{"steps": {"steps": now, "ms": self.elapsed()}}]
        return [{"step": step, "ms": self.elapsed()} for step in now if step not in before]


def _follow(log: StepLog, payload: dict) -> bool:
    delta = payload.get("delta")
    if delta == content_screen.REFUSAL_DELTA:
        log.forget_words()
    elif isinstance(delta, str):
        return bool(delta.strip()) and log.write()
    elif ROUND_EVENT in payload:
        log.start_round()
    elif TOOL_EVENT in payload:
        log.start_tool(payload[TOOL_EVENT])
    elif NOTE_EVENT in payload:
        log.note(payload[NOTE_EVENT])
    elif ARTY_EVENT in payload:
        log.take_arty(payload[ARTY_EVENT])
    elif "tool_result" in payload:
        log.finish_tool(payload["tool_result"]["name"], payload["tool_result"]["result"])
    elif "sources" in payload:
        log.add_pages(payload["sources"])
    elif WAITING_OVER in payload or APPROVED_EVENT in payload:
        log.wait_for_the_person(False)
    elif any(name in payload for name in WAITS_FOR_YOU):
        log.wait_for_the_person(True)
    else:
        return False
    return True


async def showing_steps(generator, private: PrivateText = reply_steps.NOTHING_PRIVATE, clock=time.monotonic):
    log = StepLog(private, clock)
    log.start_round()
    failed = False
    try:
        for change in log.changes():
            yield remote_rules.sse_line(change)
        async for chunk in generator:
            for event in remote_rules.sse_events(chunk):
                payload = remote_rules.sse_payload(event) or {}
                failed = failed or "error" in payload or "failed_after_tools" in payload
                if payload.get("done") or "error" in payload:
                    log.finish(failed)
                    yield remote_rules.sse_line(log.whole())
                elif _follow(log, payload):
                    for change in log.changes():
                        yield remote_rules.sse_line(change)
                if not any(name in payload for name in INNER_EVENTS):
                    yield event
    finally:
        await generator.aclose()
