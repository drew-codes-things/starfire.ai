from __future__ import annotations

import contextvars
from collections.abc import Callable
from contextlib import contextmanager

MAY_OUTLIVE_A_STOP = frozenset({"manage_email", "github_cli", "generate_image", "generate_video", "generate_audio",
                                "control_my_pc", "open_in_browser"})
MCP_TOOL_PREFIX = "mcp__"
MAX_KEPT_STEPS = 100
RUNNING = "running"
LEFT_OUT_OF_THE_LOG = "(words of a temporary chat, left out)"
NO_LONGER_ALLOWED = "this account's role no longer allows this run, so it was stopped"

current_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("starfire_user_id", default=None)
current: contextvars.ContextVar["WorkScope | None"] = contextvars.ContextVar("starfire_work", default=None)
in_temporary_chat: contextvars.ContextVar[bool] = contextvars.ContextVar("starfire_temporary_chat", default=False)


def words_for_the_log(text: str) -> str:
    return LEFT_OUT_OF_THE_LOG if in_temporary_chat.get() else text


def may_outlive_a_stop(tool: str) -> bool:
    return tool in MAY_OUTLIVE_A_STOP or tool.startswith(MCP_TOOL_PREFIX)


class WorkScope:

    def __init__(self, work_id: str, on_change: Callable[[], None] | None = None, ends_with_its_reader: bool = False,
                 may_go_on: Callable[[], bool] | None = None):
        self.id = work_id
        self.on_change = on_change
        self.ends_with_its_reader = ends_with_its_reader
        self.may_go_on = may_go_on
        self.stop_requested = False
        self.waiting_for_approval = False
        self.steps: list[dict] = []
        self.could_not_stop: list[str] = []
        self._stoppers: list[Callable[[], None]] = []

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    def start_step(self, tool: str) -> None:
        self.steps = [*self.steps, {"tool": tool, "state": RUNNING}][-MAX_KEPT_STEPS:]
        self._changed()

    def finish_step(self, failed: bool) -> None:
        if self.steps:
            self.steps[-1] = {**self.steps[-1], "state": "failed" if failed else "done"}
            self._changed()

    def running_tool(self) -> str:
        return self.steps[-1]["tool"] if self.steps and self.steps[-1]["state"] == RUNNING else ""

    def when_stopped(self, stopper: Callable[[], None]) -> None:
        if self.stop_requested:
            stopper()
        else:
            self._stoppers.append(stopper)

    def report(self, problem: str) -> None:
        if problem not in self.could_not_stop:
            self.could_not_stop.append(problem)

    def stop(self) -> None:
        if self.stop_requested:
            return
        self.stop_requested = True
        tool = self.running_tool()
        if tool and not self.waiting_for_approval and may_outlive_a_stop(tool):
            self.report(f"{tool} had already started and may still finish")
        for stopper in self._stoppers:
            stopper()


def refusal_to_go_on() -> str:
    scope = current.get()
    return "" if scope is None or scope.may_go_on is None or scope.may_go_on() else NO_LONGER_ALLOWED


@contextmanager
def entered(scope: WorkScope):
    token = current.set(scope)
    try:
        yield scope
    finally:
        current.reset(token)
