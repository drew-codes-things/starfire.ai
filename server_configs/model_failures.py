from __future__ import annotations

import asyncio
import json
import logging
import re

import httpx

import arty_account
import user_data
import work_scope
from config import config
from connection_words import UNBUILDABLE_REQUEST
from error_scrubbing import original_to_show

logger = logging.getLogger(__name__)

ERROR = "error"
DETAIL = "error_detail"
DETAIL_MARK = json.dumps(DETAIL).encode()
EVENT_START, EVENT_END = b"data: ", b"\n\n"
NO_DETAIL = "the model stopped with an error that gave no detail"
MAX_NAME_CHARS = 120

MEMORY = "memory"
UNREACHABLE = "unreachable"
NOT_INSTALLED = "not_installed"
KEY_REFUSED = "key_refused"
TOO_MANY = "too_many"
TOO_SLOW = "too_slow"
TOO_LONG = "too_long"
SAID_NOTHING = "said_nothing"
UNKNOWN = "unknown"

ANSWER_SENTENCES = {
    MEMORY: "The model {model} needs more memory than is free right now, so pick a smaller model or try again later.",
    UNREACHABLE: "The server that runs {model} can't be reached, so pick another model or try again in a few minutes.",
    NOT_INSTALLED: "The model {model} is not installed on its server, so pick another model or ask an administrator to install it.",
    KEY_REFUSED: "The server that runs {model} did not accept starfire's sign-in or key, "
                 "so pick another model or ask an administrator to check it.",
    TOO_MANY: "The model {model} is getting too many requests right now, so wait a moment and try again.",
    TOO_SLOW: "The model {model} took too long to answer, so try again or pick a faster model.",
    TOO_LONG: "This chat is too long for {model}, so start a new chat or pick a model that can read more.",
    SAID_NOTHING: "The model {model} sent nothing back, so try again or pick another model.",
    UNKNOWN: "Something went wrong while {model} was answering, so try again in a moment or pick another model.",
}
MAIN_MODEL_FAILED = ("The main model couldn't answer just now. Try again in a moment, "
                     "or pick a different model in the model list.")
MAKING_SENTENCES = {
    MEMORY: "{service} needs more memory than is free right now, so no {thing} was made. Try again later.",
    UNREACHABLE: "{service} can't be reached, so no {thing} was made. Try again in a few minutes.",
    NOT_INSTALLED: "{service} does not have the model it needs, so no {thing} was made. Ask an administrator to install it.",
    KEY_REFUSED: "{service} did not accept starfire's sign-in or key, so no {thing} was made. "
                 "Ask an administrator to check it.",
    TOO_MANY: "{service} is getting too many requests right now, so no {thing} was made. Wait a moment and try again.",
    TOO_SLOW: "{service} took too long, so no {thing} was made. Try again in a moment.",
    UNKNOWN: "Something went wrong in {service}, so no {thing} was made. Try again in a moment or change your request.",
}

ANSWERED_STATUS = re.compile(r"^(?:Ollama |Anthropic )?(\d{3}): ")
MEMORY_PHRASES = re.compile(r"requires more system memory|out of memory|not enough memory|no room on the GPU for", re.I)
TOO_LONG_PHRASES = re.compile(
    r"context[_ ]length[_ ]exceeded|maximum context length|exceed_context_size|longer than the context|prompt is too long"
    r"|exceeds? (?:the )?(?:available |maximum |model's )?context (?:size|window|length)", re.I)
NOT_INSTALLED_PHRASES = re.compile(r"\bmodel ['\"`][^'\"`]{1,300}['\"`] (?:is )?(?:not found|not installed|does not exist)"
                                   r"|try pulling it first", re.I)
BARE_NOT_INSTALLED = re.compile(r"\bmodel (?:is )?not (?:found|installed)\b", re.I)
KEY_PHRASES = re.compile(r"(?:invalid|incorrect|wrong|missing|bad) (?:x-)?api[- _]key|api[- _]key (?:is )?(?:invalid|not valid)"
                         r"|your api key does not have permission", re.I)
TOO_MANY_PHRASES = re.compile(r"too many requests|rate[- _]limit", re.I)
UNPAID_PHRASES = re.compile(r"quota|billing|credit|payment", re.I)
TIMED_OUT_PHRASES = re.compile(r"^(?:ComfyUI generation|piper) timed out after \d", re.I)

NOT_FOUND = 404
ASKED_TOO_OFTEN = 429
NO_SIGN_IN = 401
OUT_OF_TIME = (408, 504)
CONNECT_TIMEOUTS = (httpx.ConnectTimeout, httpx.PoolTimeout)
NEVER_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError,
                     httpx.UnsupportedProtocol, httpx.LocalProtocolError, *UNBUILDABLE_REQUEST)


class BrokenOffAfterSending(str):
    pass


class NeverReachedServer(str):
    pass


class TimedOut(BrokenOffAfterSending):
    pass


class NeverReachedInTime(NeverReachedServer):
    pass


class SentNothing(str):
    pass


class OwnSentence(str):
    pass


class MainModelDown(str):

    def __new__(cls, text: str, cause: str):
        made = super().__new__(cls, text)
        made.cause = cause
        return made


class FailedMaking(str):

    def __new__(cls, sentence: str, original: str):
        made = super().__new__(cls, f"error: {sentence}")
        made.sentence, made.original = sentence, original
        return made


class ModelFailed(RuntimeError):

    def __init__(self, sentence: str, detail: str = ""):
        super().__init__(sentence)
        self.detail = detail

    def event(self) -> dict:
        return {ERROR: str(self), **({DETAIL: self.detail} if self.detail else {})}


def _kind_of_text(text: str, status: int | None) -> str:
    if MEMORY_PHRASES.search(text):
        return MEMORY
    if TOO_LONG_PHRASES.search(text):
        return TOO_LONG
    if status == NO_SIGN_IN or KEY_PHRASES.search(text):
        return KEY_REFUSED
    if NOT_INSTALLED_PHRASES.search(text) or (status == NOT_FOUND and BARE_NOT_INSTALLED.search(text)):
        return NOT_INSTALLED
    if (status == ASKED_TOO_OFTEN or TOO_MANY_PHRASES.search(text)) and not UNPAID_PHRASES.search(text):
        return TOO_MANY
    return TOO_SLOW if status in OUT_OF_TIME or TIMED_OUT_PHRASES.search(text) else UNKNOWN


def kind_of(failure: str) -> str:
    if isinstance(failure, TimedOut):
        return TOO_SLOW
    if isinstance(failure, NeverReachedServer):
        return UNREACHABLE
    if isinstance(failure, SentNothing):
        return SAID_NOTHING
    answered = ANSWERED_STATUS.match(failure)
    return _kind_of_text(failure, int(answered.group(1)) if answered else None)


def kind_of_error(error: Exception) -> str:
    cause = error if isinstance(error, httpx.HTTPError) else error.__cause__
    if isinstance(cause, NEVER_SENT_ERRORS):
        return UNREACHABLE
    if isinstance(cause, (httpx.TimeoutException, asyncio.TimeoutError)):
        return TOO_SLOW
    status = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else getattr(error, "status", None)
    return _kind_of_text(str(error), status)


def _shown_name(model: str) -> str:
    return (config.labels().get(model) or model)[:MAX_NAME_CHARS]


def _sentence(failure: str, model: str) -> str:
    cause = failure.cause if isinstance(failure, MainModelDown) else failure
    kind = kind_of(cause)
    if kind == UNKNOWN and isinstance(failure, MainModelDown):
        return MAIN_MODEL_FAILED
    return ANSWER_SENTENCES[kind].format(model=_shown_name(model))


def _may_read_originals(user_id: str | None) -> bool:
    return bool(user_id) and not arty_account.is_another_account(user_id)


def told_and_logged(who: str, original: str) -> str:
    scrubbed = original_to_show(original)
    logger.warning("%s failed: %s", who, work_scope.words_for_the_log(scrubbed))
    return scrubbed if _may_read_originals(user_data.current_user_id.get()) else ""


def _is_our_own(failure: str) -> bool:
    return isinstance(failure, OwnSentence) or failure in (arty_account.OWNER_ONLY, work_scope.refusal_to_go_on())


def answer_failed(failure: str, model: str) -> ModelFailed:
    if failure and _is_our_own(failure):
        return ModelFailed(str(failure))
    original = failure.cause if isinstance(failure, MainModelDown) else failure
    return ModelFailed(_sentence(failure, model), told_and_logged(model, str(original) or NO_DETAIL))


def making_failed(error: Exception, service: str, thing: str) -> FailedMaking:
    sentence = MAKING_SENTENCES.get(kind_of_error(error), MAKING_SENTENCES[UNKNOWN]).format(service=service, thing=thing)
    sentence = sentence[0].upper() + sentence[1:]
    return FailedMaking(sentence, told_and_logged(service, str(error)))


def facts_of_a_failed_tool(result: str) -> dict:
    if not isinstance(result, FailedMaking):
        return {}
    return {"failure": result.sentence, **({DETAIL: result.original} if result.original else {})}


def _without_details(value):
    if isinstance(value, dict):
        return {name: _without_details(part) for name, part in value.items() if name != DETAIL}
    return [_without_details(part) for part in value] if isinstance(value, list) else value


def _event_without_details(event: bytes) -> bytes:
    if DETAIL_MARK not in event:
        return event
    return EVENT_START + json.dumps(_without_details(json.loads(event.removeprefix(EVENT_START)))).encode()


def as_the_reader_may_see(chunk: bytes, user_id: str | None) -> bytes:
    if DETAIL_MARK not in chunk or _may_read_originals(user_id):
        return chunk
    return EVENT_END.join(map(_event_without_details, chunk.split(EVENT_END)))
