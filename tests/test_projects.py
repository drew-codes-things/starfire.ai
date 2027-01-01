import asyncio
import io
import json
import os
import sys
import threading
import time
import zipfile
from types import SimpleNamespace

import bcrypt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import agent_loop
import atomic_io
import auth
import auth_routes
import builtin_tools
import chat_stream
import project_routes
import routes
import shell_tool
import user_data
from api_key_manager import APIKeyManager
from auth import SessionStore, UserStore
from config import config
from generation_quota import GenerationQuota
from mcp_servers_store import REFERENCE_SERVERS, McpServerStore
from memory_store import MemoryStore
from model_access import ModelAccessStore
from model_endpoints import ModelEndpointStore
from project_store import ProjectFiles, ProjectStore
from test_citations import paragraph, passage_of, pdf_of

pytestmark = pytest.mark.usefixtures("unreadable_model_lists", "every_model_passed_the_check")

PASSWORD = "correct horse battery staple"
HEADERS = {"X-Starfire-Client": "1"}
MODEL = "general:14b"
SECRET = "the launch code word is heliotrope"


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = str(tmp_path)
    users, sessions = UserStore(data_dir), SessionStore(data_dir)
    monkeypatch.setattr(config, "data_dir", data_dir)
    monkeypatch.setattr(config, "ollama_base_url", None)
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "known_addresses", auth.KnownAddresses(data_dir))
    monkeypatch.setattr(routes, "registry", user_data.configure(data_dir))
    monkeypatch.setattr(routes, "api_keys", APIKeyManager(data_dir))
    monkeypatch.setattr(routes, "endpoints", ModelEndpointStore(data_dir))
    monkeypatch.setattr(routes, "mcp_servers", McpServerStore(data_dir))
    monkeypatch.setattr(routes, "model_access_store", ModelAccessStore(data_dir))
    monkeypatch.setattr(routes, "generation_quota", GenerationQuota())
    monkeypatch.setattr(routes, "reply_runs", routes.ReplyRuns())
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    users.upsert("sam@example.com", "Sam", "admin", hashed)
    users.upsert("kim@example.com", "Kim", "user", hashed)
    application = FastAPI()
    auth.install(application, users, sessions)
    application.include_router(auth_routes.router)
    application.include_router(routes.router)
    application.include_router(project_routes.router)
    return application


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


@pytest.fixture
def sam(app):
    return signed_in(app, "sam@example.com")


@pytest.fixture
def kim(app):
    return signed_in(app, "kim@example.com")


@pytest.fixture
def endpoint():
    return routes.endpoints.add("https://models.example.com/v1", kind="api-key")


class FakeModel:

    def __init__(self):
        self.asked = []
        self.calls = []

    async def __call__(self, base_url, api_key, model, messages, system, options, tools=None, **kwargs):
        self.asked.append({"messages": [dict(m) for m in messages], "system": system or "", "tools": tools or []})
        if self.calls:
            name, arguments = self.calls.pop(0)
            yield "tool_calls", [{"id": "call-1", "name": name, "arguments": arguments}]
            return
        yield "delta", "noted"

    def tool_results(self):
        return [m["content"] for m in self.asked[-1]["messages"] if m.get("role") == "tool"]


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(agent_loop, "stream_chat_once", fake)
    monkeypatch.setattr(chat_stream, "stream_chat_once", fake)
    return fake


def new_project(client, name, instructions=""):
    reply = client.post("/api/projects", json={"name": name, "instructions": instructions})
    assert reply.status_code == 200
    return reply.json()["id"]


def new_chat(client, project_id="", **extra):
    reply = client.post("/api/chat/sessions", json={"title": "Chat", "project_id": project_id, **extra})
    assert reply.status_code == 200
    return reply.json()["id"]


def say(client, endpoint, text, session_id="", **extra):
    body = {"endpoint_id": endpoint.id, "model": MODEL, "messages": [{"role": "user", "content": text}],
            "session_id": session_id, "memory_commands": True, **extra}
    reply = client.post("/api/chat_stream", json=body)
    return reply


def use_tool(client, endpoint, model, session_id, name, arguments, **extra):
    model.calls = [(name, arguments)]
    reply = say(client, endpoint, "go", session_id, enabled_builtin_tools=[name], **extra)
    assert reply.status_code == 200
    return model.tool_results()[-1]


def account_memory(client):
    return [m["text"] for m in client.get("/api/memory").json()["memories"]]


def project_memory(client, project_id):
    return [m["text"] for m in client.get(f"/api/projects/{project_id}/memory").json()["memories"]]


def upload(client, url, name, text):
    reply = client.post(url, files={"file": (name, text.encode())})
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def account_dir(client):
    return routes.registry.dir_for(client.get("/api/auth/me").json()["id"])


def project_dir(client, project_id):
    return os.path.join(account_dir(client), "projects", project_id)


def test_instructions_reach_only_the_project_s_chats(sam, endpoint, model):
    alpha = new_project(sam, "Alpha", "Answer as the Alpha editor.")
    beta = new_project(sam, "Beta", "Answer as the Beta editor.")
    for project_id, expected in ((alpha, "Alpha editor"), (beta, "Beta editor"), ("", None)):
        say(sam, endpoint, "hello", new_chat(sam, project_id), system="Be brief.")
        system = model.asked[-1]["system"]
        assert "Be brief." in system
        assert [name for name in ("Alpha editor", "Beta editor") if name in system] == ([expected] if expected else [])


def test_a_temporary_chat_in_a_project_still_gets_its_instructions(sam, endpoint, model):
    alpha = new_project(sam, "Alpha", "Answer as the Alpha editor.")
    say(sam, endpoint, "hello", project_id=alpha)
    assert "Alpha editor" in model.asked[-1]["system"]


def test_remember_in_a_project_chat_stays_in_that_project(sam, endpoint, model):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    reply = say(sam, endpoint, f"remember: {SECRET}", new_chat(sam, alpha))
    assert "this project's memory" in reply.text
    assert project_memory(sam, alpha) == [SECRET]
    assert project_memory(sam, beta) == []
    assert account_memory(sam) == []
    assert model.asked == []


def test_remember_for_the_account_is_the_person_saying_so(sam, endpoint):
    alpha = new_project(sam, "Alpha")
    say(sam, endpoint, "remember for my account: I like tea", new_chat(sam, alpha))
    assert account_memory(sam) == ["I like tea"]
    assert project_memory(sam, alpha) == []


def test_remember_outside_a_project_still_saves_to_the_account(sam, endpoint):
    say(sam, endpoint, "remember: I like tea", new_chat(sam))
    assert account_memory(sam) == ["I like tea"]


def test_a_page_that_disagrees_about_the_chat_s_project_is_refused(sam, endpoint):
    alpha = new_project(sam, "Alpha")
    loose, inside = new_chat(sam), new_chat(sam, alpha)
    assert say(sam, endpoint, f"remember: {SECRET}", loose, project_id=alpha).status_code == 409
    assert say(sam, endpoint, f"remember: {SECRET}", inside, project_id="").status_code == 409
    assert say(sam, endpoint, f"remember: {SECRET}", "0123456789ab", project_id=alpha).status_code == 404
    assert account_memory(sam) == [] and project_memory(sam, alpha) == []


def test_the_memory_tool_writes_inside_the_project(sam, endpoint, model):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    use_tool(sam, endpoint, model, new_chat(sam, alpha), "manage_memory", {"action": "add", "text": SECRET})
    assert project_memory(sam, alpha) == [SECRET]
    assert account_memory(sam) == []
    for elsewhere in (new_chat(sam), new_chat(sam, beta)):
        for arguments in ({"action": "list"}, {"action": "search", "query": "launch code word"}):
            assert "heliotrope" not in use_tool(sam, endpoint, model, elsewhere, "manage_memory", arguments)
    assert "heliotrope" in use_tool(sam, endpoint, model, new_chat(sam, alpha), "manage_memory", {"action": "list"})


def test_a_project_chat_reads_account_memory_without_changing_it(sam, endpoint, model):
    alpha = new_project(sam, "Alpha")
    entry = sam.post("/api/memory", json={"text": "my name is Sam", "category": "identity"}).json()
    session = new_chat(sam, alpha)
    path = os.path.join(account_dir(sam), "memory.json")
    with open(path, "rb") as file:
        before = file.read()
    found = json.loads(use_tool(sam, endpoint, model, session, "manage_memory",
                                {"action": "search", "query": "what is my name"}))
    assert [(item["text"], item["scope"]) for item in found] == [("my name is Sam", "account")]
    for arguments in ({"action": "edit", "memory_id": entry["id"], "text": SECRET},
                      {"action": "delete", "memory_id": entry["id"]}):
        assert use_tool(sam, endpoint, model, session, "manage_memory", arguments).startswith("error")
    with open(path, "rb") as file:
        assert file.read() == before


def project_context(tmp_path, events):
    return builtin_tools.ToolContext(
        memory=MemoryStore(str(tmp_path / "project")), documents=None, tasks=None, task_runs=None,
        email_accounts=None, api_keys=None, notes=None, account_memory=MemoryStore(str(tmp_path / "account")),
        events=events)


@pytest.mark.parametrize("approved", [True, False])
def test_the_model_writes_account_memory_only_after_the_person_approves(tmp_path, approved):
    (tmp_path / "project").mkdir()
    (tmp_path / "account").mkdir()

    async def run():
        ctx = project_context(tmp_path, asyncio.Queue())
        call = asyncio.ensure_future(builtin_tools.call_builtin_tool(
            "manage_memory", {"action": "add", "text": "I like tea", "scope": "account"}, ctx))
        card = (await asyncio.wait_for(ctx.events.get(), 10))["shell_pending"]
        assert ctx.account_memory.list() == []
        assert shell_tool.resolve(card["pending_id"], approved, None)
        await call
        return ctx

    ctx = asyncio.run(run())
    assert [e.text for e in ctx.account_memory.list()] == (["I like tea"] if approved else [])
    assert ctx.memory.list() == []


def test_with_nobody_to_ask_account_memory_is_left_alone(tmp_path):
    (tmp_path / "account").mkdir()
    ctx = project_context(tmp_path, None)
    result = asyncio.run(builtin_tools.call_builtin_tool(
        "manage_memory", {"action": "add", "text": "I like tea", "scope": "account"}, ctx))
    assert result.startswith("error")
    assert ctx.account_memory.list() == []


def test_project_files_reach_only_that_project_s_chats(sam, endpoint, model):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    document = upload(sam, f"/api/projects/{alpha}/documents", "plan.txt", SECRET)
    search = {"query": "launch code word heliotrope"}
    assert "heliotrope" in use_tool(sam, endpoint, model, new_chat(sam, alpha), "search_documents", search)
    for elsewhere in (new_chat(sam), new_chat(sam, beta)):
        assert "heliotrope" not in use_tool(sam, endpoint, model, elsewhere, "search_documents", search)
    assert sam.get("/api/documents").json()["documents"] == []
    assert sam.get(f"/api/projects/{beta}/documents").json()["documents"] == []
    assert sam.get(f"/api/documents/{document}/text").status_code == 404
    assert sam.get(f"/api/projects/{beta}/documents/{document}/text").status_code == 404
    assert sam.get(f"/api/projects/{alpha}/documents/{document}/text").json()["text"] == SECRET


def test_project_files_count_toward_the_account_s_document_limit(sam, monkeypatch):
    alpha = new_project(sam, "Alpha")
    monkeypatch.setattr(config, "max_documents_mb", 1)
    upload(sam, f"/api/projects/{alpha}/documents", "big.txt", "word " * 150_000)
    refused = sam.post("/api/documents", files={"file": ("more.txt", b"word " * 100_000)})
    assert refused.status_code == 413


def test_a_scheduled_task_cannot_see_project_files_or_memory(sam, endpoint, model):
    alpha = new_project(sam, "Alpha")
    upload(sam, f"/api/projects/{alpha}/documents", "plan.txt", SECRET)
    sam.post(f"/api/projects/{alpha}/memory", json={"text": SECRET})
    for tool, arguments in (("search_documents", {"query": "heliotrope"}), ("manage_memory", {"action": "list"})):
        task = sam.post("/api/tasks", json={"prompt": "look", "schedule": "daily", "scheduled_time": "08:00",
                                            "endpoint_id": endpoint.id, "model": MODEL,
                                            "enabled_builtin_tools": [tool]}).json()
        model.calls = [(tool, arguments)]
        assert sam.post(f"/api/tasks/{task['id']}/run").status_code == 200
        assert model.tool_results()
        assert "code word" not in model.tool_results()[-1]


def test_a_model_with_its_own_memory_cannot_answer_in_a_project(sam, endpoint, model, monkeypatch):
    alpha = new_project(sam, "Alpha", "Keep this inside.")
    monkeypatch.setattr(routes, "_brings_own_tools", lambda name: name == MODEL)
    refused = say(sam, endpoint, "hello", new_chat(sam, alpha))
    assert refused.status_code == 409
    assert "its own memory" in refused.json()["detail"]
    assert model.asked == []
    assert say(sam, endpoint, "hello", new_chat(sam)).status_code == 200
    assert model.asked


def test_a_model_without_a_check_gets_no_connected_server_in_or_out_of_a_project(sam, endpoint, model, monkeypatch, no_model_was_checked):
    offered = []
    monkeypatch.setattr(routes.mcp_manager, "is_connected", lambda server_id: True)
    monkeypatch.setattr(agent_loop.mcp_manager, "get_all_openai_schemas", lambda server_ids: offered.append(set(server_ids)) or [])
    for chat in (new_chat(sam, new_project(sam, "Alpha")), new_chat(sam)):
        assert say(sam, endpoint, "hello", chat, enabled_mcp_servers=["other"]).status_code == 200
    assert not any(offered)
    assert len(model.asked) == 2


def test_the_shared_memory_server_is_left_out_of_project_chats(sam, endpoint, model, monkeypatch):
    preset = REFERENCE_SERVERS["memory"]
    memory_server = routes.mcp_servers.add(name="Memory", command=preset["command"], args=list(preset["args"]))
    offered = []
    monkeypatch.setattr(routes.mcp_manager, "is_connected", lambda server_id: True)
    monkeypatch.setattr(agent_loop.mcp_manager, "get_all_openai_schemas",
                        lambda server_ids: offered.append(set(server_ids)) or [])
    alpha = new_project(sam, "Alpha")
    say(sam, endpoint, "hello", new_chat(sam, alpha), enabled_mcp_servers=[memory_server.id, "other"])
    assert offered[-1] == {"other"}
    say(sam, endpoint, "hello", new_chat(sam), enabled_mcp_servers=[memory_server.id, "other"])
    assert offered[-1] == {memory_server.id, "other"}


def test_the_context_view_counts_project_instructions(sam, endpoint):
    alpha = new_project(sam, "Alpha", "Always answer carefully. " * 40)
    counts = {}
    for project_id in ("", alpha):
        session = new_chat(sam, project_id)
        view = sam.post(f"/api/chat/sessions/{session}/context",
                        json={"endpoint_id": endpoint.id, "model": MODEL}).json()
        counts[project_id] = view["tokens"]["instructions"]
    assert counts[alpha] > counts[""] + 200


def test_moving_a_chat_says_what_happens_to_its_memory(sam):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    folder = sam.post("/api/folders", json={"name": "Work"}).json()["id"]
    session = new_chat(sam)
    sam.put(f"/api/chat/sessions/{session}", json={"folder_id": folder})

    preview = sam.get(f"/api/chat/sessions/{session}/project?to={alpha}").json()["note"]
    assert "stays in your account memory" in preview and "Alpha" in preview
    assert sam.get(f"/api/chat/sessions/{session}").json()["project_id"] == ""

    moved = sam.put(f"/api/chat/sessions/{session}/project", json={"project_id": alpha}).json()
    assert moved["note"] == preview
    stored = sam.get(f"/api/chat/sessions/{session}").json()
    assert (stored["project_id"], stored["folder_id"]) == (alpha, "")

    between = sam.put(f"/api/chat/sessions/{session}/project", json={"project_id": beta}).json()["note"]
    assert '"Alpha" stays in that project' in between and '"Beta"' in between
    out = sam.put(f"/api/chat/sessions/{session}/project", json={"project_id": ""}).json()["note"]
    assert '"Beta" stays in that project' in out and "saved to your account memory" in out


def test_memory_saved_before_a_move_stays_where_it_was_saved(sam, endpoint):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha)
    say(sam, endpoint, f"remember: {SECRET}", session)
    sam.put(f"/api/chat/sessions/{session}/project", json={"project_id": ""})
    assert account_memory(sam) == [] and project_memory(sam, alpha) == [SECRET]


def test_saving_a_chat_cannot_move_it_between_projects(sam):
    alpha = new_project(sam, "Alpha")
    inside, loose = new_chat(sam, alpha), new_chat(sam)
    sam.put(f"/api/chat/sessions/{inside}", json={"project_id": "", "title": "renamed"})
    sam.put(f"/api/chat/sessions/{loose}", json={"project_id": alpha})
    assert sam.get(f"/api/chat/sessions/{inside}").json()["project_id"] == alpha
    assert sam.get(f"/api/chat/sessions/{loose}").json()["project_id"] == ""


def test_a_chat_with_a_reply_being_written_cannot_be_moved_or_deleted(sam, monkeypatch):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha)
    monkeypatch.setattr(routes.reply_runs, "running_for_session", lambda owner, session_id: object())
    assert sam.put(f"/api/chat/sessions/{session}/project", json={"project_id": ""}).status_code == 409
    assert sam.delete(f"/api/projects/{alpha}?chats=delete").status_code == 409
    assert [p["id"] for p in sam.get("/api/projects").json()["projects"]] == [alpha]


def test_branches_and_clones_stay_in_the_project(sam):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha)
    branch = new_chat(sam, "", parent_session_id=session)
    clone = sam.post(f"/api/chat/sessions/{session}/clone").json()["id"]
    for chat in (branch, clone):
        assert sam.get(f"/api/chat/sessions/{chat}").json()["project_id"] == alpha


def test_export_and_import_keep_a_chat_in_its_own_account_s_project(sam, kim):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha, messages=[{"role": "user", "content": "hi"}])
    exported = sam.get("/api/chat/sessions/export").json()
    assert exported[0]["project_id"] == alpha
    for client, expected in ((sam, alpha), (kim, "")):
        assert client.post("/api/chat/sessions/import", json={"chats": exported}).status_code == 200
        imported = [s for s in client.get("/api/chat/sessions").json()["sessions"] if s["id"] != session]
        assert [s["project_id"] for s in imported] == [expected]


def filled_project(client, name):
    project_id = new_project(client, name)
    upload(client, f"/api/projects/{project_id}/documents", "plan.txt", SECRET)
    client.post(f"/api/projects/{project_id}/memory", json={"text": SECRET})
    return project_id, new_chat(client, project_id)


def test_deleting_a_project_asks_what_to_do_with_its_chats(sam):
    alpha, session = filled_project(sam, "Alpha")
    refused = sam.delete(f"/api/projects/{alpha}")
    assert refused.status_code == 400 and "chats=keep" in refused.json()["detail"]
    assert sam.delete(f"/api/projects/{alpha}?chats=maybe").status_code == 422
    assert os.path.isdir(project_dir(sam, alpha))
    assert sam.get(f"/api/chat/sessions/{session}").json()["project_id"] == alpha


@pytest.mark.parametrize("choice", ["keep", "delete"])
def test_deleting_a_project_removes_its_files_and_memory(sam, choice):
    alpha, session = filled_project(sam, "Alpha")
    beta, other_session = filled_project(sam, "Beta")
    loose = new_chat(sam)
    sam.post("/api/memory", json={"text": "I like tea"})
    assert sam.delete(f"/api/projects/{alpha}?chats={choice}").status_code == 200
    assert not os.path.exists(project_dir(sam, alpha))
    assert [p["id"] for p in sam.get("/api/projects").json()["projects"]] == [beta]
    assert sam.get(f"/api/projects/{alpha}/memory").status_code == 404
    kept = sam.get(f"/api/chat/sessions/{session}")
    assert (kept.status_code, kept.json().get("project_id")) == ((200, "") if choice == "keep" else (404, None))
    assert sam.get(f"/api/chat/sessions/{other_session}").json()["project_id"] == beta
    assert sam.get(f"/api/chat/sessions/{loose}").status_code == 200
    assert project_memory(sam, beta) == [SECRET] and account_memory(sam) == ["I like tea"]


def test_a_backup_keeps_project_data_apart_and_drops_deleted_projects(sam, monkeypatch):
    monkeypatch.setattr(routes.tempfile, "TemporaryFile", lambda dir=None: io.BytesIO())
    alpha, _ = filled_project(sam, "Alpha")
    user_id = sam.get("/api/auth/me").json()["id"]

    def backed_up():
        archive = zipfile.ZipFile(io.BytesIO(sam.get("/api/backup").content))
        return {name.replace("\\", "/"): archive.read(name) for name in archive.namelist()}

    files = backed_up()
    assert SECRET.encode() in files[f"users/{user_id}/projects/{alpha}/memory.json"]
    assert f"users/{user_id}/memory.json" not in files
    sam.delete(f"/api/projects/{alpha}?chats=keep")
    assert not [name for name, content in backed_up().items() if SECRET.encode() in content]


def test_an_unreadable_project_file_is_reported_to_admins(sam):
    alpha, _ = filled_project(sam, "Alpha")
    with open(os.path.join(project_dir(sam, alpha), "memory.json"), "w", encoding="utf-8") as file:
        file.write("{broken")
    assert project_memory(sam, alpha) == []
    files = [problem["file"].replace("\\", "/") for problem in sam.get("/api/admin/data-problems").json()["problems"]]
    assert any(f"projects/{alpha}/memory.json" in name for name in files)


FOREIGN_REQUESTS = [
    ("put", "/api/projects/{project}", {"name": "taken"}),
    ("delete", "/api/projects/{project}?chats=delete", None),
    ("get", "/api/projects/{project}/memory", None),
    ("post", "/api/projects/{project}/memory", {"text": "planted"}),
    ("put", "/api/projects/{project}/memory/{memory}", {"text": "changed"}),
    ("delete", "/api/projects/{project}/memory/{memory}", None),
    ("post", "/api/projects/{project}/memory/{memory}/pin", {"pinned": True}),
    ("get", "/api/projects/{project}/documents", None),
    ("get", "/api/projects/{project}/documents/{document}/text", None),
    ("get", "/api/projects/{project}/documents/{document}/passage?start=0&end=5", None),
    ("get", "/api/projects/{project}/documents/{document}/file", None),
    ("delete", "/api/projects/{project}/documents/{document}", None),
    ("get", "/api/chat/sessions/{session}/project?to=", None),
    ("put", "/api/chat/sessions/{session}/project", {"project_id": ""}),
    ("post", "/api/chat/sessions", {"project_id": "{project}"}),
]


def test_another_account_reaches_nothing_in_a_project(app, sam, kim, endpoint, model):
    alpha = new_project(sam, "Alpha", "Sam only.")
    document = upload(sam, f"/api/projects/{alpha}/documents", "plan.txt", SECRET)
    memory = sam.post(f"/api/projects/{alpha}/memory", json={"text": SECRET}).json()["id"]
    ids = {"project": alpha, "document": document, "memory": memory, "session": new_chat(sam, alpha)}
    signed_out = TestClient(app, base_url="https://testserver", headers=HEADERS)
    for method, path, body in FOREIGN_REQUESTS:
        url = path.format(**ids)
        sent = {"json": {k: v.format(**ids) if isinstance(v, str) else v for k, v in body.items()}} if body else {}
        for client, status in ((kim, 404), (signed_out, 401)):
            reply = getattr(client, method)(url, **sent)
            assert reply.status_code == status, f"{method} {url} -> {reply.status_code}"
    own_chat = new_chat(kim)
    assert kim.put(f"/api/chat/sessions/{own_chat}/project", json={"project_id": alpha}).status_code == 404
    assert say(kim, endpoint, "hello", project_id=alpha).status_code == 404
    with open(os.path.join(account_dir(sam), "projects", alpha, "memory.json"), "rb") as file:
        assert b"planted" not in file.read()
    assert kim.get("/api/projects").json()["projects"] == []
    assert signed_out.get("/api/projects").status_code == 401
    assert signed_out.post("/api/projects", json={"name": "x"}).status_code == 401
    assert signed_out.post(f"/api/projects/{alpha}/documents", files={"file": ("a.txt", b"a")}).status_code == 401
    assert model.asked == []


def test_data_from_before_projects_opens_unchanged_and_can_be_opened_again(sam):
    directory = account_dir(sam)
    os.makedirs(directory, exist_ok=True)
    old = {
        "chat_sessions.json": [{"id": "0123456789ab", "title": "Old", "messages": [{"role": "user", "content": "hi"}],
                                "folder_id": "", "created": "2025-01-01T00:00:00+00:00",
                                "updated": "2025-01-01T00:00:00+00:00"}],
        "memory.json": [{"id": "abcdefabcdef", "text": "I like tea"}],
    }
    for name, content in old.items():
        with open(os.path.join(directory, name), "w", encoding="utf-8") as file:
            json.dump(content, file)

    def read_all():
        return (sam.get("/api/chat/sessions/0123456789ab").json(), account_memory(sam),
                sam.get("/api/projects").json())

    first = read_all()
    assert first == read_all()
    assert (first[0]["title"], first[0]["project_id"], first[1], first[2]) == ("Old", "", ["I like tea"],
                                                                               {"projects": []})
    for name, content in old.items():
        with open(os.path.join(directory, name), encoding="utf-8") as file:
            assert json.load(file) == content


def test_a_project_needs_a_name_and_bounded_instructions(sam):
    assert sam.post("/api/projects", json={"name": "   "}).status_code == 400
    too_long = "x" * (routes.MAX_SYSTEM_PROMPT_CHARS + 1)
    assert sam.post("/api/projects", json={"name": "A", "instructions": too_long}).status_code == 422
    alpha = new_project(sam, "Alpha", "first")
    assert sam.put(f"/api/projects/{alpha}", json={"name": "Renamed"}).status_code == 200
    assert sam.get("/api/projects").json()["projects"][0]["instructions"] == "first"


WAIT_SECONDS = 10
POLL_SECONDS = 0.02


class Pause:

    def __init__(self, result=None):
        self.reached, self.leave, self.result = threading.Event(), threading.Event(), result

    async def __call__(self, *args, **kwargs):
        self.reached.set()
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.leave.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(POLL_SECONDS)
        return self.result


@pytest.fixture
def live(app):
    with TestClient(app, base_url="https://testserver", headers=HEADERS, raise_server_exceptions=False) as client:
        assert client.post("/api/auth/login", json={"email": "sam@example.com", "password": PASSWORD}).status_code == 200
        yield client


def pause_at(monkeypatch, stage):
    pause = Pause()
    holder, name = {"connection check": (routes, "_require_connection_up"),
                    "content check": (routes.screen_checks, "declined_request")}[stage]
    monkeypatch.setattr(holder, name, pause)
    return pause


def say_in_thread(*args, **kwargs):
    answer = {}
    asking = threading.Thread(target=lambda: answer.update(reply=say(*args, **kwargs)))
    asking.start()
    return asking, answer


@pytest.fixture
def paused_reply(live, monkeypatch):
    begun = []

    def begin(stage, *args, **kwargs):
        pause = pause_at(monkeypatch, stage)
        asking, answer = say_in_thread(live, *args, **kwargs)
        begun.append((pause, asking))
        assert pause.reached.wait(WAIT_SECONDS)
        return pause, asking, answer

    yield begin
    for pause, asking in begun:
        pause.leave.set()
        asking.join(WAIT_SECONDS)


def told_when_the_chat_was_asked_for(monkeypatch):
    asked_for = threading.Event()
    hold_chat = routes.reply_runs.hold_chat

    def hold_and_tell(*args, **kwargs):
        try:
            return hold_chat(*args, **kwargs)
        finally:
            asked_for.set()

    monkeypatch.setattr(routes.reply_runs, "hold_chat", hold_and_tell)
    return asked_for


def move(client, session, project_id):
    return client.put(f"/api/chat/sessions/{session}/project", json={"project_id": project_id})


def held_for_a_reply(session):
    return routes.reply_runs.chat_is_busy(auth_routes.users.find_by_email("sam@example.com").id, session)


@pytest.mark.parametrize("stage", ["connection check", "content check"])
@pytest.mark.parametrize("change", ["move in", "move out", "delete"])
def test_a_chat_keeps_its_project_from_the_first_check_until_the_reply_ends(live, endpoint, model, paused_reply,
                                                                            stage, change):
    alpha = new_project(live, "Alpha")
    session = new_chat(live, "" if change == "move in" else alpha)
    model.calls = [("manage_memory", {"action": "add", "text": SECRET})]
    pause, asking, answer = paused_reply(stage, endpoint, "go", session, enabled_builtin_tools=["manage_memory"])

    def attempt():
        if change == "delete":
            return live.delete(f"/api/projects/{alpha}?chats=keep")
        return move(live, session, alpha if change == "move in" else "")

    during = attempt()
    pause.leave.set()
    asking.join(WAIT_SECONDS)
    assert during.status_code == 409 and "reply is already being written" in during.json()["detail"]
    assert answer["reply"].status_code == 200
    assert project_memory(live, alpha) == ([] if change == "move in" else [SECRET])
    assert account_memory(live) == ([SECRET] if change == "move in" else [])
    assert attempt().status_code == 200


def test_two_replies_cannot_both_pass_the_checks_in_one_chat(live, endpoint, model, paused_reply, monkeypatch):
    session = new_chat(live, new_project(live, "Alpha"))
    pause, asking, answer = paused_reply("content check", endpoint, "first", session)
    remembered = say(live, endpoint, "remember: tea", session)
    asked_for = told_when_the_chat_was_asked_for(monkeypatch)
    asking_again, second = say_in_thread(live, endpoint, "second", session)
    assert asked_for.wait(WAIT_SECONDS)
    pause.leave.set()
    for thread in (asking, asking_again):
        thread.join(WAIT_SECONDS)
    assert (remembered.status_code, second["reply"].status_code) == (200, 409)
    assert "noted" in answer["reply"].text
    assert say(live, endpoint, "hello", session).status_code == 200


def fail_with(error):
    async def failing(*args, **kwargs):
        raise error
    return failing


async def declined(*args, **kwargs):
    return "not that"


REPLIES_THAT_NEVER_RUN = {
    "connection down": (routes, "_require_connection_up", fail_with(HTTPException(503, "down")), 503),
    "early crash": (routes, "_require_connection_up", fail_with(RuntimeError("boom")), 500),
    "crash in the checks": (routes.screen_checks, "declined_request", fail_with(RuntimeError("boom")), 500),
    "declined": (routes.screen_checks, "declined_request", declined, 200),
}


@pytest.mark.parametrize("case", [*REPLIES_THAT_NEVER_RUN, "too many replies"])
def test_a_reply_that_never_runs_does_not_leave_the_chat_locked(live, endpoint, model, monkeypatch, case):
    alpha = new_project(live, "Alpha")
    session = new_chat(live, alpha)
    if case == "too many replies":
        monkeypatch.setattr(routes.reply_runs, "max_running", 0)
        status = 429
    else:
        holder, name, stand_in, status = REPLIES_THAT_NEVER_RUN[case]
        monkeypatch.setattr(holder, name, stand_in)
    assert say(live, endpoint, "go", session).status_code == status
    assert not held_for_a_reply(session)
    assert move(live, session, "").status_code == 200


def test_stopping_a_reply_during_the_checks_frees_the_chat_at_once(live, endpoint, model, paused_reply):
    alpha = new_project(live, "Alpha")
    session = new_chat(live, alpha)
    model.calls = [("manage_memory", {"action": "add", "text": SECRET})]
    pause, asking, _ = paused_reply("content check", endpoint, "go", session, enabled_builtin_tools=["manage_memory"],
                                    turn_id="t1")
    live.post("/api/chat/turns/t1/stop")
    assert move(live, session, "").status_code == 200
    routes.reply_runs._stopped_turns.clear()
    pause.leave.set()
    asking.join(WAIT_SECONDS)
    assert model.asked == []
    assert project_memory(live, alpha) == account_memory(live) == []


@pytest.mark.parametrize("leaving", ["page closes", "request cancelled"])
def test_a_page_that_goes_away_during_the_checks_does_not_leave_the_chat_locked(sam, endpoint, model, monkeypatch,
                                                                                leaving):
    session = new_chat(sam, new_project(sam, "Alpha"))
    body = routes.ChatBody(endpoint_id=endpoint.id, model=MODEL, messages=[{"role": "user", "content": "go"}],
                           session_id=session)
    stage = "content check" if leaving == "page closes" else "connection check"
    pause = pause_at(monkeypatch, stage)
    monkeypatch.setattr(routes, "CHECKS_GRACE_SECONDS", POLL_SECONDS)

    async def leave_early():
        asking = asyncio.ensure_future(routes.chat_stream_endpoint(body, SimpleNamespace(cookies={}, headers={})))
        while not pause.reached.is_set():
            await asyncio.sleep(POLL_SECONDS)
        assert held_for_a_reply(session)
        if leaving == "page closes":
            beats = (await asking).body_iterator
            assert await anext(beats) == routes.HEARTBEAT_LINE
            assert held_for_a_reply(session)
            await beats.aclose()
            assert held_for_a_reply(session)
            pause.leave.set()
        else:
            asking.cancel()
        await asyncio.wait({asking})
        deadline = time.monotonic() + WAIT_SECONDS
        while held_for_a_reply(session) and time.monotonic() < deadline:
            await asyncio.sleep(POLL_SECONDS)
        assert not held_for_a_reply(session)

    with user_data.run_as(auth_routes.users.find_by_email("sam@example.com").id):
        asyncio.run(leave_early())
    assert len(model.asked) == (1 if leaving == "page closes" else 0)


def without_empty_folders(client, project_id):
    os.rmdir(project_dir(client, project_id))
    os.rmdir(os.path.dirname(project_dir(client, project_id)))


def test_a_project_restored_without_its_empty_folder_still_takes_files_and_memory(live, endpoint, model):
    writes = {
        "command": lambda alpha: say(live, endpoint, f"remember: {SECRET}", new_chat(live, alpha)),
        "panel": lambda alpha: live.post(f"/api/projects/{alpha}/memory", json={"text": SECRET}),
        "upload": lambda alpha: live.post(f"/api/projects/{alpha}/documents", files={"file": ("a.txt", SECRET.encode())}),
    }
    for name, write in writes.items():
        alpha = new_project(live, name)
        without_empty_folders(live, alpha)
        assert project_memory(live, alpha) == []
        assert write(alpha).status_code == 200, name
        documents = live.get(f"/api/projects/{alpha}/documents").json()["documents"]
        assert (len(project_memory(live, alpha)), len(documents)) == ((0, 1) if name == "upload" else (1, 0))
        live.delete(f"/api/projects/{alpha}?chats=delete")


def test_a_late_write_does_not_bring_a_deleted_project_back(sam):
    alpha = new_project(sam, "Alpha")
    directory = project_dir(sam, alpha)
    with user_data.run_as(sam.get("/api/auth/me").json()["id"]):
        stores = routes.projects.stores(alpha)
        assert sam.delete(f"/api/projects/{alpha}?chats=keep").status_code == 200
        for write in (lambda: stores.memory.add(SECRET), lambda: stores.documents.add("a.txt", SECRET.encode())):
            with pytest.raises(ValueError, match="deleted"):
                write()
    assert not os.path.exists(directory)


@pytest.fixture
def listed(monkeypatch, endpoint):
    names = ["Arty", MODEL]

    async def usable():
        return [{"id": name, "endpoint_id": endpoint.id} for name in names]

    monkeypatch.setattr(routes, "_usable_models", usable)
    monkeypatch.setattr(routes, "_is_outside", lambda model: False)
    monkeypatch.setattr(config, "task_model", "")
    return names


def ask_auto(client, endpoint, text, session):
    return say(client, endpoint, text, session, endpoint_id="auto", model="auto")


@pytest.mark.parametrize("text", ["what is the weather", "search the web for tea"])
@pytest.mark.parametrize("main", ["", "Arty"])
def test_auto_leaves_models_with_their_own_memory_out_of_a_project_chat(sam, endpoint, model, listed, monkeypatch,
                                                                        text, main):
    monkeypatch.setattr(config, "task_model", main)
    alpha = new_project(sam, "Alpha")
    answered = ask_auto(sam, endpoint, text, new_chat(sam, alpha))
    assert answered.status_code == 200, answered.text
    assert f'"model": "{MODEL}"' in answered.text and "noted" in answered.text
    assert '"model": "Arty"' in ask_auto(sam, endpoint, text, new_chat(sam)).text


def test_auto_leaves_out_every_model_on_the_arty_connection(sam, endpoint, model, listed, monkeypatch):
    arty = routes.endpoints.add("https://arty.example.com/v1", kind="api-key")

    async def usable():
        return [{"id": "renamed", "endpoint_id": arty.id}, {"id": MODEL, "endpoint_id": endpoint.id}]

    monkeypatch.setattr(routes, "_usable_models", usable)
    monkeypatch.setattr(routes, "_arty_connection", lambda: arty)
    answered = ask_auto(sam, endpoint, "hello", new_chat(sam, new_project(sam, "Alpha")))
    assert answered.status_code == 200 and f'"model": "{MODEL}"' in answered.text


def test_auto_says_plainly_when_a_project_chat_has_no_model_left(sam, endpoint, model, listed):
    listed.remove(MODEL)
    refused = ask_auto(sam, endpoint, "what is the weather", new_chat(sam, new_project(sam, "Alpha")))
    assert refused.status_code == 503
    assert refused.json()["detail"] == routes.PROJECT_HAS_NO_AUTO_MODEL
    assert "own memory" in refused.json()["detail"] and "move the chat out" in refused.json()["detail"]


def test_an_unreadable_project_list_is_kept_and_its_chats_can_be_moved_out(sam, endpoint, model):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha)
    say(sam, endpoint, f"remember: {SECRET}", session)
    path = os.path.join(account_dir(sam), "projects.json")
    with open(path, "w", encoding="utf-8") as file:
        file.write("{broken")
    assert sam.get("/api/projects").json() == {"projects": [], "list_was_damaged": True}
    refused = say(sam, endpoint, "hello", session)
    assert refused.status_code == 404
    assert "could not be read" in refused.json()["detail"] and "move this chat out" in refused.json()["detail"]
    kept = [name for name in os.listdir(account_dir(sam)) if name.startswith("projects.json.unreadable-")]
    with open(os.path.join(account_dir(sam), kept[0]), encoding="utf-8") as file:
        assert file.read() == "{broken"
    note = sam.get(f"/api/chat/sessions/{session}/project?to=").json()["note"]
    assert "can't be found" in note and "stays in your account memory" not in note
    assert move(sam, session, "").json()["note"] == note
    assert say(sam, endpoint, "hello", session).status_code == 200
    assert account_memory(sam) == [] and os.path.exists(os.path.join(project_dir(sam, alpha), "memory.json"))


def test_a_project_missing_for_another_reason_does_not_blame_a_damaged_file(sam, endpoint, model):
    alpha = new_project(sam, "Alpha")
    session = new_chat(sam, alpha)
    with open(os.path.join(account_dir(sam), "projects.json"), "w", encoding="utf-8") as file:
        file.write("[]")
    refused = say(sam, endpoint, "hello", session).json()["detail"]
    assert "could not be read" not in refused and "move this chat out" in refused


@pytest.mark.parametrize("command, args", [("mcp-server-memory", []), ("C:/tools/mcp-server-memory.cmd", ["--quiet"])])
def test_a_shared_memory_server_started_by_its_command_is_left_out_too(sam, endpoint, model, monkeypatch, command, args):
    memory_server = routes.mcp_servers.add(name="Facts", command=command, args=args)
    offered = []
    monkeypatch.setattr(routes.mcp_manager, "is_connected", lambda server_id: True)
    monkeypatch.setattr(agent_loop.mcp_manager, "get_all_openai_schemas",
                        lambda server_ids: offered.append(set(server_ids)) or [])
    say(sam, endpoint, "hello", new_chat(sam, new_project(sam, "Alpha")), enabled_mcp_servers=[memory_server.id, "other"])
    assert offered[-1] == {"other"}


def test_a_save_based_on_an_older_version_of_the_project_is_refused(sam):
    alpha = new_project(sam, "Alpha", "first")
    url = f"/api/projects/{alpha}"
    opened = sam.get("/api/projects").json()["projects"][0]["version"]
    saved = sam.put(url, json={"name": "Alpha", "instructions": "tab one", "version": opened})
    assert saved.status_code == 200
    refused = sam.put(url, json={"name": "Alpha", "instructions": "tab two", "version": opened})
    assert refused.status_code == 409 and "changed somewhere else" in refused.json()["detail"]
    assert sam.put(url, json={"name": "Alpha", "instructions": "first", "version": opened}).status_code == 409
    again = sam.put(url, json={"name": "Alpha", "instructions": "tab one", "version": opened})
    assert (again.status_code, again.json().get("version")) == (200, saved.json()["version"])
    now = sam.get("/api/projects").json()["projects"][0]
    assert (now["instructions"], now["version"]) == ("tab one", saved.json()["version"])
    assert sam.put(url, json={"instructions": "tab one again", "version": saved.json()["version"]}).status_code == 200


def test_a_project_chat_is_not_compacted_by_a_model_with_its_own_memory(sam, endpoint, model, monkeypatch):
    messages = [{"role": role, "content": f"{SECRET} {number}"} for number in range(6) for role in ("user", "assistant")]
    asked = []

    async def summarise(*args, **kwargs):
        asked.append(args)
        return "a summary"

    monkeypatch.setattr(agent_loop, "run_chat_collected", summarise)
    monkeypatch.setattr(routes, "_brings_own_tools", lambda name: name == MODEL)
    pick = {"endpoint_id": endpoint.id, "model": MODEL}
    inside = new_chat(sam, new_project(sam, "Alpha"), messages=messages)
    refused = sam.post(f"/api/chat/sessions/{inside}/compact", json=pick)
    assert refused.status_code == 409 and refused.json()["detail"] == routes.PROJECT_OWN_MEMORY_REFUSAL
    assert asked == []
    assert sam.post(f"/api/chat/sessions/{new_chat(sam, messages=messages)}/compact", json=pick).status_code == 200


def test_the_context_view_leaves_the_shared_memory_server_out_of_project_chats(sam, endpoint, monkeypatch):
    memory_server = routes.mcp_servers.add(name="Memory", command="mcp-server-memory", args=[])
    counted = []
    monkeypatch.setattr(routes.mcp_manager, "get_all_openai_schemas", lambda ids: counted.append(set(ids)) or [])
    pick = {"endpoint_id": endpoint.id, "model": MODEL, "enabled_mcp_servers": [memory_server.id, "other"]}
    for project_id, expected in ((new_project(sam, "Alpha"), {"other"}), ("", {memory_server.id, "other"})):
        assert sam.post(f"/api/chat/sessions/{new_chat(sam, project_id)}/context", json=pick).status_code == 200
        assert counted[-1] == expected


def test_remember_for_my_account_is_an_ordinary_message_outside_a_project(sam, endpoint, model):
    assert "noted" in say(sam, endpoint, "remember for my account: I like tea", new_chat(sam)).text
    assert len(model.asked) == 1 and account_memory(sam) == []


@pytest.mark.parametrize("listing", ["not listed", "on the arty connection"])
def test_auto_in_a_project_ignores_a_main_model_with_its_own_memory(sam, endpoint, model, listed, monkeypatch, listing):
    arty = routes.endpoints.add("https://arty.example.com/v1", kind="api-key")
    main, usable = ("Arty", []) if listing == "not listed" else ("renamed", [{"id": "renamed", "endpoint_id": arty.id}])

    async def usable_models():
        return [*usable, {"id": MODEL, "endpoint_id": endpoint.id}]

    monkeypatch.setattr(routes, "_usable_models", usable_models)
    monkeypatch.setattr(routes, "_arty_connection", lambda: arty)
    monkeypatch.setattr(config, "task_model", main)
    answered = ask_auto(sam, endpoint, "hello", new_chat(sam, new_project(sam, "Alpha")))
    assert answered.status_code == 200 and f'"model": "{MODEL}"' in answered.text


def test_project_memory_and_files_answer_plainly_to_empty_text_and_unknown_ids(sam):
    url = f"/api/projects/{new_project(sam, 'Alpha')}"
    assert sam.post(f"{url}/memory", json={"text": "  "}).status_code == 400
    unknown = f"{url}/memory/0123456789ab"
    assert sam.put(unknown, json={"text": "x"}).status_code == 404
    assert sam.post(f"{unknown}/pin", json={"pinned": True}).status_code == 404
    assert sam.delete(unknown).status_code == 404
    assert sam.delete(f"{url}/documents/0123456789ab").status_code == 404


def test_moving_a_chat_away_from_a_model_with_its_own_memory_says_that_memory_stays(sam, endpoint, monkeypatch):
    session = new_chat(sam)
    sam.put(f"/api/chat/sessions/{session}", json={"endpoint_id": endpoint.id, "model": MODEL})
    url = f"/api/chat/sessions/{session}/project?to={new_project(sam, 'Alpha')}"
    assert project_routes.OWN_MEMORY_STAYS not in sam.get(url).json()["note"]
    monkeypatch.setattr(routes, "_brings_own_tools", lambda name: name == MODEL)
    assert project_routes.OWN_MEMORY_STAYS in sam.get(url).json()["note"]


def test_only_a_project_id_can_name_a_project_folder(tmp_path):
    store = ProjectStore(str(tmp_path))
    for name in ("", "..", "../0123456789ab", "0123456789ab/.."):
        with pytest.raises(ValueError):
            store.stores(name)


def test_damaged_entries_in_the_project_list_are_passed_over(sam):
    alpha = new_project(sam, "Alpha")
    path = os.path.join(account_dir(sam), "projects.json")
    with open(path, encoding="utf-8") as file:
        entries = json.load(file)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(["text", {"id": alpha}, {"id": "../../other", "name": "Outside"}, *entries], file)
    assert [p["id"] for p in sam.get("/api/projects").json()["projects"]] == [alpha]


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_the_model_is_told_that_account_memory_needs_approval(tmp_path, action):
    for name in ("project", "account"):
        (tmp_path / name).mkdir()
    ctx = project_context(tmp_path, None)
    entry = ctx.account_memory.add("I like tea")
    result = asyncio.run(builtin_tools.call_builtin_tool(
        "manage_memory", {"action": action, "memory_id": entry.id, "text": "I like coffee"}, ctx))
    assert "account memory" in result and "approval" in result
    assert [e.text for e in ctx.account_memory.list()] == ["I like tea"]


def test_an_account_memory_too_long_to_show_for_approval_is_refused(tmp_path):
    (tmp_path / "account").mkdir()
    ctx = project_context(tmp_path, asyncio.Queue())
    text = "x" * (builtin_tools.MAX_APPROVAL_SUMMARY_CHARS + 1)
    result = asyncio.run(asyncio.wait_for(builtin_tools.call_builtin_tool(
        "manage_memory", {"action": "add", "text": text, "scope": "account"}, ctx), WAIT_SECONDS))
    assert "too long" in result
    assert ctx.events.empty() and ctx.account_memory.list() == []


PLAN_PAGES = [paragraph("harbour")], [paragraph("orchard"), paragraph("quarry")]


def upload_plan(client, url):
    reply = client.post(url, files={"file": ("plan.pdf", pdf_of(*PLAN_PAGES), "application/pdf")})
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def cited_from_chat(client, endpoint, model, session):
    model.calls = [("search_documents", {"query": "orchard ledger record"})]
    said = say(client, endpoint, "go", session, enabled_builtin_tools=["search_documents"])
    events = [json.loads(line[len("data: "):]) for line in said.text.splitlines() if line.startswith("data: {")]
    sources = [source for event in events for source in event.get("sources", [])]
    return json.loads(model.tool_results()[-1]), sources


def passage_url(project_id, source):
    documents = f"/api/projects/{project_id}/documents" if project_id else "/api/documents"
    return f"{documents}/{source['document_id']}/passage?start={source['start']}&end={source['end']}"


def test_a_project_chat_numbers_passages_of_the_project_and_of_the_account(sam, endpoint, model):
    alpha = new_project(sam, "Alpha")
    in_project = upload_plan(sam, f"/api/projects/{alpha}/documents")
    in_account = upload(sam, "/api/documents", "notes.txt", paragraph("orchard", 5))
    passages, sources = cited_from_chat(sam, endpoint, model, new_chat(sam, alpha))
    shown = {p["document_id"]: p for p in passages if "orchard" in p["text"]}
    assert (shown[in_project]["scope"], shown[in_project]["page"]) == ("project", 2)
    assert shown[in_account]["scope"] == "account"
    assert all("project_id" not in passage for passage in passages)
    by_number = {source["n"]: source for source in sources}
    assert sorted(by_number) == sorted(p["source"] for p in passages)
    for document, project_id in ((in_project, alpha), (in_account, "")):
        source = by_number[shown[document]["source"]]
        assert source.get("project_id", "") == project_id
        held = sam.get(passage_url(project_id, source))
        assert held.status_code == 200 and held.json()["text"] == source["text"]


def test_a_cited_passage_and_pdf_open_only_through_their_own_project(sam, kim, endpoint, model):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    document = upload_plan(sam, f"/api/projects/{alpha}/documents")
    session = new_chat(sam, alpha)
    passages, sources = cited_from_chat(sam, endpoint, model, session)
    source = next(s for s in sources if s["n"] == passage_of(passages, "orchard")["source"])
    held = sam.get(passage_url(alpha, source)).json()
    assert (held["text"], held["page"], held["pdf"]) == (source["text"], 2, True)
    kept = sam.get(f"/api/projects/{alpha}/documents/{document}/file")
    assert kept.content.startswith(b"%PDF") and kept.headers["cache-control"] == "private, no-store"
    assert kept.headers["x-frame-options"] == "SAMEORIGIN"

    kims = new_project(kim, "Kim's")
    for client, project_id in ((sam, beta), (sam, ""), (sam, "0123456789ab"), (kim, alpha), (kim, kims), (kim, "")):
        documents = f"/api/projects/{project_id}/documents" if project_id else "/api/documents"
        assert client.get(passage_url(project_id, source)).status_code == 404
        assert client.get(f"{documents}/{document}/file").status_code == 404

    assert move(sam, session, beta).status_code == 200
    assert sam.get(passage_url(alpha, source)).json()["text"] == source["text"]
    assert sam.delete(f"/api/projects/{alpha}/documents/{document}").status_code == 200
    assert sam.get(passage_url(alpha, source)).status_code == 404


def bytes_under(directory):
    return sum(os.path.getsize(os.path.join(root, name)) for root, _, names in os.walk(directory) for name in names)


def kept_copies(directory):
    folder = os.path.join(directory, "document_files")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_the_copies_of_a_project_s_document_are_kept_with_the_project_and_leave_with_it(sam):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    first, second = (upload_plan(sam, f"/api/projects/{alpha}/documents") for _ in range(2))
    other = upload_plan(sam, f"/api/projects/{beta}/documents")
    of_first, of_second, of_other = ([f"{document}.json", f"{document}.pdf"] for document in (first, second, other))
    assert kept_copies(project_dir(sam, alpha)) == sorted(of_first + of_second)
    assert kept_copies(account_dir(sam)) == []
    assert sam.delete(f"/api/projects/{alpha}/documents/{first}").status_code == 200
    assert kept_copies(project_dir(sam, alpha)) == of_second
    assert sam.delete(f"/api/projects/{alpha}?chats=keep").status_code == 200
    assert not os.path.exists(project_dir(sam, alpha))
    assert kept_copies(project_dir(sam, beta)) == of_other


def test_the_copies_of_a_project_s_document_count_once_toward_the_account_s_limit(sam, monkeypatch):
    alpha = new_project(sam, "Alpha")
    upload_plan(sam, f"/api/projects/{alpha}/documents")
    used = bytes_under(project_dir(sam, alpha))
    more = b"harbour notes. " * 100
    needed = []
    monkeypatch.setattr(routes, "require_room", lambda path, size, reserve, what: needed.append(size))
    monkeypatch.setattr(routes, "MIB", 1)
    monkeypatch.setattr(config, "max_document_mb", len(more))
    for url in ("/api/documents", f"/api/projects/{alpha}/documents"):
        monkeypatch.setattr(config, "max_documents_mb", used + len(more) - 1)
        assert sam.post(url, files={"file": ("more.txt", more)}).status_code == 413
        monkeypatch.setattr(config, "max_documents_mb", used + len(more))
        added = sam.post(url, files={"file": ("more.txt", more)})
        assert added.status_code == 200
        assert sam.delete(f"{url}/{added.json()['id']}").status_code == 200
        used = bytes_under(project_dir(sam, alpha)) + os.path.getsize(os.path.join(account_dir(sam), "documents.json"))
    assert set(needed) == {len(more) * 3}


def test_a_stored_project_document_fits_the_disk_space_asked_for_it(sam):
    alpha = new_project(sam, "Alpha")
    raw = "\n\n".join(paragraph(f"topic{number}") for number in range(200)).encode()
    assert sam.post(f"/api/projects/{alpha}/documents", files={"file": ("long.txt", raw)}).status_code == 200
    stored = bytes_under(project_dir(sam, alpha))
    assert 2 * len(raw) < stored <= routes.DOCUMENT_STORAGE_FACTOR * len(raw)


def test_moving_a_chat_leaves_every_document_where_it_was(sam, endpoint, model):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    upload_plan(sam, f"/api/projects/{alpha}/documents")
    upload_plan(sam, "/api/documents")
    session = new_chat(sam, alpha)

    def folders():
        return [kept_copies(folder) for folder in (account_dir(sam), project_dir(sam, alpha), project_dir(sam, beta))]

    before = folders()
    assert [len(names) for names in before] == [2, 2, 0]
    for target, readable in ((beta, {"account"}), ("", {None}), (alpha, {"project", "account"})):
        assert move(sam, session, target).status_code == 200
        passages, _ = cited_from_chat(sam, endpoint, model, session)
        assert {passage.get("scope") for passage in passages} == readable
        assert folders() == before
    assert sam.delete(f"/api/chat/sessions/{session}").status_code == 200
    assert folders() == before


def test_a_project_deleted_during_an_upload_leaves_nothing_behind(sam, monkeypatch):
    alpha = new_project(sam, "Alpha")
    directory = project_dir(sam, alpha)
    keep = ProjectFiles._keep_original

    def delete_after_keeping(store, *args):
        keep(store, *args)
        assert kept_copies(directory)
        assert routes.projects.delete(alpha)

    monkeypatch.setattr(ProjectFiles, "_keep_original", delete_after_keeping)
    refused = sam.post(f"/api/projects/{alpha}/documents", files={"file": ("plan.pdf", pdf_of(*PLAN_PAGES))})
    assert refused.status_code == 400 and "deleted" in refused.json()["detail"]
    assert not os.path.exists(directory)


def test_a_backup_brings_back_the_pdf_a_project_reply_cites(sam, endpoint, model, monkeypatch):
    alpha = new_project(sam, "Alpha")
    document = upload_plan(sam, f"/api/projects/{alpha}/documents")
    passages, sources = cited_from_chat(sam, endpoint, model, new_chat(sam, alpha))
    source = next(s for s in sources if s["n"] == passage_of(passages, "orchard")["source"])
    with monkeypatch.context() as patch:
        patch.setattr(routes.tempfile, "TemporaryFile", lambda dir=None: io.BytesIO())
        archive = sam.get("/api/backup").content
    assert sam.delete(f"/api/projects/{alpha}?chats=keep").status_code == 200
    assert sam.get(passage_url(alpha, source)).status_code == 404
    assert sam.post("/api/restore", files={"file": ("backup.zip", archive)}).status_code == 200
    assert sam.get(passage_url(alpha, source)).json()["text"] == source["text"]
    assert sam.get(f"/api/projects/{alpha}/documents/{document}/file").content.startswith(b"%PDF")


def test_deleting_an_account_removes_the_copies_its_projects_keep(sam, kim):
    alpha = new_project(kim, "Alpha")
    upload_plan(kim, f"/api/projects/{alpha}/documents")
    directory, user_id = project_dir(kim, alpha), kim.get("/api/auth/me").json()["id"]
    assert len(kept_copies(directory)) == 2
    assert sam.delete(f"/api/auth/users/{user_id}").status_code == 200
    assert not os.path.exists(directory) and not os.path.exists(os.path.dirname(os.path.dirname(directory)))


@pytest.mark.parametrize("damage", [{"name": None}, {"name": 7}, {"instructions": ["x"]}, {"created": None}])
def test_a_project_with_a_damaged_field_is_still_listed_and_can_be_repaired(sam, endpoint, model, damage):
    alpha, beta = new_project(sam, "Alpha"), new_project(sam, "Beta")
    sam.post(f"/api/projects/{alpha}/memory", json={"text": SECRET})
    path = os.path.join(account_dir(sam), "projects.json")
    with open(path, encoding="utf-8") as file:
        entries = json.load(file)
    with open(path, "w", encoding="utf-8") as file:
        json.dump([{**entry, **damage} if entry["id"] == alpha else entry for entry in entries], file)
    listed = sam.get("/api/projects")
    assert listed.status_code == 200
    names = {project["id"]: project["name"] for project in listed.json()["projects"]}
    assert names == {alpha: "Unnamed project" if "name" in damage else "Alpha", beta: "Beta"}
    assert say(sam, endpoint, "hello", new_chat(sam, alpha)).status_code == 200
    assert sam.put(f"/api/projects/{alpha}", json={"name": "Mended", "instructions": "Be brief."}).status_code == 200
    mended = next(p for p in sam.get("/api/projects").json()["projects"] if p["id"] == alpha)
    assert (mended["name"], mended["instructions"]) == ("Mended", "Be brief.")
    assert project_memory(sam, alpha) == [SECRET]


@pytest.fixture
def locked_project_list(monkeypatch):
    def lock(path):
        def refusing(name, *args, **kwargs):
            if os.path.abspath(name) == os.path.abspath(path):
                raise PermissionError(13, "Permission denied", name)
            return open(name, *args, **kwargs)

        monkeypatch.setattr(atomic_io, "open", refusing, raising=False)

    yield lock
    atomic_io._unopenable_stores.clear()


def test_a_project_list_that_cannot_be_opened_is_reported_and_left_alone(live, endpoint, model, monkeypatch,
                                                                        locked_project_list):
    alpha = new_project(live, "Alpha")
    session = new_chat(live, alpha)
    path = os.path.join(account_dir(live), "projects.json")
    with open(path, "rb") as file:
        before = file.read()
    locked_project_list(path)
    listed = live.get("/api/projects")
    assert (listed.status_code, listed.json()) == (200, {"projects": [], "list_was_damaged": True})
    refused = say(live, endpoint, "hello", session)
    assert refused.status_code == 404 and "could not be read" in refused.json()["detail"]
    assert live.post("/api/documents", files={"file": ("a.txt", b"tea")}).status_code == 200
    for method, url in (("post", "/api/projects"), ("put", f"/api/projects/{alpha}")):
        answer = getattr(live, method)(url, json={"name": "Beta"})
        assert answer.status_code == 503 and answer.json()["detail"] == atomic_io.STORE_PROBLEM_FOR_USERS
    assert live.delete(f"/api/projects/{alpha}?chats=delete").status_code == 404
    monkeypatch.undo()
    with open(path, "rb") as file:
        assert file.read() == before
    assert os.listdir(os.path.dirname(path)).count("projects.json") == 1
