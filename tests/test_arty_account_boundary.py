import asyncio
import os
import sys

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_account
import auth_routes
import chat_stream
import routes
import test_auto_model_routes
import user_data
from config import config
from test_auto_model_routes import ARTY, LISTED, login

app = test_auto_model_routes.app
endpoint = test_auto_model_routes.endpoint

BRAIN_URL = "http://127.0.0.1:8081/v1"
SAME_BRAIN_ELSEWHERE = "http://localhost:8081"
HOME_ENGINE = "http://192.168.1.70:11434/v1"
HOSTED = "https://api.example.com/v1"
GENERAL = test_auto_model_routes.GENERAL
OTHER_HEADER = "x-arty-other-account"
REFUSED = ("error", arty_account.OWNER_ONLY)


@pytest.fixture
def heard(monkeypatch):
    seen = []
    real_client = httpx.AsyncClient

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            seen.append(request.headers.get(OTHER_HEADER))
            return httpx.Response(200, text="data: [DONE]\n\n")
        return httpx.Response(200, json={"data": [{"id": name} for name in LISTED]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real_client(*a, transport=httpx.MockTransport(answer), **k))
    return seen


def stream_as(user_id, base_url, model=ARTY):
    async def ask():
        token = user_data.current_user_id.set(user_id)
        try:
            return [item async for item in chat_stream._stream_from(base_url, "key", model, [], None, None)]
        finally:
            user_data.current_user_id.reset(token)
    return asyncio.run(ask())


def account_id(email):
    return auth_routes.users.find_by_email(email).id


def test_an_ordinary_account_is_refused_on_arty_by_any_address_and_nothing_is_sent(app, heard, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", BRAIN_URL)
    member = account_id("sam@example.com")
    for address, model in ((BRAIN_URL, ARTY), ("http://127.0.0.1:8081/", GENERAL), (SAME_BRAIN_ELSEWHERE + "/v1", GENERAL),
                           (HOSTED, ARTY), (HOSTED, "arty/qwen3:14b")):
        assert stream_as(member, address, model) == [REFUSED], (address, model)
    assert stream_as("f" * 32, BRAIN_URL) == [REFUSED]
    assert heard == []


def test_a_disabled_admin_is_refused_like_an_ordinary_account(app, heard, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", BRAIN_URL)
    admin = auth_routes.users.find_by_email("admin@example.com")
    monkeypatch.setattr(auth_routes.users, "find_by_id", lambda user_id: admin.__class__(**{**vars(admin), "disabled": True}))
    assert stream_as(admin.id, BRAIN_URL) == [REFUSED]
    assert heard == []


def test_with_no_arty_address_a_connection_that_lists_only_arty_models_is_still_arty(app, heard, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", "")
    brain_elsewhere = routes.endpoints.add("http://10.0.0.5:8081/v1", kind="api-key")
    routes.connection_health._remember(brain_elsewhere.id, [{"id": ARTY, "endpoint_id": brain_elsewhere.id},
                                                            {"id": "arty/qwen3:14b", "endpoint_id": brain_elsewhere.id}], 1.0)
    assert stream_as(account_id("sam@example.com"), brain_elsewhere.base_url, GENERAL) == [REFUSED]
    assert heard == []


def test_the_owner_reaches_arty_unmarked_and_members_are_marked_on_home_connections_only(app, heard, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", BRAIN_URL)
    member = account_id("sam@example.com")
    stream_as(account_id("admin@example.com"), BRAIN_URL)
    stream_as(None, BRAIN_URL)
    stream_as(member, HOME_ENGINE, GENERAL)
    stream_as(member, HOSTED, GENERAL)
    assert heard == [None, None, "1", None]


def chat(client, connection, model=ARTY):
    body = {"endpoint_id": connection.id, "model": model, "messages": [{"role": "user", "content": "what do you remember about me?"}]}
    return client.post("/api/chat_stream", json=body)


def test_a_member_asking_for_arty_in_the_browser_gets_a_plain_refusal(app, endpoint, heard, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    refused = chat(login(app, "sam@example.com"), endpoint)
    assert refused.status_code == 403 and refused.json()["detail"] == arty_account.OWNER_ONLY
    assert chat(login(app, "admin@example.com"), endpoint).status_code == 200
    assert heard == [None]


def test_the_model_picker_hides_arty_from_members(app, endpoint, heard):
    def listed(client):
        return {model["id"] for model in client.get("/api/models").json()["models"]}
    assert ARTY in listed(login(app, "admin@example.com"))
    member_sees = listed(login(app, "sam@example.com"))
    assert ARTY not in member_sees and GENERAL in member_sees


def test_a_member_cannot_save_arty_as_the_model_choice_or_schedule_it(app, endpoint, heard):
    sam = login(app, "sam@example.com")
    saved = sam.put("/api/model-choice", json={"endpoint_id": endpoint.id, "model": ARTY})
    assert saved.status_code == 403 and saved.json()["detail"] == arty_account.OWNER_ONLY
    token = user_data.current_user_id.set(sam.user_id)
    try:
        with pytest.raises(RuntimeError, match="only an active admin"):
            routes._refuse_arty_for_another_account(ARTY, endpoint)
    finally:
        user_data.current_user_id.reset(token)


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
        return handle.read()


def test_the_docs_explain_the_boundary_and_its_gaps():
    docs = read("docs/arty.md")
    for needle in ("X-Arty-Other-Account", "only active admin accounts can use it", "a second address for the same brain",
                   "renames Arty's models", "raw forward", "already streaming"):
        assert needle in docs, needle
