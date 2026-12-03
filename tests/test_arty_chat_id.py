import asyncio
import os
import sys

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chat_stream
import routes
import test_auto_model_routes
from config import config
from test_auto_model_routes import ARTY, login

app = test_auto_model_routes.app
endpoint = test_auto_model_routes.endpoint
model_server = test_auto_model_routes.model_server

SESSION = "session-abc_123"


@pytest.fixture
def streams(monkeypatch):
    seen = []

    async def fake_stream(base_url, api_key, model, messages, system, options, **extra):
        seen.append(extra)
        yield chat_stream._sse_line({"delta": "ok"})
        yield chat_stream._sse_line({"done": True})

    monkeypatch.setattr(routes, "stream_chat", fake_stream)
    return seen


def chat(client, endpoint, saved=False):
    session_id = client.post("/api/chat/sessions", json={"title": "t", "messages": []}).json()["id"] if saved else ""
    body = {"endpoint_id": endpoint.id, "model": ARTY, "messages": [{"role": "user", "content": "hi"}],
            **({"session_id": session_id, "reply_index": 1} if session_id else {})}
    response = client.post("/api/chat_stream", json=body)
    assert response.status_code == 200, response.text
    return session_id


def test_a_saved_chat_on_the_arty_connection_sends_its_session_id_as_the_chat_id(app, endpoint, model_server, streams, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    session = chat(login(app, "admin@example.com"), endpoint, saved=True)
    assert streams == [{"chat_id": session}]


def test_a_chat_with_no_saved_session_sends_no_chat_id(app, endpoint, model_server, streams, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    chat(login(app, "admin@example.com"), endpoint)
    assert streams == [{}]


def test_a_connection_that_is_not_arty_never_hears_the_chat_id(app, endpoint, model_server, streams, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", "http://other-host.test:8081/v1")
    chat(login(app, "admin@example.com"), endpoint, saved=True)
    assert streams == [{}]


def test_with_no_arty_address_set_no_chat_id_is_sent(app, endpoint, model_server, streams, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", "")
    chat(login(app, "admin@example.com"), endpoint, saved=True)
    assert streams == [{}]


def test_the_chat_id_travels_as_the_header_the_brain_reads(monkeypatch):
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-arty-chat-id"))
        return httpx.Response(200, text="data: [DONE]\n\n")

    real = httpx.AsyncClient
    monkeypatch.setattr(chat_stream.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(answer), **k))

    async def ask(chat_id):
        return [item async for item in chat_stream._stream_from("http://brain.test/v1", "key", "Arty", [], None, None, chat_id=chat_id)]

    asyncio.run(ask(SESSION))
    asyncio.run(ask(""))
    assert seen == [SESSION, None]


def test_only_models_on_the_arty_connection_are_marked_as_arty(app, endpoint, model_server, monkeypatch):
    other = routes.endpoints.add("http://192.168.1.99:8080/v1", kind="api-key")
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    listed = login(app, "admin@example.com").get("/api/models").json()["models"]
    arty_flags = {(m["endpoint_id"], m["is_arty"]) for m in listed}
    assert (endpoint.id, True) in arty_flags and (other.id, True) not in arty_flags
    monkeypatch.setattr(config, "arty_base_url", "")
    listed = login(app, "admin@example.com").get("/api/models").json()["models"]
    assert listed and not any(m["is_arty"] for m in listed)


def test_the_agent_loop_hands_the_chat_id_on_only_when_there_is_one(monkeypatch):
    import agent_loop
    import builtin_tools
    seen = []

    async def fake_once(base_url, api_key, model, messages, system, options, tools=None, **extra):
        seen.append(extra)
        yield ("delta", "ok")

    monkeypatch.setattr(agent_loop, "stream_chat_once", fake_once)

    async def run(**extra):
        ctx = builtin_tools.ToolContext(memory=None, documents=None, tasks=None, task_runs=None, email_accounts=None,
                                        api_keys=None, notes=None)
        return [chunk async for chunk in agent_loop.run_chat_with_tools(
            "http://brain.test/v1", None, "Arty", [{"role": "user", "content": "hi"}], None, None, set(), set(), ctx, **extra)]

    asyncio.run(run(chat_id="abc"))
    asyncio.run(run())
    assert seen == [{"chat_id": "abc"}, {}]
