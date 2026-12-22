from __future__ import annotations

import json
from collections.abc import Callable

import user_data
from thread_store import FAILED, FINISHED, QUESTION, REPLY, RUNNING, STOPPED, ThreadRecord, now_text

FAILED_AFTER_TOOLS = "failed_after_tools"
MAX_NOTE_CHARS = 500
MAX_ANSWER_CHARS = 8000
ANSWER_CUT_NOTE = "\n(The rest of this answer was cut off because it was too long.)"
NO_ANSWER = "no answer came back"

records = user_data.PerUser("threads")


def _events(chunks: list[bytes]):
    for chunk in chunks:
        line = chunk.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[len("data:"):])
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def _text_and_failure(chunks: list[bytes]) -> tuple[str, str]:
    parts, failure = [], ""
    for event in _events(chunks):
        if isinstance(event.get("delta"), str):
            parts.append(event["delta"])
        failure = str(event.get("error") or event.get(FAILED_AFTER_TOOLS) or failure)
    return "".join(parts), failure


def _cut(answer: str) -> str:
    return answer if len(answer) <= MAX_ANSWER_CHARS else answer[:MAX_ANSWER_CHARS] + ANSWER_CUT_NOTE


def stopped_steps(steps: list[dict]) -> list[dict]:
    return [{**step, "state": STOPPED} if step["state"] == RUNNING else step for step in steps]


def outcome_of(run, completed: bool) -> dict:
    text, failure = _text_and_failure(run.chunks)
    problems = list(run.scope.could_not_stop)
    if run.scope.stop_requested:
        status = STOPPED
    elif completed and text and not failure:
        status = FINISHED
    else:
        status = FAILED
        problems.append(failure or NO_ANSWER)
    return {"status": status, "finished": now_text(), "steps": stopped_steps(run.scope.steps),
            "note": "; ".join(problems)[:MAX_NOTE_CHARS], "answer": _cut(text) if status == FINISHED else ""}


def started(run, record: ThreadRecord) -> None:
    def keep_steps() -> None:
        if user_data.registry.has_data_for(run.user_id):
            records.update(run.id, steps=list(run.scope.steps))

    records.add(record)
    run.scope.on_change = keep_steps


def reply_started(run) -> None:
    started(run, ThreadRecord(id=run.id, kind=REPLY, chat_id=run.session_id))


def tracking(save: Callable | None = None, account_is_open: Callable[[str], bool] | None = None) -> Callable:
    def on_finished(run, completed: bool) -> None:
        if not user_data.registry.has_data_for(run.user_id):
            return
        with user_data.run_as(run.user_id):
            record = records.get(run.id)
            if record:
                changes = outcome_of(run, completed)
                if record.kind != QUESTION:
                    changes.pop("answer")
                elif account_is_open and not account_is_open(run.user_id):
                    changes.update(status=STOPPED, answer="")
                records.update(run.id, **changes)
        if save:
            save(run, completed)
    return on_finished
