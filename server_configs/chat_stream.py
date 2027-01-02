import asyncio
import io
import json
import logging
import math
import re

import httpx

import arty_account
import server_events
import user_data
import work_scope
from capped_replies import (IDENTITY_ENCODING, MAX_JSON_REPLY_BYTES, MAX_LONG_REPLY_BYTES, REPLY_TOO_LONG, ReplyTooLarge, TooMuchInside,
                            holds_too_many_values, memory_for_values, parsed_json, start_of_the_body, unpacked_text)
from connection_health import MAX_MODEL_ID_CHARS
from connection_words import CALL_ERRORS, connection_reason, plain_connection_reason
from error_scrubbing import original_to_show
from main_model import main_model
import model_activity
from model_failures import (ANSWERED_STATUS, CONNECT_TIMEOUTS, NEVER_SENT_ERRORS, BrokenOffAfterSending, MainModelDown,
                            NeverReachedInTime, NeverReachedServer, OwnSentence, SentNothing, TimedOut, answer_failed)
from helper_tasks import thinks_by_default
from ollama_runner import fixed_context, for_runner
from pinned_addresses import client_for
from providers import _detect_provider, build_chat_url, build_headers, build_tools_param
from remote_text import with_ordinary_encoding

MAX_ERROR_CHARS = 500
NO_ERROR_DETAILS = "the model server gave no details"
NANOSECONDS_PER_SECOND = 1_000_000_000
MILLISECONDS_PER_SECOND = 1000
STREAM_OPTIONS_FIELD = "stream_options"
USAGE_IN_STREAM = {"include_usage": True}
CUT_CALL = OwnSentence("the model's tool call was cut off or could not be read, so starfire did not run it; try again")
NOTHING_SENT = SentNothing("the model server sent nothing back")
ENDLESS_REPLY = OwnSentence("the model server's reply was too long, so starfire stopped it")
ARTY_CHAT_ID_HEADER = "X-Arty-Chat-Id"
ARTY_STEPS_HEADER = "X-Arty-Steps"
ARTY_STEPS_KIND = "arty_steps"

class CutToolCall(Exception):
    pass

class NothingArrived(Exception):
    pass

CUT_OFF_KIND = "cut_off"
CUT_OFF_NOTE = "\n\n(This reply hit the length limit and was cut off here. Use Continue to carry on.)"
THINKING_ONLY_NOTE = ("The model used its whole length limit on thinking and wrote no answer. "
                      "Try again or ask for a shorter answer.")
LENGTH_LIMIT_REASONS = ("length", "max_tokens")
MAIN_DOWN = "The main model couldn't answer just now ({reason}). Try again in a moment, or pick a different model in the model list."
REASON_CHARS = 160
UNREACHABLE_REASON = "the AI engine could not be reached"
NOT_REACHED = "cannot reach the model server"
STOPPED_EARLY = "the model server stopped before the reply was complete"
BROKEN_OFF_REASON = "the connection to the AI engine broke"
ENGINE_PREFIX = "Ollama:"
BUSY_CARD = re.compile(r"no room on the GPU for .+: every loaded model is busy"
                       r"|is still answering another request with different settings")
BUSY_CARD_WAIT_SECONDS = 5
BUSY_CARD_RETRIES = 1
OUTPUT_KINDS = ("delta", "tool_calls")
SERVER_FAULT_STATUS = 500
REFUSED_STATUS = re.compile(r"^Ollama (\d{3}):")
WINDOW_OVERFLOW = re.compile(r"context (size|length|window)|exceed_context_size|longer than the context", re.IGNORECASE)

ROLE_FIELD = "role"
OUTPUT_EVENT_TYPES = {"content_block_start", "content_block_delta"}

def _carries_output(piece: dict) -> bool:
    return any(value for name, value in piece.items() if name != ROLE_FIELD)

def _failure(message: str, heard_output: bool) -> str:
    return BrokenOffAfterSending(message) if heard_output else message

logger = logging.getLogger(__name__)
TEXT_PART = "text"
MAX_INDEX_DIGITS = 9
MAX_TOKEN_COUNT = 10**12
MAX_LINE_CHARS = MAX_JSON_REPLY_BYTES
MAX_CHARS_OF_CALLS = MAX_JSON_REPLY_BYTES
MEMORY_FOR_A_LINE = 64 * 1024 * 1024
KEPT_CHARS_OF_A_CALL = 512

def _is_text_part(part) -> bool:
    return isinstance(part, dict) and part.get("type") == TEXT_PART and isinstance(part.get("text"), str)

def _is_whole_number(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return value.is_integer()
    if isinstance(value, str):
        return value.isascii() and value.isdigit() and len(value) <= MAX_INDEX_DIGITS
    return isinstance(value, int)

class _ReplyShapes:

    def __init__(self, reader: str):
        self.reader = reader
        self.reported = False

    def skip(self, value, field: str) -> None:
        if value is None or self.reported:
            return
        self.reported = True
        logger.warning("%s reply: skipped the %s because it was sent as %s; later skips in this reply are not logged",
                       self.reader, field, type(value).__name__)

    def drop_nameless_call(self) -> None:
        if self.reported:
            return
        self.reported = True
        logger.warning("%s reply: dropped a tool call with no name; later skips in this reply are not logged",
                       self.reader)

    def object(self, value, field: str) -> dict:
        if isinstance(value, dict):
            return value
        self.skip(value, field)
        return {}

    def items(self, value, field: str) -> list:
        if isinstance(value, list):
            return value
        self.skip(value, field)
        return []

    def objects(self, value, field: str) -> list[dict]:
        found = []
        for each in self.items(value, f"{field} list"):
            if isinstance(each, dict):
                found.append(each)
            else:
                self.skip(each, field)
        return found

    def text(self, value, field: str) -> str:
        if isinstance(value, str):
            return value
        self.skip(value, field)
        return ""

    def content(self, value, field: str) -> str:
        if isinstance(value, list):
            return "".join(part["text"] for part in value if _is_text_part(part))
        return self.text(value, field)

    def identifier(self, value, field: str) -> str:
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return self.text(value, field)

    def position(self, value, field: str) -> int:
        if _is_whole_number(value):
            return int(value)
        self.skip(value, field)
        return 0

    def arguments(self, value, field: str) -> str:
        if isinstance(value, dict):
            return _serialised_arguments(value)
        return self.text(value, field)

UNREADABLE_JSON = (ValueError, RecursionError)

def _refuse_constant(name: str):
    raise ValueError(f"{name} is not a finite number")

def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"{text} is not a finite number")
    return number

def _parsed_arguments(text: str) -> dict:
    if not text:
        return {}
    try:
        parsed = parsed_json(text, MEMORY_FOR_A_LINE, parse_constant=_refuse_constant, parse_float=_finite_float)
    except UNREADABLE_JSON:
        return {}
    return parsed if isinstance(parsed, dict) else {}

def _is_cut(arguments: str) -> bool:
    try:
        json.loads(arguments, parse_int=str)
    except json.JSONDecodeError:
        return bool(arguments.strip())
    except RecursionError:
        return arguments.lstrip().startswith("{")
    return False

def _serialised_arguments(value: dict) -> str:
    if not value:
        return ""
    try:
        return json.dumps(value, allow_nan=False)
    except UNREADABLE_JSON:
        return ""

def _finite_arguments(value):
    if isinstance(value, dict) and value and not _serialised_arguments(value):
        return {}
    return value

class _KeptCalls:

    def __init__(self):
        self.chars = 0
        self.memory = 0

    def keep(self, *texts: str) -> None:
        self.chars += sum(map(len, texts))
        if self.chars > MAX_CHARS_OF_CALLS:
            raise ReplyTooLarge("the tool calls of the reply were too large")

    def new_call(self) -> dict:
        self.chars += KEPT_CHARS_OF_A_CALL
        return {"id": None, "name": None, "arguments": io.StringIO()}

    def add_arguments(self, call: dict, text: str) -> None:
        self.keep(text)
        call["arguments"].write(text)

    def keep_values(self, text: str) -> None:
        self.memory += memory_for_values(text, MEMORY_FOR_A_LINE)
        if self.memory > MEMORY_FOR_A_LINE:
            raise TooMuchInside("the tool calls of the reply held too many values")

    def parsed_arguments(self, text: str) -> dict:
        self.keep_values(text)
        parsed = _parsed_arguments(text)
        if not parsed and _is_cut(text):
            raise CutToolCall
        return parsed

def _history_arguments(value) -> dict:
    if isinstance(value, str):
        return _parsed_arguments(value)
    return _finite_arguments(value) if isinstance(value, dict) else {}

LINE_BREAK = "\n"
STREAM_END = re.compile(r"\s*data:\s*\[DONE\]\s*")
SAYS_NOTHING = re.compile(r"\s*(?:(?::|event:|id:|retry:).*|data:\s*+(?:\[DONE\]|\{\s*\"type\"\s*:\s*\"ping\"\s*\})?\s*)?")

def _is_too_much(line: str) -> bool:
    return len(line) > MAX_LINE_CHARS or holds_too_many_values(line, MEMORY_FOR_A_LINE)

async def _capped_lines(r: httpx.Response, max_bytes: int):
    unfinished: list[str] = []
    received = waiting = 0
    heard_something = False
    async for text in unpacked_text(r):
        received += len(text)
        if received > max_bytes:
            yield None
            return
        *finished, rest = text.split(LINE_BREAK)
        if finished:
            finished[0] = "".join(unfinished) + finished[0]
            unfinished, waiting = [], 0
        for line in finished:
            if _is_too_much(line):
                yield None
                return
            heard_something = heard_something or not SAYS_NOTHING.fullmatch(line)
            if not heard_something and STREAM_END.fullmatch(line):
                raise NothingArrived
            yield line
        if rest:
            unfinished.append(rest)
            waiting += len(rest)
        if waiting > MAX_LINE_CHARS:
            yield None
            return
    if unfinished:
        line = "".join(unfinished)
        heard_something = heard_something or not SAYS_NOTHING.fullmatch(line)
        if heard_something:
            yield None if _is_too_much(line) else line
    if not heard_something:
        raise NothingArrived

def _lines(r: httpx.Response, max_bytes: int | None):
    with_ordinary_encoding(r)
    return _capped_lines(r, MAX_LONG_REPLY_BYTES if max_bytes is None else max_bytes)

def _too_long(max_bytes: int | None) -> tuple:
    return ("error", ENDLESS_REPLY) if max_bytes is None else (REPLY_TOO_LONG, max_bytes)

def _sse_line(payload: dict) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode()

def _is_finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not isinstance(value, float) or math.isfinite(value)

def _token_count(value) -> int | None:
    if not _is_finite_number(value) or not 0 <= value <= MAX_TOKEN_COUNT:
        return None
    return int(value)

def _seconds(value, units_per_second: int) -> float | None:
    if not _is_finite_number(value) or value <= 0:
        return None
    try:
        return value / units_per_second
    except OverflowError:
        return None

def _usage(prompt_tokens=None, completion_tokens=None, cached_prompt_tokens=None,
           generation_seconds: float | None = None, context_window=None) -> dict | None:
    counts = {"prompt_tokens": _token_count(prompt_tokens), "completion_tokens": _token_count(completion_tokens),
              "cached_prompt_tokens": _token_count(cached_prompt_tokens),
              "context_window": _token_count(context_window) or None}
    reported = {name: value for name, value in counts.items() if value is not None}
    if "prompt_tokens" not in reported and "completion_tokens" not in reported:
        return None
    if generation_seconds and reported.get("completion_tokens"):
        reported["generation_seconds"] = round(generation_seconds, 4)
    return reported

def _ollama_usage(done: dict, payload: dict) -> dict | None:
    return _usage(prompt_tokens=done.get("prompt_eval_count"), completion_tokens=done.get("eval_count"),
                  cached_prompt_tokens=done.get("prompt_eval_cached_count"),
                  generation_seconds=_seconds(done.get("eval_duration"), NANOSECONDS_PER_SECOND),
                  context_window=(payload.get("options") or {}).get("num_ctx"))

def _openai_usage(usage, timings) -> dict | None:
    usage = usage if isinstance(usage, dict) else {}
    timings = timings if isinstance(timings, dict) else {}
    details = usage.get("prompt_tokens_details")
    prompt_tokens = usage.get("prompt_tokens")
    cached_prompt_tokens = details.get("cached_tokens") if isinstance(details, dict) else None
    timed_prompt_tokens = _token_count(timings.get("prompt_n"))
    if timed_prompt_tokens is not None:
        cached_prompt_tokens = _token_count(timings.get("cache_n"))
        prompt_tokens = timed_prompt_tokens + (cached_prompt_tokens or 0)
    return _usage(prompt_tokens=prompt_tokens,
                  completion_tokens=usage.get("completion_tokens", timings.get("predicted_n")),
                  cached_prompt_tokens=cached_prompt_tokens,
                  generation_seconds=_seconds(timings.get("predicted_ms"), MILLISECONDS_PER_SECOND))

def _anthropic_usage(started: dict, output_tokens) -> dict | None:
    written = _token_count(started.get("cache_creation_input_tokens")) or 0
    cached = _token_count(started.get("cache_read_input_tokens"))
    fresh = _token_count(started.get("input_tokens"))
    prompt_tokens = None if fresh is None else fresh + written + (cached or 0)
    return _usage(prompt_tokens=prompt_tokens, completion_tokens=output_tokens, cached_prompt_tokens=cached)

def _build_messages(messages: list[dict], system: str | None) -> list[dict]:
    return ([{"role": "system", "content": system}] + messages) if system else messages

def _to_anthropic_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            out.append({
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": m.get("tool_call_id"),
                             "content": m.get("content", "")}],
            })
        elif role == "assistant" and m.get("tool_calls"):
            content = []
            if m.get("content"):
                content.append({"type": "text", "text": m["content"]})
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                content.append({"type": "tool_use", "id": tc.get("id"), "name": fn.get("name"),
                                "input": _history_arguments(fn.get("arguments"))})
            out.append({"role": "assistant", "content": content})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out

def _to_ollama_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                calls.append({"function": {"name": fn.get("name"),
                                           "arguments": _history_arguments(fn.get("arguments"))}})
            out.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": calls})
        else:
            out.append(m)
    return out

async def _iter_ollama(client: httpx.AsyncClient, url: str, headers: dict, payload: dict,
                       max_bytes: int | None = None):
    async with client.stream("POST", url, headers=headers, json=payload) as r:
        if r.is_error:
            body = await start_of_the_body(r)
            yield ("error", f"Ollama {r.status_code}: {_refusal_text(body)}")
            return
        heard_output = False
        shapes, kept_calls = _ReplyShapes("NDJSON"), _KeptCalls()
        async for line in _lines(r, max_bytes):
            if line is None:
                yield _too_long(max_bytes)
                return
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except UNREADABLE_JSON:
                continue
            if not isinstance(obj, dict):
                shapes.skip(obj, "line")
                continue
            if obj.get("error"):
                yield ("error", _failure(f"Ollama: {obj['error']}", heard_output))
                return
            message = shapes.object(obj.get("message"), "message")
            heard_output = heard_output or _carries_output(message)
            content = shapes.content(message.get("content"), "content")
            if content:
                yield ("delta", content)
            raw_calls = shapes.objects(message.get("tool_calls"), "tool call")
            if raw_calls:
                calls = []
                kept_calls.keep(line)
                kept_calls.keep_values(line)
                for i, c in enumerate(raw_calls):
                    fn = shapes.object(c.get("function"), "function")
                    name = shapes.text(fn.get("name"), "tool name")
                    if not name:
                        shapes.drop_nameless_call()
                        continue
                    args = fn.get("arguments")
                    args = kept_calls.parsed_arguments(args) if isinstance(args, str) else _finite_arguments(args)
                    calls.append({"id": shapes.identifier(c.get("id"), "tool call id") or f"ollama-{i}",
                                  "name": name, "arguments": shapes.object(args, "arguments")})
                if calls:
                    yield ("tool_calls", calls)
            if obj.get("done"):
                if obj.get("done_reason") in LENGTH_LIMIT_REASONS:
                    yield (CUT_OFF_KIND, obj["done_reason"])
                usage = _ollama_usage(obj, payload)
                if usage:
                    yield ("usage", usage)
                return

async def _iter_anthropic(client: httpx.AsyncClient, url: str, headers: dict, payload: dict,
                          max_bytes: int | None = None):
    async with client.stream("POST", url, headers=headers, json=payload) as r:
        if r.is_error:
            body = await start_of_the_body(r)
            yield ("error", f"Anthropic {r.status_code}: {_refusal_text(body)}")
            return

        event_type = None
        tool_blocks: dict[int, dict] = {}
        prompt_usage: dict = {}
        output_tokens = None
        heard_output = False
        shapes, kept_calls = _ReplyShapes("typed-event"), _KeptCalls()

        async for raw in _lines(r, max_bytes):
            if raw is None:
                yield _too_long(max_bytes)
                return
            line = raw.strip()
            if not line:
                event_type = None
                continue
            if line.startswith("event:"):
                event_type = line[len("event:"):].strip()
                continue
            if not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            try:
                obj = json.loads(data)
            except UNREADABLE_JSON:
                continue
            if not isinstance(obj, dict):
                shapes.skip(obj, "event")
                continue

            heard_output = heard_output or event_type in OUTPUT_EVENT_TYPES
            if event_type == "message_start":
                prompt_usage = shapes.object(shapes.object(obj.get("message"), "message").get("usage"), "usage")
                output_tokens = prompt_usage.get("output_tokens", output_tokens)
            elif event_type == "content_block_start":
                block = shapes.object(obj.get("content_block"), "content block")
                if block.get("type") == "tool_use":
                    call = kept_calls.new_call()
                    call["id"] = shapes.identifier(block.get("id"), "tool call id") or None
                    call["name"] = shapes.text(block.get("name"), "tool name") or None
                    kept_calls.keep(call["id"] or "", call["name"] or "")
                    tool_blocks[shapes.position(obj.get("index"), "index")] = call
            elif event_type == "content_block_delta":
                delta = shapes.object(obj.get("delta"), "delta")
                idx = shapes.position(obj.get("index"), "index")
                text = shapes.text(delta.get("text"), "text")
                if delta.get("type") == "text_delta" and text:
                    yield ("delta", text)
                elif delta.get("type") == "input_json_delta" and idx in tool_blocks:
                    kept_calls.add_arguments(tool_blocks[idx], shapes.text(delta.get("partial_json"), "arguments"))
            elif event_type == "error":
                reported = obj.get("error")
                found = reported if isinstance(reported, str) else shapes.object(reported, "error").get("message")
                message = _error_message(found or "Anthropic stream error")
                yield ("error", _failure(message, heard_output))
                return
            elif event_type == "message_delta":
                output_tokens = shapes.object(obj.get("usage"), "usage").get("output_tokens", output_tokens)
                stop_reason = shapes.object(obj.get("delta"), "delta").get("stop_reason")
                if stop_reason in LENGTH_LIMIT_REASONS:
                    yield (CUT_OFF_KIND, stop_reason)
                if stop_reason == "tool_use" and tool_blocks:
                    calls = []
                    for block in tool_blocks.values():
                        if not block["name"]:
                            shapes.drop_nameless_call()
                            continue
                        calls.append({"id": block["id"], "name": block["name"],
                                      "arguments": kept_calls.parsed_arguments(block["arguments"].getvalue())})
                    if calls:
                        yield ("tool_calls", calls)
            elif event_type == "message_stop":
                break

        usage = _anthropic_usage(prompt_usage, output_tokens)
        if usage:
            yield ("usage", usage)

def _error_message(error) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error)

def _refusal_text(body: bytes) -> str:
    text = body.decode(errors="replace").strip()
    try:
        parsed = json.loads(text)
    except UNREADABLE_JSON:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("error"):
        text = _error_message(parsed["error"])
    return text[:MAX_ERROR_CHARS] or NO_ERROR_DETAILS

def _arty_steps_in(sent) -> dict:
    told = sent if isinstance(sent, dict) else {}
    return {name: told[name] for name in ("step", "timeline") if isinstance(told.get(name), dict)}

async def _iter_openai(client: httpx.AsyncClient, url: str, headers: dict, payload: dict,
                       max_bytes: int | None = None):
    async with client.stream("POST", url, headers=headers, json=payload) as r:
        if r.is_error:
            body = await start_of_the_body(r)
            yield ("error", f"{r.status_code}: {_refusal_text(body)}")
            return

        call_acc: dict[int, dict] = {}
        finish_reason = None
        reported_usage = None
        reported_timings = None
        heard_output = False
        shapes, kept_calls = _ReplyShapes("OpenAI-style"), _KeptCalls()

        async for raw in _lines(r, max_bytes):
            if raw is None:
                yield _too_long(max_bytes)
                return
            line = raw.strip()
            if not line or not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except UNREADABLE_JSON:
                continue
            if not isinstance(obj, dict):
                shapes.skip(obj, "line")
                continue
            if obj.get("error"):
                yield ("error", _failure(_error_message(obj["error"]), heard_output))
                return
            reported_usage = obj.get("usage") or reported_usage
            reported_timings = obj.get("timings") or reported_timings
            if ARTY_STEPS_HEADER in headers and (steps := _arty_steps_in(obj.get("arty"))):
                yield (ARTY_STEPS_KIND, steps)
            choices = shapes.items(obj.get("choices"), "choice list")
            if not choices:
                continue
            choice = choices[0]
            if not isinstance(choice, dict):
                shapes.skip(choice, "choice")
                continue
            delta = shapes.object(choice.get("delta"), "delta")
            heard_output = heard_output or _carries_output(delta)
            content = shapes.content(delta.get("content"), "content")
            if content:
                yield ("delta", content)
            for tc in shapes.objects(delta.get("tool_calls"), "tool call"):
                index = shapes.position(tc.get("index"), "index")
                if index not in call_acc:
                    call_acc[index] = kept_calls.new_call()
                slot = call_acc[index]
                call_id = shapes.identifier(tc.get("id"), "tool call id")
                if call_id:
                    slot["id"] = call_id
                fn = shapes.object(tc.get("function"), "function")
                name = shapes.text(fn.get("name"), "tool name")
                if name:
                    slot["name"] = name
                kept_calls.keep(call_id, name)
                kept_calls.add_arguments(slot, shapes.arguments(fn.get("arguments"), "arguments"))
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

        if finish_reason == "tool_calls" and call_acc:
            calls = []
            for i, slot in sorted(call_acc.items()):
                if not slot["name"]:
                    shapes.drop_nameless_call()
                    continue
                calls.append({"id": slot["id"] or f"call-{i}", "name": slot["name"],
                              "arguments": kept_calls.parsed_arguments(slot["arguments"].getvalue())})
            if calls:
                yield ("tool_calls", calls)
        if finish_reason in LENGTH_LIMIT_REASONS:
            yield (CUT_OFF_KIND, finish_reason)

        usage = _openai_usage(reported_usage, reported_timings)
        if usage:
            yield ("usage", usage)

async def _iter_openai_asking_for_usage(client: httpx.AsyncClient, url: str, headers: dict, payload: dict,
                                        max_bytes: int | None = None):
    refused_the_usage_option = False
    said_anything = False
    async for kind, item in _iter_openai(client, url, headers, {**payload, STREAM_OPTIONS_FIELD: USAGE_IN_STREAM},
                                         max_bytes):
        if kind == "error" and not said_anything and STREAM_OPTIONS_FIELD in item:
            refused_the_usage_option = True
            continue
        said_anything = True
        yield kind, item
    if refused_the_usage_option:
        async for each in _iter_openai(client, url, headers, payload, max_bytes):
            yield each

_HOSTED_PARAM_NAMES = {
    "anthropic": {"temperature": "temperature", "top_p": "top_p", "top_k": "top_k"},
    "openai": {"temperature": "temperature", "top_p": "top_p", "seed": "seed", "num_predict": "max_tokens"},
}

def _hosted_params(provider: str, options: dict | None) -> dict:
    names = _HOSTED_PARAM_NAMES.get(provider, _HOSTED_PARAM_NAMES["openai"])
    return {names[key]: value for key, value in (options or {}).items() if key in names and value is not None}

def fixed_context_for(base_url: str, model: str) -> int:
    return fixed_context(model) if _detect_provider(base_url) == "ollama" else 0

def is_the_main_on_its_engine(base_url: str, model: str) -> bool:
    main = main_model()
    return bool(main) and model == main and _detect_provider(base_url) == "ollama"

def plain_reason(failure) -> str:
    if isinstance(failure, NeverReachedServer):
        return UNREACHABLE_REASON
    if isinstance(failure, BrokenOffAfterSending):
        return BROKEN_OFF_REASON
    text = str(failure).strip()
    refused = REFUSED_STATUS.match(text)
    if refused:
        text = f"the engine answered {refused.group(1)}:{text[refused.end():]}"
    text = text.removeprefix(ENGINE_PREFIX).strip()
    return text[:REASON_CHARS] or UNREACHABLE_REASON

def main_down_text(failure) -> str:
    return MainModelDown(MAIN_DOWN.format(reason=plain_reason(failure)), failure)

def is_a_model_failure(failure) -> bool:
    if isinstance(failure, (TimedOut, NeverReachedInTime)) or is_a_busy_card(failure):
        return False
    if isinstance(failure, NeverReachedServer):
        return True
    if WINDOW_OVERFLOW.search(str(failure)):
        return False
    refused = REFUSED_STATUS.match(str(failure))
    if refused:
        return int(refused.group(1)) >= SERVER_FAULT_STATUS
    return str(failure).startswith("Ollama:") or isinstance(failure, BrokenOffAfterSending)

def failure_facts(failure) -> dict:
    answered = ANSWERED_STATUS.match(str(failure))
    if answered:
        return {"kind": "refused", "status": int(answered.group(1))}
    if isinstance(failure, (TimedOut, NeverReachedInTime)):
        return {"kind": "timed_out"}
    if isinstance(failure, NeverReachedServer):
        return {"kind": "unreachable"}
    return {"kind": "broke_off" if isinstance(failure, BrokenOffAfterSending) else "failed"}

def reason_for_the_reader(error: Exception) -> str:
    is_a_member = arty_account.is_another_account(user_data.current_user_id.get())
    return plain_connection_reason(error) if is_a_member else connection_reason(error)

def failed_connection(error: Exception) -> str:
    reason = reason_for_the_reader(error)
    logger.info("a model server failed: %s: %s", type(error).__name__,
                work_scope.words_for_the_log(original_to_show(error)))
    if isinstance(error, CONNECT_TIMEOUTS):
        return NeverReachedInTime(f"{NOT_REACHED}: {reason}")
    if isinstance(error, NEVER_SENT_ERRORS):
        return NeverReachedServer(f"{NOT_REACHED}: {reason}")
    stopped = f"{STOPPED_EARLY}: {reason}"
    return TimedOut(stopped) if isinstance(error, httpx.TimeoutException) else BrokenOffAfterSending(stopped)

def announce_model_error(account_id: str | None, provider: str, model: str, facts: dict, detail: str) -> None:
    told = work_scope.words_for_the_log(detail)
    server_events.publish(server_events.MODEL_ERROR,
                          {"account_id": account_id, "provider": provider, "model": model[:MAX_MODEL_ID_CHARS],
                           **facts},
                          lambda: {"error": original_to_show(told)})

def _announce_failed_call(base_url: str, model: str, failure) -> None:
    if failure != arty_account.OWNER_ONLY and not work_scope.refusal_to_go_on():
        announce_model_error(user_data.current_user_id.get(), _detect_provider(base_url), model,
                             failure_facts(failure), str(failure))

def is_a_busy_card(failure) -> bool:
    return isinstance(failure, str) and bool(BUSY_CARD.search(failure))

async def wait_for_a_busy_card(seconds: float) -> None:
    await asyncio.sleep(seconds)

async def _stream_waiting_out_a_busy_card(base_url: str, api_key: str | None, model: str, messages: list[dict],
                                          system: str | None, options: dict | None, tools: list[dict] | None,
                                          think: bool | None, max_bytes: int | None, chat_id: str = "",
                                          arty_steps: bool = False):
    for attempt in range(BUSY_CARD_RETRIES + 1):
        heard_output = False
        busy = None
        async for kind, payload in _stream_from(base_url, api_key, model, messages, system, options, tools, think,
                                                max_bytes, chat_id, arty_steps):
            if kind == "error" and not heard_output and is_a_busy_card(payload) and attempt < BUSY_CARD_RETRIES:
                busy = payload
                break
            heard_output = heard_output or kind in OUTPUT_KINDS
            yield (kind, payload)
        if busy is None:
            return
        logger.info("%s: the card was busy (%s); asking again in %s seconds", model,
                    work_scope.words_for_the_log(busy), BUSY_CARD_WAIT_SECONDS)
        await wait_for_a_busy_card(BUSY_CARD_WAIT_SECONDS)
        if refusal := work_scope.refusal_to_go_on():
            yield ("error", OwnSentence(refusal))
            return

@model_activity.noted
async def stream_chat_once(base_url: str, api_key: str | None, model: str, messages: list[dict],
                           system: str | None, options: dict | None, tools: list[dict] | None = None,
                           think: bool | None = None, max_bytes: int | None = None, chat_id: str = "",
                           arty_steps: bool = False):
    messages = without_length_limit_notes(messages)
    is_the_main = is_the_main_on_its_engine(base_url, model)
    heard_output = False
    async for kind, payload in _stream_waiting_out_a_busy_card(base_url, api_key, model, messages, system, options,
                                                               tools, think, max_bytes, chat_id, arty_steps):
        if kind == "error":
            _announce_failed_call(base_url, model, payload)
        if kind == "error" and is_the_main and not heard_output and is_a_model_failure(payload):
            logger.warning("%s failed before writing anything (%s); no other model answers in its place", model,
                           work_scope.words_for_the_log(original_to_show(payload)))
            yield (kind, main_down_text(payload))
            return
        heard_output = heard_output or kind in OUTPUT_KINDS
        yield (kind, payload)

async def _stream_from(base_url: str, api_key: str | None, model: str, messages: list[dict],
                       system: str | None, options: dict | None, tools: list[dict] | None = None,
                       think: bool | None = None, max_bytes: int | None = None, chat_id: str = "",
                       arty_steps: bool = False, addresses: tuple[str, ...] = ()):
    if arty_account.is_refused(base_url, model):
        logger.info("%s: refused an Arty request from an account that isn't an active admin", model)
        yield ("error", arty_account.OWNER_ONLY)
        return
    provider = _detect_provider(base_url)
    url = build_chat_url(base_url)
    headers = {**build_headers(api_key, base_url), **arty_account.account_headers(base_url, model),
               "Accept-Encoding": IDENTITY_ENCODING}
    if chat_id:
        headers = {**headers, ARTY_CHAT_ID_HEADER: chat_id}
    if arty_steps:
        headers = {**headers, ARTY_STEPS_HEADER: "1"}
    tools_param = build_tools_param(tools or [], base_url)

    async with client_for(addresses, timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        try:
            if provider == "ollama":
                payload = for_runner({
                    "model": model, "stream": True, "keep_alive": -1,
                    "messages": _to_ollama_messages(_build_messages(messages, system)),
                    **({"options": options} if options else {}),
                    **({"tools": tools_param} if tools_param else {}),
                    **({"think": think} if think is not None else {"think": False} if thinks_by_default(model) else {}),
                })
                async for item in _iter_ollama(client, url, headers, payload, max_bytes):
                    yield item
            elif provider == "anthropic":
                payload = {
                    "model": model, "stream": True,
                    "max_tokens": (options or {}).get("num_predict") or (options or {}).get("max_tokens", 4096),
                    "messages": _to_anthropic_messages(messages),
                    **_hosted_params("anthropic", options),
                    **({"system": system} if system else {}),
                    **({"tools": tools_param} if tools_param else {}),
                }
                async for item in _iter_anthropic(client, url, headers, payload, max_bytes):
                    yield item
            else:
                payload = {
                    "model": model, "stream": True,
                    "messages": _build_messages(messages, system),
                    **_hosted_params("openai", options),
                    **({"tools": tools_param} if tools_param else {}),
                }
                async for item in _iter_openai_asking_for_usage(client, url, headers, payload, max_bytes):
                    yield item
        except ReplyTooLarge:
            yield _too_long(max_bytes)
        except CutToolCall:
            yield ("error", CUT_CALL)
        except NothingArrived:
            yield ("error", NOTHING_SENT)
        except CALL_ERRORS as e:
            yield ("error", failed_connection(e))

async def stream_chat(base_url: str, api_key: str | None, model: str, messages: list[dict],
                       system: str | None, options: dict | None, chat_id: str = "", arty_steps: bool = False):
    wrote_an_answer = False
    steps_argument = {"arty_steps": True} if arty_steps else {}
    async for kind, payload in stream_chat_once(base_url, api_key, model, messages, system, options, chat_id=chat_id,
                                                **steps_argument):
        if kind == "delta":
            wrote_an_answer = wrote_an_answer or bool(payload.strip())
            yield _sse_line({"delta": payload})
        elif kind == "usage":
            yield _sse_line({"usage": payload})
        elif kind == ARTY_STEPS_KIND:
            yield _sse_line({ARTY_STEPS_KIND: payload})
        elif kind == CUT_OFF_KIND:
            for event in cut_off_events(payload, wrote_an_answer):
                yield _sse_line(event)
        elif kind == "error":
            yield _sse_line(answer_failed(payload, model).event())
            return
    yield _sse_line({"done": True})


def cut_off_note(wrote_an_answer: bool) -> str:
    return CUT_OFF_NOTE if wrote_an_answer else THINKING_ONLY_NOTE


def cut_off_events(reason: str, wrote_an_answer: bool) -> list[dict]:
    return [{"delta": cut_off_note(wrote_an_answer)}, {CUT_OFF_KIND: reason}]


def without_length_limit_note(text: str) -> str:
    kept = text.rstrip()
    if kept.strip() in (THINKING_ONLY_NOTE, CUT_OFF_NOTE.strip()):
        return ""
    return kept[:-len(CUT_OFF_NOTE)] if kept.endswith(CUT_OFF_NOTE) else text


def without_length_limit_notes(messages: list[dict]) -> list[dict]:
    return [{**message, "content": without_length_limit_note(message["content"])}
            if message.get("role") == "assistant" and isinstance(message.get("content"), str) else message
            for message in messages]
