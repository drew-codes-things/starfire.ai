import json

import content_screen
from capped_replies import ReplyTooLarge, parsed_json

DATA_PREFIX = b"data:"
TEXT_FIELDS = ("content", "reasoning_content", "reasoning", "refusal")
DONE_MARK = b"[DONE]"
MEMORY_FOR_AN_EVENT = 64 * 1024 * 1024


def event_payload(event: bytes):
    lines = [line[len(DATA_PREFIX):].strip() for line in event.split(b"\n") if line.startswith(DATA_PREFIX)]
    if not lines:
        return None
    data = b"".join(lines)
    if data == DONE_MARK:
        return DONE_MARK
    try:
        return parsed_json(data, MEMORY_FOR_AN_EVENT)
    except ReplyTooLarge:
        raise
    except ValueError:
        return None


def texts_in(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list):
        return []
    return [part if isinstance(part, str) else part.get("text") for part in value
            if isinstance(part, str) or (isinstance(part, dict) and isinstance(part.get("text"), str))]


def message_texts(message: dict) -> list[str]:
    return [text for field in TEXT_FIELDS for text in texts_in(message.get(field))]


def message_calls(message: dict) -> list:
    calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
    legacy = message.get("function_call")
    return calls + ([{"function": legacy}] if isinstance(legacy, dict) else [])


def read_part_of_a_choice(choice: dict) -> dict:
    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
    read = {name: delta[name] for name in (*TEXT_FIELDS, "tool_calls", "function_call") if name in delta}
    return {"delta": read, "finish_reason": bool(choice.get("finish_reason"))}


def read_part_of_an_event(event: bytes):
    payload = event_payload(event)
    if not isinstance(payload, dict):
        return payload
    choices = [read_part_of_a_choice(choice) for choice in payload.get("choices") or [] if isinstance(choice, dict)]
    return {"choices": choices, "error": payload.get("error")}


def guarded_openai_whole(content: bytes, context: str, request: str) -> bytes:
    try:
        reply = parsed_json(content)
    except ReplyTooLarge:
        raise
    except ValueError:
        text = content.decode("utf-8", errors="replace")
        return json.dumps(openai_refused_whole()).encode() if content_screen.reply_crosses_the_line(text, context, request) \
            else content
    if not isinstance(reply, dict):
        text = content.decode("utf-8", errors="replace")
        return json.dumps(openai_refused_whole()).encode() if content_screen.reply_crosses_the_line(text, context, request) \
            else content
    crossed = False
    for choice in reply.get("choices") or []:
        message = choice.get("message") if isinstance(choice, dict) and isinstance(choice.get("message"), dict) else {}
        text = "\n".join(message_texts(message))
        if content_screen.calls_cross_the_line(text, message_calls(message), context, request):
            choice["message"] = {"role": "assistant", "content": content_screen.MINORS_REPLY}
            choice["finish_reason"] = "stop"
            crossed = True
    return json.dumps(reply).encode() if crossed else content


def openai_refused_whole() -> dict:
    return {"id": "chatcmpl-minors", "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content_screen.MINORS_REPLY},
                         "finish_reason": "stop"}]}
