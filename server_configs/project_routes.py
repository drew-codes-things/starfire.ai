from typing import Literal

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, Field

import access
import routes
import user_data
from atomic_io import UnreadableStoreKept
from project_store import ProjectChanged, move_note

router = APIRouter(prefix="/api")

SAY_WHAT_HAPPENS_TO_CHATS = "say what happens to this project's chats: chats=keep or chats=delete"
INSTRUCTIONS_NOT_FROM_A_KEY = ("an app key cannot write a project's instructions, because they steer every chat in it; "
                               "change them in starfire")
PROJECT_MEMORY_NEEDS = frozenset({"memory.read", "knowledge.read"})
OWN_MEMORY_STAYS = " Anything a model with its own memory already learned from this chat stays with that model."


class CreateProjectBody(BaseModel):
    name: str
    instructions: str = Field(default="", max_length=routes.MAX_SYSTEM_PROMPT_CHARS)


class UpdateProjectBody(BaseModel):
    name: str | None = None
    instructions: str | None = Field(default=None, max_length=routes.MAX_SYSTEM_PROMPT_CHARS)
    version: str | None = None


class MoveChatBody(BaseModel):
    project_id: str


def _project_view(project) -> dict:
    return {"id": project.id, "name": project.name, "instructions": project.instructions, "created": project.created,
            "version": project.version}


def _refuse_instructions_from_a_key(instructions: str | None) -> None:
    if instructions is not None and access.acting_key.get() is not None:
        raise HTTPException(403, INSTRUCTIONS_NOT_FROM_A_KEY)


def _stores_or_404(project_id: str):
    routes._project_or_404(project_id)
    return routes.projects.stores(project_id)


@router.get("/projects")
async def list_projects():
    listed = {"projects": [_project_view(p) for p in routes.projects.list()]}
    return {**listed, "list_was_damaged": True} if routes.projects.list_was_damaged() else listed


@router.post("/projects")
async def create_project(body: CreateProjectBody):
    _refuse_instructions_from_a_key(body.instructions or None)
    try:
        project = routes.projects.add(body.name, body.instructions)
    except ValueError as error:
        raise HTTPException(400, str(error))
    except UnreadableStoreKept as error:
        raise HTTPException(503, str(error))
    return _project_view(project)


@router.put("/projects/{project_id}")
async def update_project(project_id: str, body: UpdateProjectBody):
    _refuse_instructions_from_a_key(body.instructions)
    try:
        updated = routes.projects.update(project_id, body.name, body.instructions, body.version)
    except ProjectChanged as error:
        raise HTTPException(409, str(error))
    except ValueError as error:
        raise HTTPException(400, str(error))
    except UnreadableStoreKept as error:
        raise HTTPException(503, str(error))
    if not updated:
        raise HTTPException(404, "project not found")
    return {"ok": True, "version": updated.version}


@router.delete("/projects/{project_id}")
async def delete_project(project_id: str, chats: Literal["keep", "delete", ""] = ""):
    routes._project_or_404(project_id)
    if not chats:
        raise HTTPException(400, SAY_WHAT_HAPPENS_TO_CHATS)
    chat_ids = {session.id for session in routes.chat_sessions.in_project(project_id)}
    for chat_id in chat_ids:
        routes._require_no_running_reply(chat_id)
    routes.projects.delete(project_id)
    routes._drop_questions_of_project(project_id, chat_ids)
    if chats == "delete":
        deleted = routes.chat_sessions.delete_project_chats(project_id)
        routes._drop_what_deleted_chats_left()
        return {"ok": True, "deleted_chats": deleted, "kept_chats": 0}
    return {"ok": True, "deleted_chats": 0, "kept_chats": routes.chat_sessions.release_project(project_id)}


def _move(session_id: str, project_id: str):
    session = routes._own_session_or_404(session_id)
    target = routes._project_or_404(project_id) if project_id else None
    if session.project_id == project_id:
        return session, ""
    source = routes.projects.get(session.project_id) if session.project_id else None
    note = move_note(source, target, source_is_missing=bool(session.project_id) and not source)
    return session, note + OWN_MEMORY_STAYS if routes._brings_own_tools(session.model) else note


@router.get("/chat/sessions/{session_id}/project")
async def preview_chat_move(session_id: str, to: str = ""):
    return {"note": _move(session_id, to)[1]}


@router.put("/chat/sessions/{session_id}/project")
async def move_chat(session_id: str, body: MoveChatBody):
    session, note = _move(session_id, body.project_id)
    if session.project_id == body.project_id:
        return {"ok": True, "note": note}
    routes._require_no_running_reply(session_id)
    folder = {"folder_id": ""} if body.project_id else {}
    routes.chat_sessions.update(session_id, project_id=body.project_id, **folder)
    return {"ok": True, "note": note}


@router.get("/projects/{project_id}/memory")
async def list_project_memory(project_id: str):
    return {"memories": [routes._memory_view(e) for e in _stores_or_404(project_id).memory.list()]}


@router.post("/projects/{project_id}/memory")
async def add_project_memory(project_id: str, body: routes.AddMemoryBody):
    store = _stores_or_404(project_id).memory
    if not body.text.strip():
        raise HTTPException(400, "text is required")
    entry = store.add(body.text, category=body.category, source="user")
    may_read = routes._account_holds(user_data.current_user_id.get(), PROJECT_MEMORY_NEEDS)
    return routes._memory_view(entry) if may_read else routes._as_sent(entry, body)


@router.put("/projects/{project_id}/memory/{memory_id}")
async def update_project_memory(project_id: str, memory_id: str, body: routes.UpdateMemoryBody):
    if not _stores_or_404(project_id).memory.update(memory_id, text=body.text, category=body.category):
        raise HTTPException(404, "memory not found")
    return {"ok": True}


@router.delete("/projects/{project_id}/memory/{memory_id}")
async def delete_project_memory(project_id: str, memory_id: str):
    if not _stores_or_404(project_id).memory.delete(memory_id):
        raise HTTPException(404, "memory not found")
    return {"ok": True}


@router.post("/projects/{project_id}/memory/{memory_id}/pin")
async def pin_project_memory(project_id: str, memory_id: str, body: routes.SetPinnedBody):
    if not _stores_or_404(project_id).memory.set_pinned(memory_id, body.pinned):
        raise HTTPException(404, "memory not found")
    return {"ok": True}


@router.get("/projects/{project_id}/documents")
async def list_project_documents(project_id: str):
    return routes._document_list(_stores_or_404(project_id).documents)


@router.post("/projects/{project_id}/documents")
async def add_project_document(project_id: str, file: UploadFile):
    return await routes._store_document(_stores_or_404(project_id).documents, file)


@router.get("/projects/{project_id}/documents/{document_id}/text")
async def get_project_document_text(project_id: str, document_id: str):
    return routes._document_text(_stores_or_404(project_id).documents, document_id)


@router.get("/projects/{project_id}/documents/{document_id}/passage")
async def get_project_document_passage(project_id: str, document_id: str, start: int | None = None,
                                       end: int | None = None):
    return routes._document_passage(_stores_or_404(project_id).documents, document_id, start, end)


@router.get("/projects/{project_id}/documents/{document_id}/file")
async def get_project_document_file(project_id: str, document_id: str):
    return routes._document_file(_stores_or_404(project_id).documents, document_id)


@router.delete("/projects/{project_id}/documents/{document_id}")
async def delete_project_document(project_id: str, document_id: str):
    if not _stores_or_404(project_id).documents.delete(document_id):
        raise HTTPException(404, "document not found")
    return {"ok": True}
