from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictStr

from arty_devices import API_SUFFIX, ask_brain, require_admin

router = APIRouter(prefix="/api/arty-memory")

MAX_TEXT_CHARS = 20_000
PASSED_ON = frozenset({400, 404, 409, 429, 503})
ONLY_ADMINS = "edit Arty's memory"
MEMORY_PATH = f"{API_SUFFIX}/memory"
FACTS_PATH = f"{MEMORY_PATH}/facts"
FORGET_RECENT_PATH = f"{MEMORY_PATH}/forget-recent"
MAX_PAGE_FACTS = 200
DEFAULT_PAGE_FACTS = 50
MAX_FORGET_MINUTES = 1440
MAX_SEARCH_CHARS = 200
FORGET_WAIT_SECONDS = 40.0
NO_MINUTES = f"Say how many minutes to forget, from 1 to {MAX_FORGET_MINUTES}."
LEARNED_FROM = frozenset({"chat", "tool", "app"})


class AddBody(BaseModel):
    entity: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    fact: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    type: StrictStr = Field("", max_length=MAX_TEXT_CHARS)


class EditBody(BaseModel):
    entity: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    old: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    new: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)


class DeleteBody(BaseModel):
    entity: StrictStr = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    fact: StrictStr = Field("", max_length=MAX_TEXT_CHARS)


class ForgetRecentBody(BaseModel):
    minutes: int | None = Field(None, ge=1, le=MAX_FORGET_MINUTES, strict=True)


def number_or_none(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def text_or_empty(value, limit: int = MAX_TEXT_CHARS) -> str:
    return value[:limit] if isinstance(value, str) else ""


def shown_fact(item) -> dict | None:
    if not isinstance(item, dict) or not isinstance(item.get("entity"), str):
        return None
    source = item.get("source")
    return {"entity": item["entity"], "type": text_or_empty(item.get("type")), "fact": item["fact"] if isinstance(item.get("fact"), str) else None,
            "learned": number_or_none(item.get("learned")), "source": source if source in LEARNED_FROM else None}


def shown_facts(answer: dict) -> dict:
    items = answer.get("facts") if isinstance(answer, dict) else None
    next_offset = answer.get("next_offset") if isinstance(answer, dict) else None
    return {"facts": [shown for shown in map(shown_fact, items) if shown is not None] if isinstance(items, list) else [],
            "total": number_or_none(answer.get("total")) or 0 if isinstance(answer, dict) else 0,
            "next_offset": next_offset if isinstance(next_offset, int) and not isinstance(next_offset, bool) else None}


def shown_forgotten(answer: dict) -> dict:
    facts = answer.get("facts") if isinstance(answer, dict) else None
    removed = answer.get("removed") if isinstance(answer, dict) else None
    gone = answer.get("entities_removed") if isinstance(answer, dict) else None
    return {"removed": removed if isinstance(removed, int) and not isinstance(removed, bool) else 0,
            "facts": [{"entity": text_or_empty(f.get("entity")), "fact": text_or_empty(f.get("fact"))}
                      for f in facts if isinstance(f, dict)] if isinstance(facts, list) else [],
            "entities_removed": [text_or_empty(n) for n in gone if isinstance(n, str)] if isinstance(gone, list) else []}


def shown_entity(entity) -> dict | None:
    if not isinstance(entity, dict) or not isinstance(entity.get("name"), str):
        return None
    kind = entity.get("entityType")
    facts = [fact for fact in entity.get("observations") or [] if isinstance(fact, str)]
    return {"name": entity["name"], "type": kind if isinstance(kind, str) else "", "facts": facts}


def shown_memory(graph: dict) -> dict:
    entities = graph.get("entities") if isinstance(graph, dict) else None
    if not isinstance(entities, list):
        return {"entities": []}
    return {"entities": [shown for shown in map(shown_entity, entities) if shown is not None]}


async def change_memory(action: str, body: BaseModel) -> dict:
    return await ask_brain("POST", f"{MEMORY_PATH}/{action}", json_body=body.model_dump(exclude_defaults=True),
                           passed_on=PASSED_ON)


@router.get("")
async def read_memory(request: Request):
    require_admin(request, ONLY_ADMINS)
    return shown_memory(await ask_brain("GET", MEMORY_PATH, passed_on=PASSED_ON))


@router.post("/add")
async def add_fact(request: Request, body: AddBody):
    require_admin(request, ONLY_ADMINS)
    return await change_memory("add", body)


@router.post("/edit")
async def edit_fact(request: Request, body: EditBody):
    require_admin(request, ONLY_ADMINS)
    return await change_memory("edit", body)


@router.post("/delete")
async def delete_fact(request: Request, body: DeleteBody):
    require_admin(request, ONLY_ADMINS)
    return await change_memory("delete", body)


@router.get("/recent")
async def read_recent_facts(request: Request, offset: int = Query(0, ge=0, le=1_000_000),
                            limit: int = Query(DEFAULT_PAGE_FACTS, ge=1, le=MAX_PAGE_FACTS),
                            q: str = Query("", max_length=MAX_SEARCH_CHARS)):
    require_admin(request, ONLY_ADMINS)
    params = {"offset": offset, "limit": limit, **({"q": q} if q else {})}
    return shown_facts(await ask_brain("GET", FACTS_PATH, params=params, passed_on=PASSED_ON))


@router.post("/forget-recent")
async def forget_recent(request: Request, body: ForgetRecentBody):
    require_admin(request, ONLY_ADMINS)
    if body.minutes is None:
        raise HTTPException(400, NO_MINUTES)
    return shown_forgotten(await ask_brain("POST", FORGET_RECENT_PATH, json_body={"minutes": body.minutes},
                                           timeout=FORGET_WAIT_SECONDS, passed_on=PASSED_ON))
