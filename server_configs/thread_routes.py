from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import auto_model
import builtin_tools
import chat_context
import chat_questions
import file_edit_tool
import permissions
import remote_rules
import routes
import screen_checks
import shell_tool
import task_scheduler
import thread_store
import thread_tracking
import user_data
from agent_loop import run_chat_collected
from atomic_io import set_aside_copies_of
from chat_stream import _sse_line, fixed_context_for
from context_budget import trim_to_budget
from model_failures import ModelFailed
from project_store import Project, with_instructions
from reply_runs import TooManyReplies
from withheld_messages import checked_conversation, what_may_leave

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/threads")

STOP_WAIT_SECONDS = 5
LISTED_TASK_RUNS = 30
STILL_RUNNING = "the work did not stop in time and may still be running"
UNKNOWN_THREAD = "there is no such thread"
DELETED_CHAT = "deleted chat"
NO_ANSWERING_MODEL = ("no model can answer for that chat: pick a model for it that is not Arty, which keeps its own "
                      "memory and tools")
TASK_STATUS = {"ok": thread_store.FINISHED, "error": thread_store.FAILED}

QUESTION_NEEDS = frozenset({"chats.read", permissions.CHAT})

question_limit = chat_questions.QuestionLimit()


class QuestionBody(BaseModel):
    from_chat: str
    to_chat: str
    question: str
    endpoint_id: str = ""
    model: str = ""


class DeliverBody(BaseModel):
    chat: Literal["asking", "asked"] = "asking"


def _account() -> str:
    return user_data.current_user_id.get()


def _may_still_ask(user_id: str) -> bool:
    return routes._account_holds(user_id, QUESTION_NEEDS)


def _settle_lost_records() -> None:
    for record in thread_tracking.records.list():
        if record.status != thread_store.RUNNING:
            continue
        run = routes.reply_runs.get(_account(), record.id)
        if not run or run.finished:
            thread_tracking.records.update(record.id, status=thread_store.LOST, finished=thread_store.now_text(),
                                           note=thread_store.LOST_NOTE,
                                           steps=thread_tracking.stopped_steps(record.steps))


def forget_threads_of_deleted_chats() -> None:
    try:
        chats = {session.id for session in routes.chat_sessions.all()}
        if set_aside_copies_of(routes.chat_sessions.path):
            logger.warning("threads were not tidied, because an unreadable chats file was set aside")
            return
        thread_tracking.records.keep_chats(chats)
    except OSError as error:
        logger.warning("threads were not tidied, because a data file could not be opened: %s", error)


def _shown(text: str) -> str:
    return "\t".join(builtin_tools._with_hidden_characters_shown(part) for part in (text or "").split("\t"))


def _approvals_by_thread() -> dict[str, list[dict]]:
    waiting: dict[str, list[dict]] = {}
    for entry in shell_tool.list_pending(_account()):
        waiting.setdefault(entry.get("work", ""), []).append({
            "id": entry["id"], "type": "command", "tool": entry["tool"], "text": _shown(entry["command"]),
            "cwd": _shown(entry["cwd"]), "untrusted": entry["untrusted"], "unsandboxed": entry["unsandboxed"],
        })
    for edit in file_edit_tool.list_pending(_account()):
        waiting.setdefault(edit.get("work", ""), []).append({
            "id": edit["id"], "type": "edit", "tool": "edit_file", "text": _shown(edit["diff"]),
            "cwd": _shown(edit["path"]), "untrusted": edit["untrusted"], "unsandboxed": False,
        })
    return waiting


def _chats_holding(record: thread_store.ThreadRecord, chats: dict) -> list[str]:
    asking_and_asked = {"asking": chats.get(record.chat_id), "asked": chats.get(record.asked_chat_id)}
    return [name for name, chat in asking_and_asked.items() if chat and chat_questions.holds_answer(chat, record.id)]


def _record_view(record: thread_store.ThreadRecord, chats: dict, approvals: list[dict]) -> dict:
    titles = {chat_id: chat.title for chat_id, chat in chats.items()}
    asked_here = record.kind == thread_store.QUESTION
    both_kept = record.chat_id in titles and (not asked_here or record.asked_chat_id in titles)
    return {
        "id": record.id, "kind": record.kind, "chat_id": record.chat_id,
        "title": titles.get(record.chat_id, DELETED_CHAT), "status": record.status, "started": record.started,
        "finished": record.finished, "steps": record.steps, "note": record.note, "parent_id": "",
        "approvals": approvals, "asked_chat_id": record.asked_chat_id,
        "asked_title": titles.get(record.asked_chat_id, DELETED_CHAT) if asked_here else "",
        "question": record.question if both_kept else "", "answer": record.answer if both_kept else "",
        "delivered": _chats_holding(record, chats),
    }


def _task_views(approvals: dict[str, list[dict]]) -> list[dict]:
    task_scheduler.settle_lost_runs(routes.task_runs)
    names = {task.id: task.name for task in routes.tasks.list()}
    return [{
        "id": run.id, "kind": "task", "chat_id": "", "title": names.get(run.task_id, "deleted task"),
        "status": TASK_STATUS.get(run.status, run.status), "started": run.started, "finished": run.finished,
        "steps": run.steps, "note": run.note or (run.output[:thread_tracking.MAX_NOTE_CHARS]
                                                 if run.status == "error" else ""),
        "parent_id": run.parent_id, "approvals": approvals.get(run.id, []), "asked_chat_id": "", "asked_title": "",
        "question": "", "answer": "", "delivered": [],
    } for run in routes.task_runs.recent(LISTED_TASK_RUNS)]


@router.get("")
async def list_threads():
    _settle_lost_records()
    approvals = _approvals_by_thread()
    chats = {session.id: session for session in routes.chat_sessions.all()}
    views = [_record_view(record, chats, approvals.get(record.id, [])) for record in thread_tracking.records.list()]
    if routes._account_may(_account(), "automations.read"):
        views += _task_views(approvals)
    return {"threads": sorted(views, key=lambda view: view["started"], reverse=True)}


async def _stop_reply_run(run) -> dict:
    routes.reply_runs.stop(_account(), run.id)
    async with run.changed:
        try:
            await asyncio.wait_for(run.changed.wait_for(lambda: run.finished), timeout=STOP_WAIT_SECONDS)
        except asyncio.TimeoutError:
            return {"stopped": False, "could_not_stop": [*run.scope.could_not_stop, STILL_RUNNING]}
    return {"stopped": True, "could_not_stop": run.scope.could_not_stop}


async def _stop_task_run(live: task_scheduler.LiveRun) -> dict:
    live.stop()
    done, _ = await asyncio.wait({live.job}, timeout=STOP_WAIT_SECONDS)
    if not done:
        return {"stopped": False, "could_not_stop": [*live.scope.could_not_stop, STILL_RUNNING]}
    return {"stopped": True, "could_not_stop": live.scope.could_not_stop}


@router.post("/{thread_id}/stop")
async def stop_thread(thread_id: str):
    nothing_to_stop = {"stopped": False, "could_not_stop": []}
    if thread_tracking.records.get(thread_id):
        run = routes.reply_runs.get(_account(), thread_id)
        return await _stop_reply_run(run) if run and not run.finished else nothing_to_stop
    routes._require_rights_for_later(frozenset({permissions.AUTOMATE}))
    if not any(run.id == thread_id for run in routes.task_runs.recent(LISTED_TASK_RUNS)):
        raise HTTPException(404, UNKNOWN_THREAD)
    live = task_scheduler.live_runs.get(thread_id)
    return await _stop_task_run(live) if live and live.owner == _account() else nothing_to_stop


def _chat_or_refused(chat_id: str):
    session = routes.chat_sessions.get(chat_id)
    if not session:
        raise HTTPException(404, chat_questions.GONE)
    return session


def _require_one_project(asking, asked, project_id: str) -> None:
    if not asking.project_id == asked.project_id == project_id:
        raise HTTPException(409, chat_questions.OTHER_PROJECT)


def _refused_question(body: QuestionBody, question: str) -> str:
    if not body.from_chat or not body.to_chat:
        return chat_questions.UNSAVED
    if body.from_chat == body.to_chat:
        return chat_questions.ITSELF
    if not question:
        return chat_questions.EMPTY
    if len(question) > chat_questions.MAX_QUESTION_CHARS:
        return chat_questions.TOO_LONG
    return ""


async def _answering_model(asked, body: QuestionBody, question: str):
    for endpoint_id, model, is_the_chats_own in ((asked.endpoint_id, asked.model, True),
                                                 (body.endpoint_id, body.model, False)):
        if model == auto_model.AUTO:
            pick = await routes._auto_pick([{"role": "user", "content": question}], bool(asked.project_id))
            endpoint_id, model = pick.endpoint_id, pick.model
        elif endpoint_id and model:
            endpoint_id, model = routes._renamed_or_refused(endpoint_id, model)
        endpoint = routes.endpoints.get(endpoint_id) if endpoint_id and model else None
        if not endpoint or routes._brings_own_tools(model) or routes._is_the_arty_connection(endpoint):
            continue
        if not is_the_chats_own:
            routes._require_own_data_reader(endpoint, model)
        return endpoint, model
    raise HTTPException(400, NO_ANSWERING_MODEL)


async def answer_without_tools(endpoint, model: str, system: str, messages: list[dict], session_id: str,
                               may_go_on: Callable[[], bool]) -> str:
    leaving = await routes._what_may_leave(endpoint, model, system, messages, session_id,
                                           remote_rules.applies_to(endpoint, routes._all_endpoints))
    if leaving.declined:
        return leaving.declined
    api_key = routes._api_key_for(endpoint.id, endpoint.provider)
    text = await run_chat_collected(endpoint.base_url, api_key, model, leaving.messages, system=leaving.system)
    if not may_go_on():
        raise RuntimeError(routes.CLOSED_ACCOUNT_STOPPED_REPLY)
    routes.usage.record(endpoint.provider, model, "\n".join(m["content"] for m in leaving.messages), text)
    if leaving.ruled:
        return await routes._reply_under_the_rules(text, leaving.ruled, leaving.caller, messages)
    return await screen_checks.checked_text(text, messages)


async def _answer(endpoint, model: str, asked, project: Project | None, messages: list[dict]) -> str:
    instructions = with_instructions(project, asked.system_prompt)
    system = "\n\n".join(part for part in (instructions, chat_questions.RELAY_NOTE) if part)
    return await answer_without_tools(endpoint, model, system, messages, asked.id, lambda: _may_still_ask(_account()))


async def _answer_stream(endpoint, model: str, asked, project: Project | None, messages: list[dict]):
    try:
        text = await _answer(endpoint, model, asked, project, messages)
    except ModelFailed as failure:
        yield _sse_line(failure.event())
        return
    except (RuntimeError, HTTPException) as failure:
        reason = failure.detail if isinstance(failure, HTTPException) else failure
        logger.warning("a question between chats was not answered: %s", reason)
        yield _sse_line({"error": f"the model could not answer: {reason}"})
        return
    yield _sse_line({"delta": text})
    yield _sse_line({"done": True})


def _checked_chain(body: QuestionBody) -> tuple[list[str], int]:
    asking, asked = _chat_or_refused(body.from_chat), _chat_or_refused(body.to_chat)
    _require_one_project(asking, asked, asking.project_id)
    if routes.reply_runs.chat_is_busy(_account(), asked.id):
        raise HTTPException(409, chat_questions.BUSY)
    held, depth = chat_questions.held_by(asked, thread_tracking.records.list())
    if body.from_chat in held:
        raise HTTPException(409, chat_questions.LOOP)
    if depth + 1 > chat_questions.MAX_DEPTH:
        raise HTTPException(409, chat_questions.TOO_DEEP)
    return sorted({asked.id, *held}), depth + 1


@router.post("/questions")
async def ask_a_chat(body: QuestionBody, request: Request):
    sign_in = routes._sign_in_of(request)
    question = body.question.strip()
    refusal = _refused_question(body, question)
    if refusal:
        raise HTTPException(400, refusal)
    _settle_lost_records()
    _checked_chain(body)
    asked = _chat_or_refused(body.to_chat)
    plugins = routes._plugins_of_this_account()
    instructions = with_instructions(routes._project_of_chat(asked), asked.system_prompt) or ""
    checked = await checked_conversation([{"role": "user", "content": question}], plugins, routes._marked_chat(""), instructions)
    if checked.refusal:
        raise HTTPException(400, checked.refusal.reason)
    told = await what_may_leave(asked.messages, plugins, routes._marked_chat(asked.id))
    endpoint, model = await _answering_model(asked, body, question)
    routes._require_model(model, endpoint)
    await routes._require_connection_up(endpoint)
    await routes._require_listed_model(endpoint, model)
    if not question_limit.take(_account()):
        raise HTTPException(429, chat_questions.TOO_MANY)
    routes._take_generation()
    try:
        chain, depth = _checked_chain(body)
        asked = _chat_or_refused(body.to_chat)
        project = routes._project_of_chat(asked)
        window = chat_context.trim_window(fixed_context_for(endpoint.base_url, model), asked.params)
        messages = trim_to_budget(chat_questions.transcript_for(told, question), window)
        run = routes.reply_runs.start(
            _account(), f"question:{uuid.uuid4().hex}", -1,
            _answer_stream(endpoint, model, asked, project, messages),
            thread_tracking.tracking(account_is_open=_may_still_ask),
            reason_to_close=routes._reason_to_close(_account(), sign_in.is_current, QUESTION_NEEDS),
            recheck_seconds=routes.ACCOUNT_RECHECK_SECONDS)
    except TooManyReplies as error:
        routes._give_back_generation()
        raise HTTPException(429, str(error)) from error
    except HTTPException:
        routes._give_back_generation()
        raise
    thread_tracking.started(run, thread_store.ThreadRecord(
        id=run.id, kind=thread_store.QUESTION, chat_id=body.from_chat, asked_chat_id=body.to_chat,
        question=question, chain=chain, depth=depth, project_id=asked.project_id))
    return {"id": run.id}


@router.post("/{thread_id}/deliver")
async def deliver_answer(thread_id: str, body: DeliverBody):
    record = thread_tracking.records.get(thread_id)
    if not record or record.kind != thread_store.QUESTION:
        raise HTTPException(404, UNKNOWN_THREAD)
    if record.status != thread_store.FINISHED:
        raise HTTPException(409, "there is no answer to add yet")
    asking, asked = _chat_or_refused(record.chat_id), _chat_or_refused(record.asked_chat_id)
    _require_one_project(asking, asked, record.project_id)
    target, other = (asking, asked) if body.chat == "asking" else (asked, asking)
    if chat_questions.holds_answer(target, record.id):
        return {"added": False, "chat_id": target.id}
    if routes.reply_runs.chat_is_busy(_account(), target.id):
        raise HTTPException(409, chat_questions.BUSY)
    if body.chat == "asking":
        heading = chat_questions.ANSWER_HEADING
        mark = {"chat": asked.id, "chain": record.chain, "depth": record.depth}
    else:
        heading, mark = chat_questions.KEPT_HEADING, None
    message = chat_questions.quoted_message(heading, other.title, record, mark)
    if not routes.chat_sessions.append_message(target.id, {**message, "created": thread_store.now_text()},
                                               untrusted_content=True):
        raise HTTPException(404, chat_questions.GONE)
    return {"added": True, "chat_id": target.id}
