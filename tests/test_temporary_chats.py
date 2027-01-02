import asyncio
import logging
import os
import sys
import time
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import builtin_tools
import chat_stream
import routes
import screen_look
import server_events
import shell_tool
import test_steps_in_chats
import user_data
import work_scope
from test_steps_in_chats import ask, calls, login, says, sse

app = test_steps_in_chats.app
endpoint = test_steps_in_chats.endpoint
model_server = test_steps_in_chats.model_server
model_answers = test_steps_in_chats.model_answers

PNG = b"\x89PNG fake image bytes"
CHAT, OTHER_CHAT = "a" * 32, "b" * 32
DAY = 24 * 3600


@pytest.fixture
def client(app):
    return login(app, "admin@example.com")


def upload(client, temporary_chat=""):
    response = client.post("/api/attachments", files={"file": ("holiday.png", PNG, "image/png")},
                           data={"temporary_chat": temporary_chat} if temporary_chat else None)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def is_kept(client, attachment_id):
    return client.get(f"/api/attachments/{attachment_id}").status_code == 200


def end(client, chat):
    return client.delete(f"/api/chat/temporary/{chat}")


@pytest.fixture
def every_tool(monkeypatch):
    monkeypatch.setattr(routes, "_tool_tier", lambda endpoint, model: "full")


def make_a_document(client, endpoint, model_answers, **more):
    model_answers["answers"] = [
        sse(calls("generate_document", {"format": "md", "filename": "plan", "content": "the secret plan"})), sse(says("Made."))]
    ask(client, endpoint, enabled_builtin_tools=["generate_document"], **more)
    return client.get("/api/generated").json()["files"]


def test_an_upload_of_a_temporary_chat_is_gone_when_the_chat_ends(client):
    temporary, other, saved = upload(client, CHAT), upload(client, OTHER_CHAT), upload(client)
    assert is_kept(client, temporary)
    assert end(client, CHAT).json() == {"removed": 1}
    assert [is_kept(client, kept) for kept in (temporary, other, saved)] == [False, True, True]
    assert end(client, CHAT).json() == {"removed": 0}


def test_a_file_attached_before_the_chat_became_temporary_belongs_to_it_once_sent(client, endpoint, model_answers):
    sent, earlier = upload(client), upload(client)
    model_answers["answers"] = [sse(says("A beach."))]
    client.post("/api/chat_stream", json={
        "endpoint_id": endpoint.id, "model": test_steps_in_chats.GENERAL, "temporary_chat": CHAT,
        "temporary_attachments": [sent], "messages": [
            {"role": "user", "content": "first", "attachments": [earlier]}, {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "what is this", "attachments": [sent]}]})
    end(client, CHAT)
    assert [is_kept(client, sent), is_kept(client, earlier)] == [False, True]


def test_a_file_made_in_a_temporary_chat_is_gone_when_the_chat_ends(client, endpoint, model_answers, every_tool):
    made = make_a_document(client, endpoint, model_answers, saved=False, temporary_chat=CHAT)
    assert len(made) == 1
    folder = user_data.build_stores(routes.registry.dir_for(routes.auth_routes.users.first_admin().id)).generated_files.files_dir
    assert len(os.listdir(folder)) == 1
    assert end(client, CHAT).json() == {"removed": 1}
    assert client.get("/api/generated").json()["files"] == [] and os.listdir(folder) == []


def test_a_file_made_in_a_saved_chat_stays(client, endpoint, model_answers, every_tool):
    made = make_a_document(client, endpoint, model_answers)
    end(client, CHAT)
    assert client.get("/api/generated").json()["files"] == made and len(made) == 1


def test_files_of_a_temporary_chat_are_not_kept_by_the_browser(client, endpoint, model_answers, every_tool):
    made = make_a_document(client, endpoint, model_answers, saved=False, temporary_chat=CHAT)[0]["id"]
    for address in (f"/api/attachments/{upload(client, CHAT)}", f"/api/generated/{made}"):
        assert client.get(address).headers["cache-control"] == "private, no-store", address
    assert "cache-control" not in client.get(f"/api/attachments/{upload(client)}").headers


@pytest.mark.parametrize("chat", ["../users", "A" * 32, "a" * 31, "a" * 33])
def test_only_an_id_made_by_the_page_names_a_temporary_chat(client, endpoint, chat):
    assert client.post("/api/attachments", files={"file": ("h.png", PNG, "image/png")},
                       data={"temporary_chat": chat}).status_code == 422
    assert client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": "m", "messages": [],
                                                 "temporary_chat": chat}).status_code == 422
    assert end(client, chat.replace("/", "%2F")).status_code in (404, 422)


def test_another_account_cannot_end_the_chat(app, client):
    kept = upload(client, CHAT)
    other = login(app, "sam@example.com")
    assert end(other, CHAT).json() == {"removed": 0}
    assert is_kept(client, kept)


def test_files_of_a_tab_that_vanished_are_gone_after_a_day(client, endpoint, model_answers, every_tool):
    make_a_document(client, endpoint, model_answers, saved=False, temporary_chat=CHAT)
    temporary, saved = upload(client, CHAT), upload(client)
    routes.forget_old_temporary_files(time.time() + DAY - 60)
    assert is_kept(client, temporary) and len(client.get("/api/generated").json()["files"]) == 1
    routes.forget_old_temporary_files(time.time() + DAY + 60)
    assert not is_kept(client, temporary) and client.get("/api/generated").json()["files"] == []
    assert is_kept(client, saved)


MEMORY_SERVER = "aa11"
SECRET = "the harbour code is 4711"
SAVINGS = {
    "manage_memory": ({"action": "add", "text": SECRET}, "/api/memory", "memories"),
    "manage_notes": ({"action": "add", "title": "Code", "content": SECRET}, "/api/notes", "notes"),
    "manage_tasks": ({"action": "create", "name": "Code", "prompt": SECRET, "schedule": "daily", "scheduled_time": "09:00"},
                     "/api/tasks", "tasks"),
}


def save_with_a_tool(client, endpoint, model_answers, monkeypatch, tool, answer, **more):
    asked = []

    async def decide(pending_id):
        asked.append(pending_id)
        return answer

    monkeypatch.setattr(shell_tool, "wait_for_decision", decide)
    arguments, address, field = SAVINGS[tool]
    model_answers["answers"] = [sse(calls(tool, arguments)), sse(says("Done."))]
    _, told = ask(client, endpoint, enabled_builtin_tools=[tool], **more)
    cards = [event["shell_pending"] for event in told if "shell_pending" in event]
    assert len(cards) == len(asked)
    return cards, client.get(address).json()[field]


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize("tool", SAVINGS)
def test_a_temporary_chat_asks_before_a_tool_saves_something(client, endpoint, model_answers, monkeypatch, every_tool, tool, answer):
    cards, kept = save_with_a_tool(client, endpoint, model_answers, monkeypatch, tool, answer, saved=False, temporary_chat=CHAT)
    assert [(card["tool"], card.get("temporary"), SECRET in card["command"]) for card in cards] == [(tool, True, True)]
    assert len(kept) == (1 if answer else 0)


@pytest.mark.parametrize("tool", SAVINGS)
def test_a_saved_chat_saves_without_a_question_as_before(client, endpoint, model_answers, monkeypatch, every_tool, tool):
    cards, kept = save_with_a_tool(client, endpoint, model_answers, monkeypatch, tool, False)
    assert cards == [] and len(kept) == 1


def context_of_a_turn(client, endpoint, monkeypatch, **more):
    seen = []

    async def captured(*request, **settings):
        seen.append(next(part for part in request if isinstance(part, builtin_tools.ToolContext)))
        yield b'data: {"done": true}\n\n'

    monkeypatch.setattr(routes, "run_chat_with_tools", captured)
    ask(client, endpoint, enabled_builtin_tools=["search_web"], enabled_mcp_servers=[MEMORY_SERVER, "bb22"], **more)
    return seen[0]


@pytest.mark.parametrize("more, tool, asks", [
    ({"saved": False, "temporary_chat": CHAT}, f"mcp__{MEMORY_SERVER}__create_entities", True),
    ({"saved": False, "temporary_chat": CHAT}, f"mcp__{MEMORY_SERVER}__search_nodes", False),
    ({"saved": False, "temporary_chat": CHAT}, "mcp__bb22__create_entities", False),
    ({"saved": False, "temporary_chat": CHAT}, "manage_notes", False),
    ({}, f"mcp__{MEMORY_SERVER}__create_entities", False)])
def test_the_shared_memory_server_asks_too(client, endpoint, model_answers, monkeypatch, every_tool, more, tool, asks):
    monkeypatch.setattr(routes, "_keeps_memory_for_every_chat", lambda server_id: server_id == MEMORY_SERVER)
    ctx = context_of_a_turn(client, endpoint, monkeypatch, **more)
    ctx.events = None
    refusal = asyncio.run(builtin_tools.approve_after_untrusted_content(tool, {"action": "list"}, ctx))
    assert refusal == (builtin_tools.NO_ONE_TO_ASK if asks else None)


@pytest.fixture
def failing_server(monkeypatch):
    told = []
    real = httpx.AsyncClient

    def refuse(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": test_steps_in_chats.GENERAL}]})
        return httpx.Response(400, json={"error": {"message": f"cannot read: {SECRET}"}})

    monkeypatch.setattr(chat_stream.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(refuse)}))
    monkeypatch.setattr(server_events, "_listeners", [lambda event: told.append(event.private_text())])
    return told


def chat_request(client, endpoint, **more):
    return client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": test_steps_in_chats.GENERAL,
                                                 "messages": [{"role": "user", "content": "hi"}], **more})


def helper_request(client, endpoint, **more):
    return client.post("/api/quick-complete", json={"endpoint_id": endpoint.id, "model": test_steps_in_chats.GENERAL,
                                                    "prompt": "hi", **more})


@pytest.mark.parametrize("request_of", [chat_request, helper_request])
def test_the_server_log_and_webhooks_get_no_words_of_a_temporary_chat(client, endpoint, failing_server, caplog, request_of):
    caplog.set_level(logging.DEBUG)
    answer = request_of(client, endpoint, temporary_chat=CHAT)
    assert SECRET in answer.text
    assert SECRET not in caplog.text and work_scope.LEFT_OUT_OF_THE_LOG in caplog.text
    assert failing_server == [{"error": work_scope.LEFT_OUT_OF_THE_LOG}]


@pytest.mark.parametrize("request_of", [chat_request, helper_request])
def test_the_server_log_and_webhooks_keep_the_reason_for_other_chats(client, endpoint, failing_server, caplog, request_of):
    request_of(client, endpoint)
    assert SECRET in caplog.text and SECRET in failing_server[0]["error"]


def test_a_pdf_of_a_temporary_chat_is_read_without_joining_knowledge(client, monkeypatch):
    monkeypatch.setattr(routes, "extract_pages", lambda name, raw: [f"{name} {raw.decode()}", "second page"])
    read = client.post("/api/documents/read", files={"file": ("plan.pdf", b"first page", "application/pdf")})
    assert read.json() == {"filename": "plan.pdf", "text": "plan.pdf first page\n\nsecond page", "truncated": False}
    assert client.get("/api/documents").json() == {"documents": []}


def test_a_pdf_that_cannot_be_read_says_why(client):
    refused = client.post("/api/documents/read", files={"file": ("plan.pdf", b"no pdf", "application/pdf")})
    assert refused.status_code == 400 and refused.json()["detail"]


def test_the_hourly_round_goes_on_after_a_round_that_failed(app, monkeypatch, caplog):
    rounds, waits = [], []

    def one_round(now):
        rounds.append(now)
        if len(rounds) == 1:
            raise OSError("disk")

    async def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(routes, "forget_old_temporary_files", one_round)
    monkeypatch.setattr(routes.asyncio, "sleep", wait)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(routes.forget_old_temporary_files_hourly())
    assert len(rounds) == 2 and waits == [3600, 3600]
    assert "could not be removed" in caplog.text


def test_an_account_whose_files_cannot_be_removed_does_not_stop_the_others(app, monkeypatch):
    asked = []

    def prune(now):
        asked.append(user_data.current_user_id.get())
        raise OSError("disk")

    monkeypatch.setattr(routes, "attachment_store", SimpleNamespace(prune_temporary=prune))
    for email in ("admin@example.com", "sam@example.com"):
        os.makedirs(routes.registry.dir_for(routes.auth_routes.users.find_by_email(email).id), exist_ok=True)
    routes.forget_old_temporary_files(time.time())
    assert len(asked) == 2


def test_the_log_gets_no_words_about_a_screenshot_of_a_temporary_chat(caplog):
    async def failing(image):
        raise screen_look.PictureNotDescribed(f"cannot read: {SECRET}")

    token = work_scope.in_temporary_chat.set(True)
    try:
        asyncio.run(screen_look.described_message({}, failing))
    finally:
        work_scope.in_temporary_chat.reset(token)
    assert SECRET not in caplog.text and work_scope.LEFT_OUT_OF_THE_LOG in caplog.text
