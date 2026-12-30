import asyncio
import os
import subprocess
import sys
import threading

import httpx
import pytest

import access
import app_key_api
import auth_routes
import desktop_files
import remote_rules
import routes
import test_app_keys
import upload_limits
from config import config
from test_app_keys import ARTY_RULES, HEADERS, REMOTE_A_KEY, STREAMED_TOOL_CALL, TOOLS, FakeArty, login, outside
from test_logging_setup import ROOT, fake_tool

admin = test_app_keys.admin
app = test_app_keys.app
brain = test_app_keys.brain
clock = test_app_keys.clock
remote_a = test_app_keys.remote_a
servers = test_app_keys.servers
user_id = test_app_keys.user_id

COMPLETIONS = "/api/desktop-files/chat/completions"
MODEL = "/api/desktop-files/model"
AT_THE_REAL_SERVER = f"""
import server
from fastapi.testclient import TestClient
print(TestClient(server.app).post({COMPLETIONS!r}, json={{}}, headers={HEADERS!r}).status_code)
print({{{COMPLETIONS!r}, {MODEL!r}}} <= set(server.app.openapi()["paths"]))
"""
SCREEN_TOOL = {"type": "function", "function": {"name": "look_at_screen", "parameters": {"type": "object"}}}


@pytest.fixture
def desktop_app(app):
    app.include_router(desktop_files.router)
    return app


def ask(client, endpoint, model="remote-model-a", **extra):
    return client.post(COMPLETIONS, json={"model": f"{endpoint['id']}/{model}", "stream": True,
                                          "messages": [{"role": "user", "content": "list my files"}], **extra})


def describe(client, endpoint, model="remote-model-a"):
    return client.get(MODEL, params={"endpoint_id": endpoint["id"], "model": model})


def test_a_signed_in_account_reaches_its_model_with_file_tools(desktop_app, admin, remote_a, servers):
    sam = login(desktop_app, "sam@example.com")
    answered = ask(sam, remote_a, tools=TOOLS)
    assert answered.status_code == 200, answered.text
    assert '"name": "read_file"' in answered.text or '"name":"read_file"' in answered.text
    assert servers.chats[-1]["body"]["tools"] == TOOLS
    assert servers.chats[-1]["body"]["model"] == "remote-model-a"
    assert REMOTE_A_KEY not in answered.text


def test_nobody_signed_in_is_refused(desktop_app, remote_a, servers):
    stranger = outside(desktop_app, headers=HEADERS)
    assert ask(stranger, remote_a).status_code == 401
    assert describe(stranger, remote_a).status_code == 401
    assert servers.chats == []


def test_the_real_server_offers_it_to_signed_in_accounts_only(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("uvx", "piper", "npx"):
        fake_tool(tools, name)
    environment = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "DATA_DIR": str(tmp_path / "data")}
    ran = subprocess.run([sys.executable, "-c", AT_THE_REAL_SERVER], cwd=ROOT, env=environment, capture_output=True, text=True,
                         timeout=120)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.split()[-2:] == ["401", "True"]


def test_no_app_key_is_made_or_counted(desktop_app, admin, remote_a):
    assert ask(admin, remote_a).status_code == 200
    assert admin.get("/api/app-keys").json()["keys"] == []


def test_model_access_of_the_account_still_applies(desktop_app, admin, remote_a, servers, monkeypatch):
    sam = login(desktop_app, "sam@example.com")
    monkeypatch.setattr(routes, "_may_use_model", lambda *args, **kwargs: False)
    monkeypatch.setattr(app_key_api, "may_offer", lambda *args: False)
    refused = ask(sam, remote_a)
    assert refused.status_code == 403
    assert "app key" not in refused.text
    assert servers.chats == []


def test_generation_limits_of_the_account_still_apply(desktop_app, admin, remote_a, servers, monkeypatch):
    class Reached:
        message = "too many replies for now"
        retry_after_seconds = 5

    monkeypatch.setattr(routes, "_generation_refusal", lambda *args: Reached)
    refused = ask(admin, remote_a)
    assert refused.status_code == 429 and Reached.message in refused.text
    assert servers.chats == []


def test_a_model_that_is_gone_is_named_in_plain_words(desktop_app, admin, remote_a):
    refused = describe(admin, remote_a, "no-such-model")
    assert refused.status_code == 404 and "pick another one" in refused.json()["detail"]
    assert describe(admin, {"id": "x" * 65}).status_code == 400


def test_the_model_answer_says_whether_it_is_local(desktop_app, admin, remote_a, monkeypatch):
    monkeypatch.setattr(remote_rules, "is_remote_connection", lambda endpoint: True)
    assert describe(admin, remote_a).json()["local"] is False
    monkeypatch.setattr(remote_rules, "is_remote_connection", lambda endpoint: False)
    described = describe(admin, remote_a).json()
    assert described["local"] is True and described["model"] == "remote-model-a"
    assert set(described) == {"model", "connection", "local", "context_tokens"}


def test_a_ruled_connection_keeps_the_file_tools_and_artys_rules(desktop_app, admin, remote_a, servers, monkeypatch):
    monkeypatch.setattr(remote_rules.arty_devices, "ask_brain", FakeArty())
    monkeypatch.setattr(config, "remote_rules_connections", remote_a["id"])
    servers.remote_chat = httpx.Response(200, content=STREAMED_TOOL_CALL, headers={"content-type": "text/event-stream"})
    answered = ask(admin, remote_a, tools=[*TOOLS, SCREEN_TOOL])
    assert answered.status_code == 200, answered.text
    sent = servers.chats[-1]["body"]
    assert [tool["function"]["name"] for tool in sent["tools"]] == ["read_file"]
    assert sent["messages"][0]["content"].startswith(ARTY_RULES)
    assert "read_file" in answered.text


def test_arty_is_told_the_file_tools_belong_to_the_client(desktop_app, admin, brain, servers):
    assert ask(admin, brain, "Arty", tools=TOOLS).status_code == 200
    assert servers.chats[-1]["body"]["arty_client_tools"] is True


def test_only_an_admin_uses_arty_itself_for_files(desktop_app, admin, brain, servers):
    sam = login(desktop_app, "sam@example.com")
    assert ask(sam, brain, "Arty", tools=TOOLS).status_code == 403
    assert servers.chats == []


def test_an_ordinary_app_key_never_gets_the_file_tools_through_a_ruled_connection():
    key = app_key_api.AppKey(id="k", name="k", user_id="u", digest="")
    assert app_key_api.remote_tools_only(TOOLS, key) == []


def test_the_request_size_is_capped():
    assert upload_limits.request_body_cap(COMPLETIONS) == 4 * upload_limits.MIB


def test_folder_work_goes_on_while_its_account_may_chat_and_a_key_while_it_may_use_models(desktop_app, admin):
    sam = auth_routes.users.find_by_email("sam@example.com")
    role_id = access.custom_roles().add("Chatter", ["chat.use"]).id
    auth_routes.users.update(sam.id, role=role_id)
    caller = desktop_files.DesktopCaller(id="desktop-files-sam", name="d", user_id=sam.id, digest="", grants=[])
    key, _ = auth_routes.app_keys.create("Key", sam.id, [{"endpoint_id": "any", "model": "*"}])
    works = lambda: (app_key_api.key_still_works(caller), app_key_api.key_still_works(key))
    assert works() == (True, False)
    access.custom_roles().change(role_id, None, ["models.api"])
    assert works() == (False, True)
    access.custom_roles().change(role_id, None, ["chat.use", "models.api"])
    assert works() == (True, True)
    auth_routes.app_keys.revoke(key.id)
    assert works() == (True, False)
    auth_routes.users.update(sam.id, disabled=True)
    assert works() == (False, False)


async def endless_chunks(started):
    yield b'data: {"choices": [{"index": 0, "delta": {"content": "first part"}}]}\n\n'
    started.set()
    await asyncio.sleep(600)


@pytest.mark.parametrize("way_in", ["desktop", "app key"])
@pytest.mark.parametrize("phase", ["stream", "whole", "before the first byte"])
def test_changing_the_password_ends_folder_work_and_app_key_replies(desktop_app, admin, remote_a, servers, monkeypatch,
                                                                   way_in, phase):
    monkeypatch.setattr(app_key_api, "KEY_RECHECK_SECONDS", 600)
    secret = test_app_keys.make_key(admin, email="admin@example.com")["key"]
    test_app_keys.check_connections()
    started, answered, usual = threading.Event(), {}, servers.answer

    async def held(request):
        if request.url.path.endswith("/models"):
            return usual(request)
        if phase == "stream":
            return httpx.Response(200, content=endless_chunks(started), headers={"content-type": "text/event-stream"})
        started.set()
        await asyncio.sleep(600)

    monkeypatch.setattr(servers, "answer", held)
    streamed = phase != "whole"
    asking = threading.Thread(target=lambda: answered.update(
        response=ask(login(desktop_app, "admin@example.com"), remote_a, stream=streamed) if way_in == "desktop"
        else test_app_keys.ask(desktop_app, secret, stream=streamed)))
    asking.start()
    assert started.wait(20)
    changed = admin.post("/api/auth/password", json={"current": test_app_keys.PASSWORD, "password": "another long password",
                                                     "confirm": "another long password"})
    asking.join(20)
    assert changed.status_code == 200 and not asking.is_alive()
    assert "the password of this account was changed, so the reply was stopped" in answered["response"].text
    assert answered["response"].status_code == (200 if phase == "stream" else 409)
    assert app_key_api.running_replies.running == {}
