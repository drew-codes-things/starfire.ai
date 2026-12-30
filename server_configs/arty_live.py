import re
import time

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, Field, StrictBool, StrictStr

import user_data
from arty_devices import API_SUFFIX, ask_brain, require_admin
from config import config
from plugin_turn import PluginRun
from withheld_messages import MarkedChat

router = APIRouter(prefix="/api/arty-live")
wait_router = APIRouter(prefix="/api/arty-wait")

HELD_PATH = f"{API_SUFFIX}/held"
LATER_PATH = f"{API_SUFFIX}/later"
RATINGS_PATH = f"{API_SUFFIX}/ratings"
WAIT_PATH = f"{API_SUFFIX}/wait"
ONLY_ADMINS_HELD = "see or stop what Arty is holding"
ONLY_ADMINS_LATER = "see Arty's answers for later"
ONLY_ADMINS_RATINGS = "rate Arty's replies"
HELD_STATES = frozenset({"waiting", "counting", "running", "done", "failed", "cancelled"})
HELD_KINDS = frozenset({"send", "delete"})
LATER_STATES = frozenset({"waiting", "answering", "done", "failed", "cancelled", "expired"})
RATING_VALUES = frozenset({"up", "down"})
MAX_REPLY_CHARS = 100_000
MAX_NOTE_CHARS = 500
MAX_SHOWN_CHARS = 20_000
PRIVATE_CHAT_REFUSAL = "Arty keeps no ratings from private chats."
WITHHELD_REFUSAL = "A plugin stopped that message, so Arty is not told about it."
HELD_PASSED_ON = frozenset({404, 409})
LATER_PASSED_ON = frozenset({403, 404, 409})
RATING_PASSED_ON = frozenset({403, 404})
CHAT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
HELD_GONE = "That one is already gone."
LATER_GONE = "That question is already gone."
LIST_UNAVAILABLE = "Arty has nothing to show right now."
RATING_ALREADY_GONE = "That rating is already gone."
RATING_GONE = "Arty can't find that reply in its history."
WAIT_CACHE_SECONDS = 5.0
NOT_BUSY = {"busy": False, "delayed": False, "reason": "", "estimate": "", "estimate_seconds": None, "free_at": None}
wait_cache: dict = {"at": None, "answer": NOT_BUSY}
HELD_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
HELD_ID = Path(pattern=HELD_ID_PATTERN.pattern)


class RatingBody(BaseModel):
    reply: StrictStr = Field(min_length=1, max_length=MAX_REPLY_CHARS)
    rating: StrictStr
    message: StrictStr = Field("", max_length=MAX_REPLY_CHARS)
    note: StrictStr = Field("", max_length=MAX_NOTE_CHARS)
    private: StrictBool = False
    session_id: StrictStr = ""


def chat_id_for(session_id: str) -> str:
    return session_id if CHAT_ID_PATTERN.fullmatch(session_id or "") else ""


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def text_of(value, limit: int = MAX_SHOWN_CHARS) -> str:
    return value[:limit] if isinstance(value, str) else ""


def number_or_none(value):
    return value if is_number(value) else None


def shown_wait(answer: dict) -> dict:
    if not isinstance(answer, dict):
        return dict(NOT_BUSY)
    return {"busy": answer.get("busy") is True, "delayed": answer.get("delayed") is True,
            "reason": text_of(answer.get("reason"), 40), "estimate": text_of(answer.get("estimate"), 80),
            "estimate_seconds": number_or_none(answer.get("estimate_seconds")),
            "free_at": number_or_none(answer.get("free_at"))}


def shown_held_item(item) -> dict | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not HELD_ID_PATTERN.fullmatch(item["id"]):
        return None
    state, kind = item.get("state"), item.get("kind")
    return {"id": item["id"], "tool": text_of(item.get("tool"), 80), "kind": kind if kind in HELD_KINDS else "send",
            "summary": text_of(item.get("summary"), 400), "state": state if state in HELD_STATES else "done",
            "seconds_left": number_or_none(item.get("seconds_left"))}


def shown_held(answer: dict) -> dict:
    items = answer.get("held") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return {"held": []}
    return {"held": [shown for shown in map(shown_held_item, items) if shown is not None]}


def shown_later_item(item) -> dict | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), int) or isinstance(item.get("id"), bool):
        return None
    status = item.get("status")
    return {"id": item["id"], "message": text_of(item.get("message")), "status": status if status in LATER_STATES else "failed",
            "answer": text_of(item.get("answer")) or None, "created": number_or_none(item.get("created")),
            "finished": number_or_none(item.get("finished"))}


def shown_later(answer: dict) -> dict:
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return {"items": [], "waiting": 0}
    waiting = answer.get("waiting")
    return {"items": [shown for shown in map(shown_later_item, items) if shown is not None],
            "waiting": waiting if isinstance(waiting, int) and not isinstance(waiting, bool) else 0}


def shown_rating(answer: dict) -> dict:
    identifier = answer.get("id") if isinstance(answer, dict) else None
    if not isinstance(identifier, int) or isinstance(identifier, bool):
        raise HTTPException(502, "Arty sent a rating starfire doesn't understand.")
    return {"id": identifier, "rating": answer.get("rating") if answer.get("rating") in RATING_VALUES else ""}


def cached_wait() -> dict | None:
    at = wait_cache["at"]
    return wait_cache["answer"] if at is not None and time.monotonic() - at < WAIT_CACHE_SECONDS else None


async def ask_saying(gone: str, *arguments, **keywords) -> dict:
    try:
        return await ask_brain(*arguments, **keywords)
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(404, gone) from error
        raise


@wait_router.get("")
async def read_wait():
    cached = cached_wait()
    if cached is not None:
        return cached
    try:
        shown = shown_wait(await ask_brain("GET", WAIT_PATH))
    except HTTPException:
        shown = dict(NOT_BUSY)
    wait_cache.update(at=time.monotonic(), answer=shown)
    return shown


@router.get("/held")
async def read_held(request: Request):
    require_admin(request, ONLY_ADMINS_HELD)
    return shown_held(await ask_saying(LIST_UNAVAILABLE, "GET", HELD_PATH, passed_on=HELD_PASSED_ON, without_message=LIST_UNAVAILABLE))


@router.post("/held/{held_id}/undo")
async def undo_held(request: Request, held_id: str = HELD_ID):
    require_admin(request, ONLY_ADMINS_HELD)
    answer = await ask_saying(HELD_GONE, "POST", f"{HELD_PATH}/{held_id}/undo", passed_on=HELD_PASSED_ON,
                              without_message=HELD_GONE)
    undone = answer.get("undone") if isinstance(answer, dict) else None
    return {"undone": [shown for shown in map(shown_held_item, undone) if shown is not None]
            if isinstance(undone, list) else []}


@router.get("/later")
async def read_later(request: Request):
    require_admin(request, ONLY_ADMINS_LATER)
    return shown_later(await ask_saying(LIST_UNAVAILABLE, "GET", LATER_PATH, passed_on=LATER_PASSED_ON,
                                        without_message=LIST_UNAVAILABLE))


@router.delete("/later/{item_id}")
async def cancel_later(request: Request, item_id: int = Path(ge=1)):
    require_admin(request, ONLY_ADMINS_LATER)
    await ask_saying(LATER_GONE, "DELETE", f"{LATER_PATH}/{item_id}", passed_on=LATER_PASSED_ON,
                     without_message=LATER_GONE)
    return {"ok": True}


def _tells_a_marked_message(body: RatingBody) -> bool:
    stores = user_data.stores_for_current_user()
    rated_chat = stores.chat_sessions.get(body.session_id)
    return any(MarkedChat(stores.withheld, chat.id).holds_back([body.message, body.note, body.reply], chat.messages)
               for chat in ([rated_chat] if rated_chat else stores.chat_sessions.all()))


@router.post("/ratings")
async def rate_reply(request: Request, body: RatingBody):
    require_admin(request, ONLY_ADMINS_RATINGS)
    if body.private:
        raise HTTPException(403, PRIVATE_CHAT_REFUSAL)
    if body.rating not in RATING_VALUES:
        raise HTTPException(422, "rating must be up or down")
    plugins = PluginRun(config.data_dir, user_data.current_user_id.get())
    if any(await plugins.refusals_of([body.message, body.note, body.reply])) or _tells_a_marked_message(body):
        raise HTTPException(403, WITHHELD_REFUSAL)
    sent = {"reply": body.reply, "rating": body.rating, "client": "starfire", **body.model_dump(include={"message", "note"}, exclude_defaults=True)}
    return shown_rating(await ask_brain("POST", RATINGS_PATH, json_body=sent, passed_on=RATING_PASSED_ON,
                                      without_message=RATING_GONE))


@router.delete("/ratings/{rating_id}")
async def remove_rating(request: Request, rating_id: int = Path(ge=1)):
    require_admin(request, ONLY_ADMINS_RATINGS)
    await ask_saying(RATING_ALREADY_GONE, "DELETE", f"{RATINGS_PATH}/{rating_id}", passed_on=RATING_PASSED_ON,
                     without_message=RATING_ALREADY_GONE)
    return {"ok": True}
