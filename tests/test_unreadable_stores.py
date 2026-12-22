import asyncio
import errno
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest

import agent_loop
import approval_policy
import atomic_io
import auth
import auto_model
import model_choice
from api_key_manager import APIKeyManager
from app_keys import AppKeyStore
from chat_session_store import ChatSessionStore
from documents_store import DocumentStore
from email_store import EmailAccountStore, EmailRuleStore
from folder_store import FolderStore
from local_gen_store import ComfyUIConfigStore, CustomWorkflowStore, GeneratedFileStore, PiperConfigStore
from mcp_servers_store import McpServerStore
from memory_store import MemoryStore
from model_endpoints import ModelEndpointStore
from note_store import NoteStore, NoteTemplateStore
from passkeys import PasskeyStore
from preset_store import PresetStore
from prompt_store import PromptStore
import task_scheduler
from task_store import ScheduledTask, TaskRunStore, TaskStore
from usage_store import UsageStore


def read_text(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


BROKEN = "{broken"
NOT_UTF8 = b'["\xff\xfe"]'


def set_aside_copies(path) -> list[str]:
    return sorted(glob.glob(str(path) + ".unreadable-*"))


@pytest.mark.parametrize("content", [NOT_UTF8, b'{"openai": "\xff"}'])
def test_a_key_or_documents_file_that_is_not_utf8_is_kept_aside(tmp_path, content):
    keys = APIKeyManager(str(tmp_path))
    (tmp_path / "api_keys.json").write_bytes(content)
    keys.save("openai", "sk-new")
    [aside] = set_aside_copies(tmp_path / "api_keys.json")
    assert read_bytes(aside) == content
    documents = DocumentStore(str(tmp_path))
    (tmp_path / "documents.json").write_bytes(content)
    assert documents.list() == []
    [aside] = set_aside_copies(tmp_path / "documents.json")
    assert read_bytes(aside) == content


@pytest.mark.parametrize("content", [BROKEN, "[1, 2]"])
def test_an_unreadable_key_file_is_kept_aside_not_overwritten(tmp_path, content):
    keys = APIKeyManager(str(tmp_path))
    (tmp_path / "api_keys.json").write_text(content)
    keys.save("openai", "sk-new")
    [aside] = set_aside_copies(tmp_path / "api_keys.json")
    assert read_text(aside) == content
    assert keys.load() == {"openai": "sk-new"}


@pytest.mark.parametrize("content", [BROKEN, "[1, 2]"])
def test_an_unreadable_documents_file_is_kept_aside_not_overwritten(tmp_path, content):
    documents = DocumentStore(str(tmp_path))
    (tmp_path / "documents.json").write_text(content)
    assert documents.list() == []
    [aside] = set_aside_copies(tmp_path / "documents.json")
    assert read_text(aside) == content
    documents.add("notes.txt", b"One line. Two lines.")
    assert [d.filename for d in documents.list()] == ["notes.txt"]
    assert read_text(aside) == content


STORES = {
    "usage": (UsageStore, "usage.json", list, lambda store: store.summary()),
    "chat sessions": (ChatSessionStore, "chat_sessions.json", list, lambda store: store.all()),
    "memory": (MemoryStore, "memory.json", list, lambda store: store.list()),
    "notes": (NoteStore, "notes.json", list, lambda store: store.list()),
    "note templates": (NoteTemplateStore, "note_templates.json", list, lambda store: store.list()),
    "folders": (FolderStore, "chat_folders.json", list, lambda store: store.list()),
    "presets": (PresetStore, "presets.json", list, lambda store: store.list()),
    "prompts": (PromptStore, "prompts.json", list, lambda store: store.list()),
    "model choice": (model_choice.ModelChoiceStore, model_choice.CHOICE_FILE, dict, lambda store: store.stored()),
    "approval policy": (approval_policy.ApprovalPolicyStore, approval_policy.POLICY_FILE, dict,
                        lambda store: store.get()),
    "auto model": (auto_model.AutoModelSettings, auto_model.SETTINGS_FILE, dict, lambda store: store.roles()),
    "model endpoints": (ModelEndpointStore, "endpoints.json", list, lambda store: store.list()),
    "MCP servers": (McpServerStore, "mcp_servers.json", list, lambda store: store.list()),
    "tasks": (TaskStore, "tasks.json", list, lambda store: store.list()),
    "task runs": (TaskRunStore, "task_runs.json", list, lambda store: store.recent()),
    "image server": (ComfyUIConfigStore, "comfyui_config.json", dict, lambda store: store.get()),
    "voice": (PiperConfigStore, "piper_config.json", dict, lambda store: store.get()),
    "workflows": (CustomWorkflowStore, "custom_workflows.json", list, lambda store: store.list()),
    "generated files": (GeneratedFileStore, "generated_files.json", list, lambda store: store.list()),
    "email accounts": (EmailAccountStore, "email_accounts.json", list, lambda store: store.list()),
    "email rules": (EmailRuleStore, "email_rules.json", list, lambda store: store.list()),
    "app keys": (AppKeyStore, "app_keys.json", list, lambda store: store.list()),
}
WRONG_SHAPE = {list: '{"kept": true}', dict: "[1, 2]"}
VALID_BUT_PRIVATE = {list: "[]", dict: "{}"}


def damaged(path, kind, expected_type) -> bytes:
    content = {"not json": BROKEN.encode(), "wrong shape": WRONG_SHAPE[expected_type].encode(),
               "not utf-8": NOT_UTF8 if expected_type is list else b'{"\xff": 1}'}[kind]
    path.write_bytes(content)
    return content


@pytest.mark.parametrize("kind", ["not json", "wrong shape", "not utf-8"])
@pytest.mark.parametrize("name", STORES)
def test_every_store_moves_an_unparsable_file_aside_instead_of_treating_it_as_empty(tmp_path, name, kind):
    make, file_name, expected_type, read = STORES[name]
    path = tmp_path / file_name
    content = damaged(path, kind, expected_type)
    read(make(str(tmp_path)))
    [aside] = set_aside_copies(path)
    assert read_bytes(aside) == content
    assert not path.exists()


@pytest.mark.parametrize("name", STORES)
def test_a_store_that_cannot_be_opened_fails_and_stays_where_it_is(tmp_path, name):
    make, file_name, expected_type, read = STORES[name]
    path = tmp_path / file_name
    path.write_text(VALID_BUT_PRIVATE[expected_type])
    os.chmod(path, 0)
    try:
        with pytest.raises(OSError) as failed:
            read(make(str(tmp_path)))
    finally:
        os.chmod(path, 0o600)
    assert read_text(path) == VALID_BUT_PRIVATE[expected_type]
    assert set_aside_copies(path) == []
    assert str(failed.value) == atomic_io.STORE_PROBLEM_FOR_USERS


def test_running_out_of_file_handles_never_moves_a_store_aside(tmp_path, monkeypatch):
    path = tmp_path / "endpoints.json"
    saved = '[{"id": "e1", "base_url": "https://models.example.com/v1", "kind": "api-key", "label": "Home"}]'
    path.write_text(saved)

    def no_handles_left(*args, **kwargs):
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(atomic_io, "open", no_handles_left, raising=False)
    with pytest.raises(atomic_io.UnreadableStoreKept) as failed:
        ModelEndpointStore(str(tmp_path)).list()
    assert "Too many open files" in failed.value.detail
    monkeypatch.undo()
    assert read_text(path) == saved and set_aside_copies(path) == []
    assert [endpoint.id for endpoint in ModelEndpointStore(str(tmp_path)).list()] == ["e1"]


def test_new_usage_while_the_history_cannot_be_opened_never_replaces_it(tmp_path):
    path = tmp_path / "usage.json"
    old_history = '[{"id": "old1", "provider": "openai", "model": "gpt-4o", "timestamp": "2026-11-30T10:00:00"}]'
    path.write_text(old_history)
    os.chmod(path, 0)
    usage = UsageStore(str(tmp_path))
    try:
        with pytest.raises(OSError):
            usage.record("openai", "gpt-4o", "hello", "hi")
    finally:
        os.chmod(path, 0o600)
    assert read_text(path) == old_history and set_aside_copies(path) == []


def test_two_files_set_aside_in_the_same_second_are_both_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_io.time, "strftime", lambda pattern: "20261216-120000")
    path = tmp_path / "notes.json"
    notes = NoteStore(str(tmp_path))
    path.write_text("first broken")
    notes.list()
    path.write_text("second broken")
    notes.list()
    assert sorted(read_text(aside) for aside in set_aside_copies(path)) == ["first broken", "second broken"]


def test_a_file_that_cannot_be_moved_aside_is_left_untouched_and_the_read_fails_loudly(tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    path = folder / "notes.json"
    path.write_text(BROKEN)
    os.chmod(folder, 0o500)
    try:
        with pytest.raises(atomic_io.UnreadableStoreKept) as failed:
            NoteStore(str(folder)).list()
    finally:
        os.chmod(folder, 0o700)
    assert "could not move it aside" in failed.value.detail
    assert str(path) in atomic_io.stores_that_could_not_be_opened()
    assert read_text(path) == BROKEN
    assert set_aside_copies(path) == []


KEPT_IN_PLACE = {
    "API keys": (APIKeyManager, "api_keys.json", "{}", lambda store: store.load()),
    "documents": (DocumentStore, "documents.json", "{}", lambda store: store.list()),
    "app keys": (AppKeyStore, "app_keys.json", "[]", lambda store: store.list()),
    "passkeys": (PasskeyStore, "passkeys.json", "[]", lambda store: store.list_for("someone")),
    "accounts": (auth.UserStore, "users.json", "[]", lambda store: store.list()),
    "sessions": (auth.SessionStore, "sessions.json", "{}", lambda store: store.issued_before("token", 0)),
    "login addresses": (auth.KnownAddresses, "login_addresses.json", "{}",
                        lambda store: store.is_known("sam@example.com", "192.0.2.1")),
}


def reported(path):
    return os.path.realpath(path) in atomic_io.stores_that_could_not_be_opened()


@pytest.mark.parametrize("name", KEPT_IN_PLACE)
def test_a_key_document_or_login_file_that_cannot_be_opened_is_reported_until_it_can(tmp_path, name):
    make, file_name, saved, read = KEPT_IN_PLACE[name]
    path = tmp_path / file_name
    path.write_text(saved)
    os.chmod(path, 0)
    try:
        with pytest.raises(atomic_io.UnreadableStoreKept) as failed:
            read(make(str(tmp_path)))
        assert reported(path)
    finally:
        os.chmod(path, 0o600)
    assert str(failed.value) == atomic_io.STORE_PROBLEM_FOR_USERS and file_name in failed.value.detail
    assert read_text(path) == saved and set_aside_copies(path) == []
    read(make(str(tmp_path)))
    assert not reported(path)


@pytest.mark.parametrize("kind", ["not json", "wrong shape", "not utf-8"])
@pytest.mark.parametrize("name", ["accounts", "sessions", "login addresses", "passkeys"])
def test_an_unreadable_login_file_is_kept_in_place_and_reported(tmp_path, name, kind):
    make, file_name, saved, read = KEPT_IN_PLACE[name]
    path = tmp_path / file_name
    before = damaged(path, kind, type(json.loads(saved)))
    with pytest.raises(atomic_io.UnreadableStoreKept):
        read(make(str(tmp_path)))
    assert read_bytes(path) == before and set_aside_copies(path) == [] and reported(path)


def unopenable_notes(folder):
    path = folder / "notes.json"
    path.write_text("[]")
    os.chmod(path, 0)
    return path


def shows_no_store_location(text, folder):
    return str(folder) not in text and "notes.json" not in text and atomic_io.STORE_PROBLEM_FOR_USERS in text


def test_a_task_run_that_meets_an_unopenable_store_records_no_path(tmp_path):
    path = unopenable_notes(tmp_path)

    async def chat(*args):
        return NoteStore(str(tmp_path)).list()

    runs = TaskRunStore(str(tmp_path))
    task = ScheduledTask(id="t1", name="daily", prompt="x", schedule="daily")
    try:
        asyncio.run(task_scheduler._run_task(task, runs, chat))
    finally:
        os.chmod(path, 0o600)
    [run] = runs.for_task("t1")
    assert run.status == "error" and shows_no_store_location(run.output, tmp_path)


def test_a_tool_that_meets_an_unopenable_store_tells_the_model_no_path(tmp_path, monkeypatch):
    path = unopenable_notes(tmp_path)

    async def notes_tool(name, arguments, ctx):
        return NoteStore(str(tmp_path)).list()

    monkeypatch.setattr(agent_loop.builtin_tools, "call_builtin_tool", notes_tool)
    try:
        said = asyncio.run(agent_loop._call_tool({"name": "manage_notes", "arguments": {}}, None, frozenset()))
    finally:
        os.chmod(path, 0o600)
    assert said.startswith("error: ") and shows_no_store_location(said, tmp_path)
