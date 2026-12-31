from __future__ import annotations

import contextlib
import functools
import time
from collections.abc import Callable

QUIET_SECONDS = 20.0
STAYS_LOADED_SECONDS = 600.0


class ModelActivity:

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._answering = 0
        self._last_sign: float | None = None
        self._last_answers: dict[str, tuple[str, float]] = {}
        self._listeners: list[Callable[[], None]] = []

    def when_somebody_writes(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def somebody_writes(self) -> None:
        self._last_sign = self.clock()
        for listener in self._listeners:
            listener()

    def begin(self, base_url: str, model: str) -> Callable[[], None]:
        self.somebody_writes()
        self._answering += 1

        def end() -> None:
            self._answering -= 1
            self._last_sign = self.clock()
            self._last_answers[base_url.rstrip("/")] = (model, self._last_sign)
        return end

    def is_quiet(self) -> bool:
        waited_long_enough = self._last_sign is None or self.clock() - self._last_sign >= QUIET_SECONDS
        return self._answering == 0 and waited_long_enough

    def answered_last_with(self, base_url: str, model: str) -> bool:
        last_model, ended = self._last_answers.get(base_url.rstrip("/"), ("", 0.0))
        return last_model == model and self.clock() - ended < STAYS_LOADED_SECONDS


activity = ModelActivity()


def noted(stream):
    @functools.wraps(stream)
    async def with_a_note(base_url: str, api_key: str | None, model: str, *request, **settings):
        end = activity.begin(base_url, model)
        try:
            async with contextlib.aclosing(stream(base_url, api_key, model, *request, **settings)) as pieces:
                async for piece in pieces:
                    yield piece
        finally:
            end()
    return with_a_note
