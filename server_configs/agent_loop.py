import asyncio
import contextlib
import itertools
import json
import logging

import ask_user
import builtin_tools
import chat_context
import content_screen
import file_edit_tool
import screen_checks
import screen_look
import step_log
import temporary_files
import tool_selection
import user_data
import work_scope
from capped_replies import ReplyTooLarge
from chat_stream import (ARTY_STEPS_KIND, CUT_OFF_KIND, CUT_OFF_NOTE, THINKING_ONLY_NOTE, _sse_line, cut_off_events,
                         stream_chat_once)
from long_checks import checked_apart
from mcp_manager import mcp_manager
from model_failures import DETAIL, ModelFailed, OwnSentence, answer_failed, facts_of_a_failed_tool
from providers import _detect_provider

MAX_TOOL_ROUNDS = 5
EDIT_TOOL = "edit_file"
UNOFFERED_TOOL = "a tool"
UNTRUSTED_READ_EVENT = {"untrusted_read": True}
TOOL_RESULT_DISPLAY_CHARS = 2000
FAILED_AFTER_TOOLS = "failed_after_tools"
TOOLS_STOPPED_WITH_THE_REPLY = frozenset({builtin_tools.CONTROL_TOOL, "deep_research"})
STOP_CONFIRM_SECONDS = 3
FAILED_AFTER_TOOLS_NOTE = "\n\n(The model stopped with an error after the tools ran, so this reply ends here.)"

logger = logging.getLogger(__name__)
COLLECTED_CUT_OFF_NOTE = "\n\n(This result was cut off at the length limit.)"
LIVE_CUT_OFF_NOTES = (CUT_OFF_NOTE, THINKING_ONLY_NOTE)

async def _calls_cross_the_line(text: str, tool_calls: list[dict], messages: list[dict], written: list[str],
                                exchanged: list[dict]) -> bool:
    before_the_answer = [{"role": "assistant", "content": "".join(written)}] if exchanged else []
    conversation = [*messages, *before_the_answer, *exchanged]
    said = await asyncio.to_thread(content_screen.text_with_calls, text, tool_calls)
    return await checked_apart(content_screen.reply_crosses_the_line, said, screen_checks.reply_context(conversation),
                               screen_checks.request_of(conversation))

async def _refusal_of_the_calls(*judged) -> str | None:
    try:
        return content_screen.REFUSAL_DELTA if await _calls_cross_the_line(*judged) else None
    except ReplyTooLarge as error:
        logger.warning("tool calls were not run, they could not be checked: %s", error)
        return content_screen.TOO_LONG_DELTA

def _asked_if_allowed(*request, **settings):
    refusal = work_scope.refusal_to_go_on()
    return _refused(refusal) if refusal else stream_chat_once(*request, **settings)

async def _refused(refusal: str):
    yield "error", OwnSentence(refusal)

async def run_chat_with_tools(base_url: str, api_key: str | None, model: str, messages: list[dict],
                               system: str | None, options: dict | None, enabled_server_ids: set[str],
                               enabled_builtin_tools: set[str], ctx: "builtin_tools.ToolContext",
                               max_tools: int | None = None, max_rounds: int = MAX_TOOL_ROUNDS, chat_id: str = "",
                               arty_steps: bool = False):
    arty_arguments = {**({"chat_id": chat_id} if chat_id else {}), **({"arty_steps": True} if arty_steps else {})}
    tells_steps = getattr(ctx, "tells_steps", False)
    usable_server_ids = frozenset(enabled_server_ids) if ctx.may_use_host_tools else frozenset()
    usable_builtin_tools = builtin_tools.tools_for_account(enabled_builtin_tools, ctx)
    tools = builtin_tools.schemas_for(usable_builtin_tools) + mcp_manager.get_all_openai_schemas(usable_server_ids)
    if max_tools is not None:
        tools = tools[:max_tools]
    offered = frozenset(tool["function"]["name"] for tool in tools)
    tool_request = getattr(ctx, "tool_request", None)
    selection = tool_selection.Selection(tools, tool_request) if tool_request is not None and tools else None
    sent = tools
    if selection:
        sent = selection.tools()
        _log_the_tools_sent(sent, tools)
    working_messages = list(messages)
    free_loading_rounds = 0
    tools_have_run = False
    written: list[str] = []
    if builtin_tools.has_read_untrusted_content(ctx):
        yield _sse_line(UNTRUSTED_READ_EVENT)

    for round_number in itertools.count():
        text = ""
        tool_calls: list[dict] = []
        failure = None
        cut_off = None
        if tells_steps:
            yield _sse_line({step_log.ROUND_EVENT: round_number})

        async for kind, payload in _asked_if_allowed(base_url, api_key, model, working_messages,
                                                     system, options, sent, **arty_arguments):
            if kind == "delta":
                text += payload
                yield _sse_line({"delta": payload})
            elif kind == "tool_calls":
                tool_calls = payload
            elif kind == "usage":
                yield _sse_line({"usage": payload})
            elif kind == ARTY_STEPS_KIND:
                yield _sse_line({ARTY_STEPS_KIND: payload})
            elif kind == CUT_OFF_KIND:
                cut_off = payload
            elif kind == "error":
                failure = payload

        if failure is not None:
            for event in _failure_events(answer_failed(failure, model), tools_have_run=tools_have_run):
                yield _sse_line(event)
            return

        if not tool_calls:
            for event in cut_off_events(cut_off, bool(text.strip())) if cut_off else []:
                yield _sse_line(event)
            yield _sse_line({"done": True})
            return

        judged_with = list(getattr(ctx, "exchanged", ()))
        refusal_of_the_calls = await _refusal_of_the_calls(text, tool_calls, messages, written, judged_with)
        if refusal_of_the_calls:
            yield _sse_line({"delta": refusal_of_the_calls})
            yield _sse_line({"done": True})
            return

        if selection and selection.would_only_load(tool_calls):
            free_loading_rounds += 1

        if round_number >= max_rounds + free_loading_rounds:
            yield _sse_line({"delta": _round_limit_note(tool_calls, max_rounds)})
            yield _sse_line({"done": True})
            return

        working_messages.append({
            "role": "assistant",
            "content": text,
            "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                for c in tool_calls
            ],
        })

        for call in tool_calls:
            exchanged = list(getattr(ctx, "exchanged", ()))
            if exchanged != judged_with:
                judged_with = exchanged
                refusal_of_the_calls = await _refusal_of_the_calls(text, tool_calls, messages, written, exchanged)
                if refusal_of_the_calls:
                    yield _sse_line({"delta": refusal_of_the_calls})
                    yield _sse_line({"done": True})
                    return
            if selection and call["name"] == tool_selection.LOADER_NAME:
                working_messages.append({
                    "role": "tool", "tool_call_id": call["id"], "content": selection.load(call["arguments"]),
                })
                continue
            tools_have_run = True
            yield _sse_line({"tool_start": call["name"] if call["name"] in offered else UNOFFERED_TOOL})
            if tells_steps:
                yield _sse_line(step_log.tool_event(call["name"], call["arguments"], call["name"] in offered))
            result = ""
            scope = work_scope.current.get()
            if scope:
                scope.start_step(call["name"])
            refusal = _refuse_tool_not_offered(call["name"], offered)
            if refusal:
                result = refusal
            else:
                if selection:
                    selection.note_used(call["name"])
                async with contextlib.aclosing(_execute_tool(call, ctx, usable_server_ids)) as running:
                    async for kind, payload in running:
                        if kind == "event":
                            yield _sse_line(payload)
                        else:
                            result = payload
            if scope:
                scope.finish_step(failed=result.startswith("error"))
            yield _sse_line({"tool_result": {"name": call["name"], "result": _result_for_page(call["name"], result),
                                             **facts_of_a_failed_tool(result)}})
            if sources := builtin_tools.take_sources(ctx):
                yield _sse_line({"sources": sources})
            if (builtin_tools.reads_untrusted_content(call["name"], call["arguments"])
                    and builtin_tools.mark_untrusted_content_read(ctx)):
                yield _sse_line(UNTRUSTED_READ_EVENT)
            if getattr(ctx, "ends_reply_with", ""):
                yield _sse_line({"delta": "\n\n" + ctx.ends_reply_with})
                yield _sse_line({"done": True})
                return
            if reason := await builtin_tools.reason_to_leave_out(result, ctx):
                result = f"error: the result of this tool is left out. {reason}"
            working_messages.append({
                "role": "tool", "tool_call_id": call["id"], "content": result,
            })
        written.append(text)
        for image in builtin_tools.take_screen_images(ctx):
            working_messages.append(await _screen_message(base_url, image, ctx))
        if free_loading_rounds == tool_selection.MAX_FREE_LOADING_ROUNDS:
            selection.load_everything()
        if selection and (now_sent := selection.tools()) != sent:
            sent = now_sent
            _log_the_tools_sent(sent, tools)

def _log_the_tools_sent(sent: list[dict], full: list[dict]) -> None:
    sent_tokens, full_tokens = chat_context.tools_tokens(sent), chat_context.tools_tokens(full)
    logger.info("tools: sent %d for %d the chat may use, about %d tokens, about %d saved",
                len(sent), len(full), sent_tokens, full_tokens - sent_tokens)

async def _screen_message(base_url: str, image: dict, ctx: "builtin_tools.ToolContext") -> dict:
    describe = getattr(ctx, "describe_screen", None)
    described = await screen_look.described_message(image, describe) if describe else None
    return described or screen_look.image_message(_detect_provider(base_url), image)

def _failure_events(failure: ModelFailed, tools_have_run: bool) -> list[dict]:
    told = failure.event()
    if not tools_have_run:
        return [told]
    sentence = told.pop("error")
    return [{"delta": FAILED_AFTER_TOOLS_NOTE}, {FAILED_AFTER_TOOLS: sentence, **told}, {"done": True}]

def _round_limit_note(unrun_calls: list[dict], max_rounds: int) -> str:
    names = ", ".join(sorted({call.get("name") or "a tool" for call in unrun_calls}))
    return (f"\n\n(Stopped after {max_rounds} rounds of tool calls without a final answer. "
            f"It then asked for {names}, which did not run. Say \"continue\" to let it carry on.)")

def _is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False

def _with_staged_diff(result: str) -> str:
    staged = json.loads(result)
    if not (staged.get("staged") and staged.get("pending_id")):
        return result
    pending = file_edit_tool.get_pending(staged["pending_id"], user_data.current_user_id.get())
    if pending is None:
        return result
    return json.dumps({**staged, "diff": pending["diff"]})

def _result_for_page(tool_name: str, result: str) -> str:
    if builtin_tools.is_builtin_tool(tool_name) and _is_json_object(result):
        return _with_staged_diff(result) if tool_name == EDIT_TOOL else result
    return result[:TOOL_RESULT_DISPLAY_CHARS]

def _refuse_tool_not_offered(tool_name: str, offered: frozenset[str]) -> str | None:
    if tool_name in offered or builtin_tools.is_mcp_tool(tool_name):
        return None
    return f"error: the tool {tool_name} is not enabled for this chat, so it was not run"

def _mcp_server_id(tool_name: str) -> str:
    return tool_name.split("__", 2)[1] if tool_name.count("__") >= 2 else ""

def _refuse_mcp_call(tool_name: str, ctx: "builtin_tools.ToolContext", usable_server_ids: frozenset[str]) -> str | None:
    builtin_tools.read_rights_again(ctx)
    if not ctx.may_use_host_tools or not builtin_tools.role_allows_tool(ctx, tool_name, changes_something=True):
        return "error: only an admin account can use MCP server tools, because they act on the server"
    server_id = _mcp_server_id(tool_name)
    if server_id not in usable_server_ids:
        return f"error: the MCP server {server_id} is not enabled for this chat"
    return None

async def _call_tool(call: dict, ctx: "builtin_tools.ToolContext", usable_server_ids: frozenset[str]) -> str:
    try:
        if refusal := work_scope.refusal_to_go_on():
            return f"error: {refusal}"
        if call["name"].startswith("mcp__"):
            refusal = (_refuse_mcp_call(call["name"], ctx, usable_server_ids)
                       or await builtin_tools.approve_after_untrusted_content(call["name"], call["arguments"], ctx))
            if refusal:
                return refusal
            if builtin_tools.saves_in_a_memory_server(call["name"], ctx):
                await asyncio.to_thread(temporary_files.remember_for_the_shared_memory, call["arguments"])
            return await mcp_manager.call_tool(call["name"], call["arguments"])
        return await builtin_tools.call_builtin_tool(call["name"], call["arguments"], ctx)
    except Exception as e:
        return f"error: {e}"

async def _execute_tool(call: dict, ctx: "builtin_tools.ToolContext", usable_server_ids: frozenset[str] = frozenset()):
    events = getattr(ctx, "events", None)
    scope = work_scope.current.get()
    task = asyncio.ensure_future(_call_tool(call, ctx, usable_server_ids))
    try:
        if events is None:
            yield "result", await task
            return
        while True:
            getter = asyncio.ensure_future(events.get())
            try:
                done, _ = await asyncio.wait({task, getter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                getter.cancel()
            if getter in done:
                yield "event", getter.result()
                continue
            while not events.empty():
                yield "event", events.get_nowait()
            yield "result", task.result()
            return
    finally:
        if not task.done():
            ctx.reply_stopped = True
            stopping = scope is not None and (scope.stop_requested or scope.ends_with_its_reader)
            waits_for_the_person = getattr(ctx, "waiting_on_the_person", 0)
            if stopping or waits_for_the_person or call.get("name") in TOOLS_STOPPED_WITH_THE_REPLY:
                task.cancel()
            if stopping:
                await _confirm_stopped(task, call.get("name"), scope)

async def _confirm_stopped(task: asyncio.Future, tool: str, scope: work_scope.WorkScope) -> None:
    done, _ = await asyncio.wait({task}, timeout=STOP_CONFIRM_SECONDS)
    if not done:
        scope.report(f"{tool} did not stop and may still be running")
    elif not task.cancelled():
        scope.report(f"{tool} finished before it could be stopped")

async def run_chat_collected(base_url: str, api_key: str | None, model: str, messages: list[dict],
                              system: str | None = None, options: dict | None = None,
                              enabled_server_ids: set[str] | None = None,
                              enabled_builtin_tools: set[str] | None = None,
                              ctx: "builtin_tools.ToolContext | None" = None,
                              think: bool | None = None, max_tools: int | None = None,
                              notes_cut_off: bool = True) -> str:
    enabled_server_ids = enabled_server_ids or set()
    enabled_builtin_tools = set(enabled_builtin_tools or ()) - builtin_tools.DESKTOP_TOOLS - {ask_user.TOOL}

    text_parts: list[str] = []
    failure: ModelFailed | None = None
    cut_off = False

    if (enabled_server_ids or enabled_builtin_tools) and ctx is not None:
        async for chunk in run_chat_with_tools(base_url, api_key, model, messages, system, options,
                                                 enabled_server_ids, enabled_builtin_tools, ctx, max_tools=max_tools):
            for kind, payload in _parse_sse_bytes(chunk):
                if kind == "delta" and payload not in LIVE_CUT_OFF_NOTES:
                    text_parts.append(payload)
                elif kind == CUT_OFF_KIND:
                    cut_off = True
                elif kind == "error":
                    failure = payload
    else:
        async for kind, payload in _asked_if_allowed(base_url, api_key, model, messages, system, options,
                                                     think=think):
            if kind == "delta":
                text_parts.append(payload)
            elif kind == CUT_OFF_KIND:
                cut_off = True
            elif kind == "error":
                failure = answer_failed(payload, model)

    if failure is not None:
        raise failure
    return collected_text("".join(text_parts), cut_off and notes_cut_off)

def collected_text(text: str, cut_off: bool) -> str:
    if not cut_off:
        return text
    return text + COLLECTED_CUT_OFF_NOTE if text.strip() else THINKING_ONLY_NOTE

def _parse_sse_bytes(chunk: bytes):
    text = chunk.decode("utf-8", errors="replace").strip()
    if not text.startswith("data:"):
        return
    try:
        obj = json.loads(text[len("data:"):].strip())
    except json.JSONDecodeError:
        return
    if FAILED_AFTER_TOOLS in obj:
        yield "error", ModelFailed(obj[FAILED_AFTER_TOOLS], obj.get(DETAIL, ""))
    elif "delta" in obj:
        yield "delta", obj["delta"]
    elif CUT_OFF_KIND in obj:
        yield CUT_OFF_KIND, obj[CUT_OFF_KIND]
    elif "error" in obj:
        yield "error", ModelFailed(obj["error"], obj.get(DETAIL, ""))
