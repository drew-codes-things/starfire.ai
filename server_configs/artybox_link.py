from __future__ import annotations

import ipaddress
import os
import re
import unicodedata
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import routes
from atomic_io import atomic_write_json, holds_file_lock, read_json_store
from config import config
from withheld_messages import what_may_leave

SETTINGS_FILE = "artybox.json"
MAX_ADDRESS_CHARS = 500
NOT_AN_ADDRESS = ("give the web address of ArtyBox, starting with http:// or https://, without a user name, password, "
                  "question mark or hash sign")
NOT_OPENED_BY_A_BROWSER = "a browser cannot open this address: check the name of the server"
HOST_NAME = re.compile(r"[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63})*\.?")
NUMBER_LABEL = re.compile(r"[0-9]+|0x[0-9a-f]*")

router = APIRouter(prefix="/api")


def _is_a_plain_character(character: str) -> bool:
    return not character.isspace() and character != "\\" and not unicodedata.category(character).startswith("C")


def _is_ip(address_type, text: str) -> bool:
    try:
        return bool(address_type(text))
    except ValueError:
        return False


def _browser_opens_host(host: str, is_bracketed: bool) -> bool:
    if is_bracketed:
        return "%" not in host and _is_ip(ipaddress.IPv6Address, host)
    try:
        name = host.encode("idna").decode("ascii").lower()
        name.encode("ascii").decode("idna")
    except UnicodeError:
        return False
    if NUMBER_LABEL.fullmatch(name.rstrip(".").rpartition(".")[2]):
        return _is_ip(ipaddress.IPv4Address, name.removesuffix("."))
    return HOST_NAME.fullmatch(name) is not None


def checked_address(address: str) -> str:
    address = address.strip()
    if not address:
        return ""
    if len(address) > MAX_ADDRESS_CHARS or not all(map(_is_a_plain_character, address)):
        raise ValueError(NOT_AN_ADDRESS)
    try:
        parts = urlsplit(address)
        has_a_host = bool(parts.hostname) and parts.port != 0
    except ValueError as error:
        raise ValueError(NOT_AN_ADDRESS) from error
    if parts.scheme not in ("http", "https") or not has_a_host or any(mark in address for mark in "?#") or "@" in parts.netloc:
        raise ValueError(NOT_AN_ADDRESS)
    if not _browser_opens_host(parts.hostname, parts.netloc.startswith("[")):
        raise ValueError(NOT_OPENED_BY_A_BROWSER)
    return address


class ArtyBoxLink:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, SETTINGS_FILE)

    def address(self) -> str:
        held = (read_json_store(self.path, dict) or {}).get("address")
        try:
            return checked_address(held) if isinstance(held, str) else ""
        except ValueError:
            return ""

    @holds_file_lock()
    def set_address(self, address: str) -> str:
        checked = checked_address(address)
        atomic_write_json(self.path, {"address": checked})
        return checked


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
