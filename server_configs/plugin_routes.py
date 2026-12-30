from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import access
import auth_routes
import permissions
import user_data
from config import config
from plugin_file import PluginError, PluginFile, read_plugin
from plugin_patterns import PatternProblem, require_usable
from plugin_store import UNREADABLE_LIST_ID, InstalledPlugin, NoSuchPlugin, PluginProblems, PluginStore
from withheld_store import WITHHELD_FILE, WithheldStore

router = APIRouter(prefix="/api/plugins")
NOT_SEEN = "look at what this plugin changes first: the file is not the one that was shown"
UNREADABLE_MARKS = "unreadable-marks-"
MARKS_PROBLEM = (f"The marks of blocked messages of this account ({WITHHELD_FILE}) cannot be read, so nothing of the saved "
                 "chats they belong to is sent, copied or exported. Repair the file, or let these chats go on: a message "
                 "that was blocked before may then be sent when no rule stops it.")


class PluginFileBody(BaseModel):
    file: str


class InstallBody(PluginFileBody):
    seen: str = ""


class PluginChangeBody(BaseModel):
    enabled: bool | None = None
    everyone: bool | None = None
    account_ids: list[str] | None = None
    position: int | None = Field(None, ge=0)


def _plugins() -> PluginStore:
    return PluginStore(config.data_dir)


def _acting(request: Request):
    return access.acting(auth_routes.users, request, permissions.MANAGE_PLUGINS)


def _problem(error: PluginError) -> HTTPException:
    return HTTPException(404 if isinstance(error, NoSuchPlugin) else 400, str(error))


def _with_usable_patterns(plugin: PluginFile) -> PluginFile:
    try:
        require_usable(plugin.patterns())
    except PatternProblem as error:
        raise PluginError(f"this plugin cannot be used - {error}") from error
    return plugin


def _read(text: str) -> PluginFile:
    try:
        return _with_usable_patterns(read_plugin(text))
    except PluginError as error:
        raise _problem(error) from error


def _in_words(plugin: PluginFile) -> dict:
    return {"name": plugin.name, "version": plugin.version, "touches": plugin.touches_words(), "changes": plugin.words()}


def _view(held: InstalledPlugin, problems: dict) -> dict:
    try:
        shown = _in_words(_with_usable_patterns(held.file()))
    except PluginError as error:
        shown = {"name": held.name, "version": "", "touches": [], "changes": [], "unusable": str(error)}
    return {"id": held.id, "enabled": held.enabled, "everyone": held.everyone, "account_ids": held.account_ids,
            "installed": held.installed, "problem": problems.get(held.id), **shown}


def _require_known_accounts(account_ids: list[str] | None) -> None:
    if any(auth_routes.users.find_by_id(account_id) is None for account_id in account_ids or []):
        raise HTTPException(400, "there is no such account")


def _marks_by_account() -> dict[str, WithheldStore]:
    return {account_id: WithheldStore(user_data.registry.dir_for(account_id)) for account_id in user_data.registry.user_ids()}


def _forget_the_messages_of(plugin_id: str) -> None:
    if plugin_id == UNREADABLE_LIST_ID:
        return
    for marks in _marks_by_account().values():
        marks.forget_plugin(plugin_id)


def _unreadable_marks() -> list[dict]:
    names = {user.id: user.name or user.email for user in auth_routes.users.list()}
    return [{"id": UNREADABLE_MARKS + account_id, "account": names.get(account_id, account_id), "problem": MARKS_PROBLEM}
            for account_id, marks in _marks_by_account().items() if marks.is_damaged()]


def _go_on_without_marks(account_id: str) -> None:
    marks = _marks_by_account().get(account_id)
    if marks is None or not marks.is_damaged():
        raise HTTPException(404, "there are no unreadable marks of that account")
    marks.go_on_without_damaged_marks()


@router.get("")
def list_plugins():
    problems = PluginProblems(config.data_dir).all()
    accounts = [{"id": user.id, "name": user.name, "email": user.email} for user in auth_routes.users.list()]
    held = _plugins().read()
    return {"plugins": [_view(plugin, problems) for plugin in held.plugins], "accounts": accounts, "notice": held.notice,
            "unreadable_marks": _unreadable_marks()}


@router.post("/check")
def show_what_a_plugin_changes(body: PluginFileBody):
    plugin = _read(body.file)
    return {**_in_words(plugin), "seen": plugin.digest()}


@router.post("")
def install_plugin(body: InstallBody, request: Request):
    plugin = _read(body.file)
    if body.seen != plugin.digest():
        raise HTTPException(409, NOT_SEEN)
    with _acting(request) as actor:
        try:
            held = _plugins().add(plugin)
        except PluginError as error:
            raise _problem(error) from error
        actor.record("installed plugin %s %r %s", held.id, plugin.name, plugin.version)
    return _view(held, {})


@router.patch("/{plugin_id}")
def change_plugin(plugin_id: str, body: PluginChangeBody, request: Request):
    with _acting(request) as actor:
        _require_known_accounts(body.account_ids)
        try:
            held = _plugins().change(plugin_id, **body.model_dump())
        except PluginError as error:
            raise _problem(error) from error
        if body.enabled:
            PluginProblems(config.data_dir).forget(plugin_id)
        actor.record("changed plugin %s: on %s, everyone %s, accounts %s", held.id, held.enabled, held.everyone,
                     held.account_ids)
    return _view(held, PluginProblems(config.data_dir).all())


@router.delete("/{plugin_id}")
def remove_plugin(plugin_id: str, request: Request):
    with _acting(request) as actor:
        if plugin_id.startswith(UNREADABLE_MARKS):
            _go_on_without_marks(plugin_id.removeprefix(UNREADABLE_MARKS))
            actor.record("let the chats go on without the unreadable marks: %s", plugin_id)
            return {"ok": True}
        try:
            _plugins().remove(plugin_id)
        except PluginError as error:
            raise _problem(error) from error
        PluginProblems(config.data_dir).forget(plugin_id)
        _forget_the_messages_of(plugin_id)
        actor.record("removed plugin %s", plugin_id)
    return {"ok": True}
