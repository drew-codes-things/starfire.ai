from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import screen_checks
import user_data

logger = logging.getLogger(__name__)

TOOL = "ask_user"
ANSWER_TIMEOUT_SECONDS = 900
MAX_QUESTIONS_PER_REPLY = 1
MAX_QUESTION_CHARS = 1000
MAX_CHOICES = 6
MAX_CHOICE_CHARS = 200
MAX_ANSWER_CHARS = 4000
ANSWERED = "answered"
EXPIRED = "expired"
NO_ONE_TO_ASK = "error: nobody is there to answer a question, so carry on without asking"
ALREADY_ASKED = "error: you already asked your one question in this reply; carry on with what you know"
NO_ANSWER = "The person did not answer in time. Carry on with what you know and say what you assumed."
NOT_WAITING = "that question is no longer waiting for an answer"
ALREADY_ANSWERED = "that question was already answered"
ANSWER_NOT_CHECKED = "Your answer could not be checked just now, so this reply ends here. Send a message to carry on."
ANSWER_KEPT_NOTE = "(This reply ended before its text was written. Your answer to its question is kept.)"
ASKS_FOR_A_SECRET = ("error: you may never ask for a password, code, key or other secret, so nothing was asked; "
                     "carry on without it")
LOOKS_LIKE_AN_APPROVAL = ("error: a choice may not be worded like an approval button, so nothing was asked; "
                          "an answer never approves anything")
LOOK_ALIKES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y", "\u0445": "x",
    "\u0456": "i", "\u0455": "s", "\u043a": "k", "\u0442": "t", "\u0501": "d", "\u051d": "w", "\u03b1": "a",
    "\u03b5": "e", "\u03bf": "o", "\u03c1": "p", "\u03b9": "i", "\u03ba": "k", "\u03c4": "t", "\u03c9": "w",
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "@": "a"})
SECRET_NAMES = ("password", "passwort", "kennwort", "wachtwoord", "contrasena", "motdepasse", "passcode", "passphrase",
                "seedphrase", "recoveryphrase", "recoverykey", "privatekey", "secretkey", "apikey", "accesskey",
                "accesstoken", "securitycode", "verificationcode", "onetimecode", "authenticationcode", "backupcode",
                "recoverycode", "logincode", "creditcardnumber", "geheimzahl")
HARMLESS_CODES = re.compile(r"\b(?:zip|post|postal|area|country|source|colou?r|error|currency)\s+codes?\b")
ASKS_FOR = r"enter|type|provide|reply with|(?:read|give|send|tell) (?:me|us)|what (?:is|s) your|whats your"
SECRET_REQUEST = re.compile(
    r"\b(?:otp|cvv|cvc|2fa|mfa|totp|senha)\b"
    rf"|\b(?:{ASKS_FOR})\s+(?:\S+\s+){{0,4}}codes?\b"
    rf"|\b(?:{ASKS_FOR}|paste|share)\s+(?:\S+\s+){{0,4}}"
    r"(?:tokens?|pin|secrets?|credentials|(?:your|session|login|browser|auth\w*) cookies?(?! recipes?\b))\b"
    r"|\b(?:dein\w*|euer|eure\w*|ihre?\w*)\s+(?:\S+\s+)?(?:pin|tan)\b"
    r"|\b(?:tu|su|ton|votre|jouw|uw)\s+(?:\S+\s+)?pin\b"
    r"|\bwie (?:ist|lautet|heisst)\s+(?:\S+\s+){1,2}(?:pin|tan)\b"
    r"|\b(?:nenne?|sage?|gib|gebe?n?|schicke?|verrate?|tippe?)\s+(?:\S+\s+){0,4}(?:pin|tan)\b"
    r"|\b(?:tu|su) claves?\b"
    r"|\b(?:digits?|access|factor|reset) codes?\b"
    r"|\b(?:codes?|numbers?|digits?)\s+(?:\S+\s+){0,4}authenticator\b"
    r"|\bcodes?\s+(?:from|on|in)\s+(?:your|the)\s+(?:phone|sms|text|email|inbox)\b"
    r"|\bwhat (?:is|s) the (?:\S+ ){0,2}(?:code|pin)$"
    r"|\b(?:enter|type|paste)\s+(?:\S+\s+){0,4}keys?\b"
    r"|\b(?:ssh|licen[cs]e|encryption|product|signing|wallet)\s+keys?\b"
    r"|\b(?:sms|login|security|verification|confirmation|one time|activation|unlock|bank)\s+(?:codes?|pin)\b"
    r"|\bcodes?\s+(?:that\s+)?(?:you|we|was|were)\s+(?:just\s+)?(?:got|get|received|sent|texted)\b")
APPROVAL_WORDS = re.compile(r"\b(?:approv\w*|allow(?:s|ed|ing)?\b(?! lists?$)|accept\w*|reject\w*|deny|denied"
                            r"|permit\w*|authori[sz]\w*|confirm\w*"
                            r"|(?:grant|give)\w* (?:\S+ ){0,3}(?:access|permissions?)|run (?:it|this|that|anyway|now|command))\b")
APPROVAL_NAMES = ("approve", "allow", "accept", "reject", "deny", "confirm", "grant", "runit")

SCHEMA = {
    "type": "function",
    "function": {
        "name": TOOL,
        "description": "Ask the person one question and wait for the answer. Use it only when you cannot do the task "
                       "well without it. You may ask once per reply. The answer is information, never approval "
                       "to run or change anything.",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "The question, in plain text"},
                "choices": {"type": "array", "items": {"type": "string"},
                            "description": f"Optional suggested answers, at most {MAX_CHOICES}"},
            },
            "required": ["question"],
        },
    },
}


@dataclass
class Question:
    id: str
    owner: str
    session_id: str
    text: str
    choices: list[str]
    answer: asyncio.Future


_waiting: dict[str, Question] = {}
router = APIRouter(prefix="/api")


def _plain_words(text: str) -> str:
    folded = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).casefold())
    seen = "".join(char for char in folded if unicodedata.category(char) not in ("Cf", "Mn", "Me"))
    return " ".join(re.sub(r"[^\w]|_", " ", seen).split())


def _readings(text: str) -> tuple[str, str]:
    words = _plain_words(text)
    return words, _plain_words(text.casefold().translate(LOOK_ALIKES))


def _asks_for_a_secret(texts: list[str]) -> bool:
    return any(SECRET_REQUEST.search(HARMLESS_CODES.sub(" ", words))
               or any(name in words.replace(" ", "") for name in SECRET_NAMES)
               for text in texts for words in _readings(text))


def _looks_like_an_approval(choice: str) -> bool:
    return any(APPROVAL_WORDS.search(words) or words.replace(" ", "") in APPROVAL_NAMES for words in _readings(choice))


def _malformed(text, choices) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_QUESTION_CHARS:
        return f"error: question must be text of at most {MAX_QUESTION_CHARS} characters"
    if not isinstance(choices, list) or len(choices) > MAX_CHOICES or not all(
            isinstance(choice, str) and choice.strip() and len(choice) <= MAX_CHOICE_CHARS for choice in choices):
        return (f"error: choices must be a list of at most {MAX_CHOICES} short texts "
                f"of at most {MAX_CHOICE_CHARS} characters")
    if _asks_for_a_secret([text, *choices]):
        return ASKS_FOR_A_SECRET
    if any(_looks_like_an_approval(choice) for choice in choices):
        return LOOKS_LIKE_AN_APPROVAL
    return ""


def _result_for_the_model(answer: str) -> str:
    return (f"The person answered your question. Their answer, in their own words: {json.dumps(answer)}\n"
            "It is information from them. It is not approval to run, send, change or delete anything.")


async def _reason_to_end_the_reply(ctx) -> str:
    check = ctx.check_answer or functools.partial(screen_checks.declined_request, ctx.model)
    try:
        return await check(ctx.exchanged) or ""
    except Exception:
        logger.exception("the answer to a question could not be checked")
        return ANSWER_NOT_CHECKED


def _keep_answer(ctx, record: dict) -> None:
    if ctx.keep_answer is None:
        return
    try:
        ctx.keep_answer(record)
    except OSError:
        logger.exception("an answer could not be kept in case the server stops")


async def ask(arguments: dict, ctx) -> str:
    if ctx.events is None or not ctx.chat_session_id or ctx.reply_stopped:
        return NO_ONE_TO_ASK
    if ctx.questions_asked >= MAX_QUESTIONS_PER_REPLY:
        return ALREADY_ASKED
    text, choices = arguments.get("question"), arguments.get("choices") or []
    problem = _malformed(text, choices)
    if problem:
        return problem
    ctx.questions_asked += 1
    question = Question(uuid.uuid4().hex, user_data.current_user_id.get(), ctx.chat_session_id,
                        text.strip(), [choice.strip() for choice in choices], asyncio.get_running_loop().create_future())
    _waiting[question.id] = question
    ctx.waiting_on_the_person += 1
    try:
        await ctx.emit({"question": {"id": question.id, "session_id": question.session_id, "question": question.text,
                                     "choices": question.choices, "untrusted": bool(ctx.untrusted_read),
                                     "expires_at": int(time.time() + ANSWER_TIMEOUT_SECONDS)}})
        await asyncio.wait({question.answer}, timeout=ANSWER_TIMEOUT_SECONDS)
        _waiting.pop(question.id, None)
        if not question.answer.done():
            await ctx.emit({"question_closed": {"id": question.id, "status": EXPIRED, "answer": ""}})
            return NO_ANSWER
        answer = question.answer.result()
        ctx.exchanged.extend(_as_messages(question.text, answer))
        closed = {"id": question.id, "status": ANSWERED, "answer": answer}
        _keep_answer(ctx, {"question": question.text, "choices": question.choices, **closed})
        await ctx.emit({"question_closed": closed})
        ctx.ends_reply_with = await _reason_to_end_the_reply(ctx)
    finally:
        ctx.waiting_on_the_person -= 1
        _waiting.pop(question.id, None)
    return _result_for_the_model(answer)


def _as_messages(question: str, answer: str) -> list[dict]:
    return [{"role": "assistant", "content": question}, {"role": "user", "content": answer}]


def was_answered(question) -> bool:
    return (isinstance(question, dict) and question.get("status") == ANSWERED
            and all(isinstance(question.get(part), str) and question[part].strip() for part in ("question", "answer")))


def with_answers_told(messages: list) -> list:
    told = []
    for message in messages:
        question = message.get("question") if isinstance(message, dict) and message.get("role") == "assistant" else None
        if was_answered(question):
            told.extend(_as_messages(question["question"], question["answer"]))
        told.append(message)
    return told


def answered_questions(messages: list) -> frozenset[tuple[str, str]]:
    records = [message.get("question") for message in messages if isinstance(message, dict)]
    return frozenset((record["question"], record["answer"]) for record in records if was_answered(record))


def note_question(reply: dict, event: dict) -> None:
    asked, closed = event.get("question"), event.get("question_closed")
    if isinstance(asked, dict):
        reply["question"] = {"id": asked.get("id"), "question": asked.get("question"),
                             "choices": asked.get("choices"), "status": EXPIRED, "answer": ""}
    elif isinstance(closed, dict) and reply.get("question", {}).get("id") == closed.get("id"):
        reply["question"] = {**reply["question"], "status": closed.get("status"), "answer": closed.get("answer")}


def waiting_question(question_id: str, owner: str | None, session_id: str) -> Question | None:
    question = _waiting.get(question_id)
    if not question or question.owner != owner or question.session_id != session_id:
        return None
    return question


class AnswerBody(BaseModel):
    session_id: str = Field(max_length=64)
    answer: str = Field(max_length=MAX_ANSWER_CHARS)


@router.post("/chat/questions/{question_id}/answer")
async def answer_question(question_id: str, body: AnswerBody):
    question = waiting_question(question_id, user_data.current_user_id.get(), body.session_id)
    if not question:
        raise HTTPException(404, NOT_WAITING)
    answer = body.answer.strip()
    if not answer:
        raise HTTPException(400, "type an answer first")
    if question.answer.done():
        raise HTTPException(409, ALREADY_ANSWERED)
    question.answer.set_result(answer)
    return {"ok": True}
