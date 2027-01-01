from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import admin_address
import routes
from config import config
from withheld_messages import what_may_leave

SETTINGS_FILE = "artybox.json"
NOT_AN_ADDRESS = admin_address.not_an_address("ArtyBox")
NOT_OPENED_BY_A_BROWSER = admin_address.NOT_OPENED_BY_A_BROWSER

router = APIRouter(prefix="/api")


def checked_address(address: str) -> str:
    return admin_address.checked_address(address, NOT_AN_ADDRESS)


class ArtyBoxLink(admin_address.AddressSetting):

    def __init__(self, data_dir: str):
        super().__init__(data_dir, SETTINGS_FILE, NOT_AN_ADDRESS)


class ArtyBoxBody(BaseModel):
    address: str


class ArtyBoxChatBody(BaseModel):
    title: str = ""
    messages: list[dict]
    session_id: str = ""


@router.get("/artybox")
async def get_artybox_address():
    return {"address": ArtyBoxLink(config.data_dir).address()}


@router.put("/artybox")
async def set_artybox_address(body: ArtyBoxBody):
    try:
        return {"address": ArtyBoxLink(config.data_dir).set_address(body.address)}
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.post("/artybox/chat")
async def chat_that_may_leave(body: ArtyBoxChatBody):
    plugins = routes._plugins_of_this_account()
    marked = routes._marked_chat(body.session_id)
    messages = await what_may_leave(body.messages, plugins, marked)
    is_title_stopped = await plugins.refusal_of(body.title)
    return {"title": "" if is_title_stopped else marked.title_that_may_leave(body.title, body.messages), "messages": messages}
