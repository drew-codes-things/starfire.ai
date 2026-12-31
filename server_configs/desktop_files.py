from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

import app_key_api
import permissions
import routes
from app_key_api import ApiRefusal
from app_keys import EVERY_MODEL, MAX_ENDPOINT_ID_CHARS, MAX_MODEL_NAME_CHARS, AppKey

router = APIRouter(prefix="/api/desktop-files")

CALLER_NAME = "starfire Desktop files"
CALLER_ID_PREFIX = "desktop-files-"
FILE_TOOLS = frozenset({"read_file", "list_files", "search", "search_code", "impact", "write_file", "edit_file", "multi_edit",
                        "notebook_edit", "run_command", "command_output", "stop_command", "todo_write"})
TOOLS_THAT_ONLY_LOOK = frozenset({"read_file", "list_files", "search", "search_code", "impact"})
RUN_CLIENT_TOOLS = {"arty_client_tools": True}
OWN_WORDS = {
    "model_not_found": "that model is no longer offered on this connection; pick another one in starfire",
    "model_not_allowed": "your account may not use that model for files; pick another one in starfire",
    "model_unavailable": "the model server is not answering right now; try again later",
}


class SignedInLedger:

    def still_allows(self, caller: AppKey) -> bool:
        return routes._account_may(caller.user_id, permissions.CHAT)

    def take_reply(self, key_id: str) -> None:
        return None

    def give_back_reply(self, key_id: str) -> None:
        return None


@dataclass
class DesktopCaller(AppKey):
    ledger = SignedInLedger()
    client_tools = FILE_TOOLS
    client_tools_that_only_look = TOOLS_THAT_ONLY_LOOK
    own_tools_fields = RUN_CLIENT_TOOLS


def desktop_caller(request: Request, endpoint_id: str) -> DesktopCaller:
    user = request.state.user
    return DesktopCaller(id=CALLER_ID_PREFIX + user.id, name=CALLER_NAME, user_id=user.id, digest="",
                         grants=[{"endpoint_id": endpoint_id, "model": EVERY_MODEL}],
                         allow_own_tools=app_key_api.is_admin_account(user.id))


def in_own_words(refusal: ApiRefusal) -> ApiRefusal:
    return ApiRefusal(refusal.status, OWN_WORDS.get(refusal.code, refusal.message), refusal.code, refusal.headers)


@router.get("/model")
async def describe_model(request: Request, endpoint_id: str, model: str):
    if len(endpoint_id) > MAX_ENDPOINT_ID_CHARS or len(model) > MAX_MODEL_NAME_CHARS:
        raise HTTPException(400, "that is not a model starfire offers")
    try:
        endpoint, name, _ = await app_key_api.owning_connection(desktop_caller(request, endpoint_id),
                                                               app_key_api.public_id(endpoint_id, model))
    except ApiRefusal as refusal:
        return JSONResponse({"detail": in_own_words(refusal).message}, status_code=refusal.status)
    window, _ = routes._window_and_source(endpoint, name, None, [])
    return {"model": name, "connection": routes._connection_label(endpoint),
            "local": routes._runs_on_a_local_model(endpoint, name), "context_tokens": window}


@router.post("/chat/completions")
async def desktop_completion(request: Request):
    try:
        body = await app_key_api.read_request(request)
        endpoint_id, _ = app_key_api.split_id(body["model"])
        caller = desktop_caller(request, endpoint_id)
        endpoint, model, own_tools = await app_key_api.owning_connection(caller, body["model"])
        return await app_key_api.answer_in_slot(endpoint, model, own_tools, body, caller, request)
    except ApiRefusal as refusal:
        return app_key_api.refusal_response(in_own_words(refusal))
