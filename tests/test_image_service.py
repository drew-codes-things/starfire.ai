import asyncio
import base64
import json
import os
import sys
from types import SimpleNamespace

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import agent_loop
import auth
import auth_routes
import builtin_tools
import image_service
import routes
import model_access
import user_data
from api_key_manager import APIKeyManager
from auth import SessionStore, UserStore
from builtin_tools import ToolContext
from config import config
from documents_store import DocumentStore
from email_store import EmailAccountStore
from local_gen_store import ComfyUIConfigStore, CustomWorkflowStore, GeneratedFileStore, PiperConfigStore
from memory_store import MemoryStore
from model_endpoints import ModelEndpointStore
from note_store import NoteStore
from task_store import TaskRunStore, TaskStore
from told_failures import assert_nothing_made

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

SERVICE_URL = "http://images.test:8097"
SERVICE_KEY = "image-service-key-for-tests"
PNG = b"\x89PNG\r\n\x1a\nfake picture bytes"
PASSWORD = "correct horse battery staple"
HEADERS = {"X-Starfire-Client": "1"}
PICTURE_REQUEST = {"prompt": "a red apple on a wooden table"}


class FakeNetwork:

    def __init__(self):
        self.requests = []
        self.service_reply = (200, {"created": 1, "data": [{"b64_json": base64.b64encode(PNG).decode()}]})

    def handle(self, request):
        self.requests.append(request)
        if request.url.host != "images.test":
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})
        if self.service_reply == "down":
            raise httpx.ConnectError("connection refused", request=request)
        if self.service_reply == "slow":
            raise httpx.ReadTimeout("no answer", request=request)
        status, body = self.service_reply
        if isinstance(body, httpx.Headers):
            return httpx.Response(status, headers=body)
        return httpx.Response(status, content=body) if isinstance(body, bytes) else httpx.Response(status, json=body)

    def hosts(self):
        return [request.url.host for request in self.requests]


@pytest.fixture
def network(monkeypatch):
    fake = FakeNetwork()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda *args, **kwargs: real_client(*args, transport=httpx.MockTransport(fake.handle), **kwargs))
    return fake


@pytest.fixture
def key_file(tmp_path):
    path = tmp_path / "image-service.key"
    path.write_text(SERVICE_KEY + "\n")
    path.chmod(0o600)
    return path


def tool_context(data_dir, may_make_pictures, service=None, is_admin=False):
    return ToolContext(
        memory=MemoryStore(data_dir), documents=DocumentStore(data_dir), tasks=TaskStore(data_dir),
        task_runs=TaskRunStore(data_dir), email_accounts=EmailAccountStore(data_dir),
        api_keys=APIKeyManager(data_dir), notes=NoteStore(data_dir), endpoints=ModelEndpointStore(data_dir),
        generated_files=GeneratedFileStore(data_dir), comfyui_config=ComfyUIConfigStore(data_dir),
        piper_config=PiperConfigStore(data_dir), custom_workflows=CustomWorkflowStore(data_dir),
        may_use_host_tools=is_admin, picture_permission=lambda: may_make_pictures, image_service=service,
    )


@pytest.fixture
def admin_ctx(tmp_path, key_file):
    return tool_context(str(tmp_path / "data"), True, image_service.ImageService(SERVICE_URL, str(key_file)), is_admin=True)


@pytest.fixture
def user_ctx(tmp_path, key_file):
    return tool_context(str(tmp_path / "data"), False, image_service.ImageService(SERVICE_URL, str(key_file)))


def with_every_other_picture_source(ctx):
    ctx.comfyui_config.update(base_url="http://comfy.test:8188", default_checkpoint="any.safetensors")
    for base_url in ("https://api.openai.com/v1", "http://other-models.test:8080/v1", "https://api.anthropic.com/v1"):
        endpoint = ctx.endpoints.add(base_url, "api-key")
        ctx.api_keys.save(endpoint.id, "sk-test-not-real")
    ctx.api_keys.save("openai", "sk-test-not-real")
    return ctx


def call(name, arguments, ctx):
    return asyncio.run(builtin_tools.call_builtin_tool(name, arguments, ctx))


def saved_bytes(ctx, result):
    entry = ctx.generated_files.get(json.loads(result)["id"])
    with open(ctx.generated_files.path_for(entry), "rb") as f:
        return f.read()


def test_an_admin_gets_the_picture_from_the_image_service_with_its_key(network, admin_ctx):
    result = call("generate_image", {**PICTURE_REQUEST, "size": "768x768"}, admin_ctx)
    assert saved_bytes(admin_ctx, result) == PNG
    assert json.loads(result)["prompt"] == PICTURE_REQUEST["prompt"]
    [request] = network.requests
    assert str(request.url) == SERVICE_URL + "/v1/images/generations"
    assert request.headers["authorization"] == f"Bearer {SERVICE_KEY}"
    assert json.loads(request.content) == {**PICTURE_REQUEST, "n": 1, "response_format": "b64_json", "size": "768x768"}


def test_without_a_size_the_image_service_picks_its_own(network, admin_ctx):
    call("generate_image", PICTURE_REQUEST, admin_ctx)
    assert "size" not in json.loads(network.requests[0].content)


NOT_ALLOWED = "error: this account is not allowed to make pictures, so generate_image was not run"


def test_an_account_without_the_picture_model_is_refused_before_any_request(network, user_ctx):
    assert call("generate_image", PICTURE_REQUEST, user_ctx) == NOT_ALLOWED
    assert network.requests == []
    assert user_ctx.generated_files.list() == []


def test_videos_stay_for_admins_even_with_the_picture_model(network, user_ctx):
    user_ctx.picture_permission = lambda: True
    result = call("generate_video", {"workflow_name": "clip", "prompt": "a red apple"}, user_ctx)
    assert result == "error: only an admin account can use generate_video, because it runs on this server's ComfyUI"
    assert network.requests == []


def test_a_context_without_a_picture_permission_cannot_make_pictures(network, key_file):
    bare = SimpleNamespace(may_use_host_tools=True, image_service=image_service.ImageService(SERVICE_URL, str(key_file)))
    assert call("generate_image", PICTURE_REQUEST, bare) == NOT_ALLOWED
    assert network.requests == []


def test_the_permission_is_asked_again_on_every_call(network, user_ctx):
    answers = iter([True, False])
    user_ctx.picture_permission = lambda: next(answers)
    assert json.loads(call("generate_image", PICTURE_REQUEST, user_ctx))["kind"] == "image"
    assert call("generate_image", PICTURE_REQUEST, user_ctx) == NOT_ALLOWED
    assert network.hosts() == ["images.test"]


def test_picture_tools_are_only_offered_to_accounts_that_may_use_them():
    enabled = {"generate_image", "generate_video", "search_web"}
    allowed = SimpleNamespace(picture_permission=lambda: True, may_use_host_tools=False)
    refused = SimpleNamespace(picture_permission=lambda: False, may_use_host_tools=False)
    admin = SimpleNamespace(picture_permission=lambda: True, may_use_host_tools=True)
    assert builtin_tools.tools_for_account(enabled, admin) == enabled
    assert builtin_tools.tools_for_account(enabled, allowed) == {"generate_image", "search_web"}
    assert builtin_tools.tools_for_account(enabled, refused) == {"search_web"}
    assert builtin_tools.tools_for_account(enabled, SimpleNamespace()) == {"search_web"}


def run_a_model_that_asks_for_a_picture(monkeypatch, ctx):
    offered = []
    replies = iter([("tool_calls", [{"id": "c1", "name": "generate_image", "arguments": PICTURE_REQUEST}]),
                    ("delta", "finished")])

    async def scripted_model(base_url, api_key, model, messages, system, options, tools=None, **kwargs):
        offered.append(sorted(tool["function"]["name"] for tool in tools or []))
        yield next(replies)

    monkeypatch.setattr(agent_loop, "stream_chat_once", scripted_model)

    async def collect():
        return [chunk async for chunk in agent_loop.run_chat_with_tools(
            "http://model", None, "m", [{"role": "user", "content": "draw"}], None, None, set(),
            {"generate_image", "search_web"}, ctx)]

    events = [json.loads(chunk.decode()[len("data:"):]) for chunk in asyncio.run(collect())]
    return offered[0], [event["tool_result"]["result"] for event in events if "tool_result" in event]


def test_the_tool_loop_never_offers_or_runs_pictures_without_the_picture_model(monkeypatch, network, user_ctx):
    offered, results = run_a_model_that_asks_for_a_picture(monkeypatch, user_ctx)
    assert offered == ["search_web"]
    assert results == ["error: the tool generate_image is not enabled for this chat, so it was not run"]
    assert network.requests == []


def test_the_tool_loop_offers_and_runs_pictures_with_the_picture_model(monkeypatch, network, admin_ctx):
    offered, results = run_a_model_that_asks_for_a_picture(monkeypatch, admin_ctx)
    assert offered == ["generate_image", "search_web"]
    assert json.loads(results[0])["kind"] == "image"
    assert network.hosts() == ["images.test"]


@pytest.mark.parametrize("reply, kind, original", [
    ("down", "unreachable", "the image service could not be reached, so no picture was made"),
    ("slow", "too_slow", "the image service did not answer within 180 s, so no picture was made"),
    ((503, {"error": {"message": "another picture is still being made"}}),
     "unknown", "the image service did not make the picture (503): another picture is still being made"),
    ((422, {"error": {"message": "pictures of real people are not made"}}),
     "unknown", "the image service did not make the picture (422): pictures of real people are not made"),
    ((401, {"error": {"message": "a valid API key is required"}}),
     "key_refused", "the image service did not accept starfire's key, so no picture was made"),
    ((302, httpx.Headers({"location": "https://api.openai.com/v1/images/generations"})),
     "unknown", "the image service did not make the picture (302): "),
    ((200, {"data": [{"b64_json": base64.b64encode(b"GIF89a not a png").decode()}]}),
     "unknown", "the image service sent back something that is not a picture"),
    ((200, {"data": []}), "unknown", "the image service sent back something that is not a picture"),
    ((200, b"<html>gateway</html>"), "unknown", "the image service sent back something that is not a picture"),
])
def test_a_failing_image_service_never_falls_through_to_another_picture_source(network, admin_ctx, caplog, reply, kind, original):
    network.service_reply = reply
    result = call("generate_image", PICTURE_REQUEST, with_every_other_picture_source(admin_ctx))
    assert_nothing_made(result, caplog, kind, "the image service", "picture", original)
    assert network.hosts() == ["images.test"]
    assert admin_ctx.generated_files.list() == []


def test_a_working_image_service_is_the_only_place_asked_even_with_other_sources_set_up(network, admin_ctx):
    result = call("generate_image", PICTURE_REQUEST, with_every_other_picture_source(admin_ctx))
    assert saved_bytes(admin_ctx, result) == PNG
    assert network.hosts() == ["images.test"]


@pytest.mark.parametrize("mode", [0o644, 0o660, 0o604])
def test_a_key_file_other_accounts_can_read_or_change_is_refused(network, admin_ctx, key_file, mode, caplog):
    key_file.chmod(mode)
    result = call("generate_image", PICTURE_REQUEST, admin_ctx)
    assert_nothing_made(result, caplog, "unknown", "the image service", "picture",
                        "the image service key file can be read or changed by other accounts")
    assert network.requests == []


def test_a_640_key_file_is_accepted(network, admin_ctx, key_file):
    key_file.chmod(0o640)
    assert json.loads(call("generate_image", PICTURE_REQUEST, admin_ctx))["kind"] == "image"


@pytest.mark.parametrize("key_file_setting, original", [
    ("", "IMAGE_SERVICE_KEY_FILE is not set, so starfire has no key for the image service"),
    ("/nowhere/image-service.key", "the image service key file could not be read"),
])
def test_a_missing_key_is_reported_and_nothing_is_sent(network, tmp_path, caplog, key_file_setting, original):
    ctx = tool_context(str(tmp_path / "data"), True, image_service.ImageService(SERVICE_URL, key_file_setting))
    result = call("generate_image", PICTURE_REQUEST, with_every_other_picture_source(ctx))
    assert_nothing_made(result, caplog, "unknown", "the image service", "picture", original)
    assert network.requests == []


def test_an_empty_key_file_is_reported(network, admin_ctx, key_file, caplog):
    key_file.write_text("\n")
    assert_nothing_made(call("generate_image", PICTURE_REQUEST, admin_ctx), caplog, "unknown", "the image service",
                        "picture", "the image service key file is empty")
    assert network.requests == []


@pytest.mark.parametrize("url", ["ftp://images.test", "images.test:8097", "http://user:pass@images.test",
                                 "http://images.test/?next=elsewhere"])
def test_an_image_service_address_that_is_not_plain_http_is_refused(network, tmp_path, key_file, url, caplog):
    ctx = tool_context(str(tmp_path / "data"), True, image_service.ImageService(url, str(key_file)))
    assert_nothing_made(call("generate_image", PICTURE_REQUEST, ctx), caplog, "unknown", "the image service", "picture",
                        "IMAGE_SERVICE_URL must be an http or https")
    assert network.requests == []


def test_the_settings_make_an_image_service_only_when_an_address_is_set():
    assert image_service.from_settings("", "/k") is None
    assert image_service.from_settings("  ", "/k") is None
    assert image_service.from_settings(" http://images.test:8097 ", " /k ") == \
        image_service.ImageService("http://images.test:8097", "/k")




PICTURE_MODEL = "arty-pictures"


@pytest.fixture
def app(tmp_path, monkeypatch, key_file):
    data_dir = str(tmp_path / "data")
    os.makedirs(data_dir)
    users, sessions = UserStore(data_dir), SessionStore(data_dir)
    monkeypatch.setattr(config, "data_dir", data_dir)
    monkeypatch.setattr(config, "ollama_base_url", None)
    monkeypatch.setattr(config, "image_service_url", SERVICE_URL)
    monkeypatch.setattr(config, "image_service_key_file", str(key_file))
    monkeypatch.setattr(config, "image_service_model", PICTURE_MODEL)
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "known_addresses", auth.KnownAddresses(data_dir))
    monkeypatch.setattr(routes, "registry", user_data.configure(data_dir))
    monkeypatch.setattr(routes, "api_keys", APIKeyManager(data_dir))
    monkeypatch.setattr(routes, "endpoints", ModelEndpointStore(data_dir))
    monkeypatch.setattr(routes, "generated_files", GeneratedFileStore(data_dir))
    monkeypatch.setattr(routes, "model_access_store", model_access.ModelAccessStore(data_dir))
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    users.upsert("admin@example.com", "Admin", "admin", hashed)
    users.upsert("sam@example.com", "Sam", "user", hashed)
    users.upsert("pat@example.com", "Pat", "user", hashed)
    application = FastAPI()
    auth.install(application, users, sessions)
    application.include_router(auth_routes.router)
    application.include_router(routes.router)
    return application


def account_id(email):
    return auth_routes.users.find_by_email(email).id


def grant(email, models):
    routes.model_access_store.set_allowed(account_id(email), models)


def login(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


def chat_asking_for_a_picture(app, monkeypatch, email):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    offered = []
    replies = iter([("tool_calls", [{"id": "c1", "name": "generate_image", "arguments": PICTURE_REQUEST}]),
                    ("delta", "finished")])

    async def scripted_model(base_url, api_key, model, messages, system, options, tools=None, **kwargs):
        offered.append(sorted(tool["function"]["name"] for tool in tools or []))
        yield next(replies, ("delta", ""))

    monkeypatch.setattr(agent_loop, "stream_chat_once", scripted_model)
    reply = login(app, email).post("/api/chat_stream", json={
        "endpoint_id": endpoint.id, "model": "gpt-4o", "messages": [{"role": "user", "content": "draw an apple, then animate it"}],
        "enabled_builtin_tools": ["generate_image", "generate_video"]})
    events = [json.loads(line[len("data:"):]) for line in reply.text.splitlines() if line.startswith("data:")]
    return reply.status_code, offered, [event["tool_result"]["result"] for event in events if "tool_result" in event]


def test_an_ordinary_account_with_the_default_model_list_never_reaches_the_image_service(app, monkeypatch, network):
    status, offered, results = chat_asking_for_a_picture(app, monkeypatch, "sam@example.com")
    assert status == 200
    assert offered and all("generate_image" not in names and "generate_video" not in names for names in offered)
    assert results == ["error: the tool generate_image is not enabled for this chat, so it was not run"]
    assert "images.test" not in network.hosts()


@pytest.mark.parametrize("models", [["*"], ["gpt-4o", "arty-*"], ["gpt-4o", "*pictures"], ["gpt-4o"]])
def test_every_model_and_patterns_do_not_grant_the_picture_model(app, monkeypatch, network, models):
    grant("sam@example.com", models)
    _, offered, results = chat_asking_for_a_picture(app, monkeypatch, "sam@example.com")
    assert results == ["error: the tool generate_image is not enabled for this chat, so it was not run"]
    assert "images.test" not in network.hosts()


def test_an_admin_has_the_picture_model_by_default(app, monkeypatch, network, every_model_passed_the_check):
    status, offered, results = chat_asking_for_a_picture(app, monkeypatch, "admin@example.com")
    assert status == 200
    assert "generate_image" in offered[0] and "generate_video" in offered[0]
    assert json.loads(results[0])["kind"] == "image"
    assert network.hosts().count("images.test") == 1


def test_an_account_given_the_picture_model_gets_the_picture(app, monkeypatch, network, every_model_passed_the_check):
    grant("pat@example.com", ["gpt-4o", PICTURE_MODEL])
    status, offered, results = chat_asking_for_a_picture(app, monkeypatch, "pat@example.com")
    assert status == 200
    assert "generate_image" in offered[0] and "generate_video" not in offered[0]
    assert json.loads(results[0])["kind"] == "image"
    assert network.hosts().count("images.test") == 1


def test_taking_the_picture_model_away_applies_from_the_next_call(app, network):
    grant("pat@example.com", [PICTURE_MODEL])
    with user_data.run_as(account_id("pat@example.com")):
        ctx = routes._tool_context()
    assert json.loads(call("generate_image", PICTURE_REQUEST, ctx))["kind"] == "image"
    grant("pat@example.com", ["gpt-4o"])
    assert call("generate_image", PICTURE_REQUEST, ctx) == NOT_ALLOWED
    grant("pat@example.com", None)
    assert call("generate_image", PICTURE_REQUEST, ctx) == NOT_ALLOWED
    assert network.hosts() == ["images.test"]


def test_a_disabled_account_loses_the_picture_model(app, network):
    grant("pat@example.com", [PICTURE_MODEL])
    with user_data.run_as(account_id("pat@example.com")):
        ctx = routes._tool_context()
    auth_routes.users.update(account_id("pat@example.com"), disabled=True)
    assert call("generate_image", PICTURE_REQUEST, ctx) == NOT_ALLOWED
    assert network.requests == []


def test_the_picture_model_is_listed_as_restricted_on_the_account_model_screen(app):
    admin = login(app, "admin@example.com")
    sam = account_id("sam@example.com")
    listed = {model["id"]: model for model in admin.get(f"/api/auth/users/{sam}/models").json()["available"]}
    assert listed[PICTURE_MODEL]["restricted"] is True
    assert listed[PICTURE_MODEL]["allowed"] is False
    assert listed[PICTURE_MODEL]["connection"] == "Image service"
    saved = admin.put(f"/api/auth/users/{sam}/models", json={"models": [PICTURE_MODEL]}).json()
    assert {model["id"]: model for model in saved["available"]}[PICTURE_MODEL]["allowed"] is True
    with user_data.run_as(sam):
        assert builtin_tools.may_make_pictures(routes._tool_context())


def test_an_ordinary_account_cannot_give_itself_the_picture_model(app):
    sam = login(app, "sam@example.com")
    refused = sam.put(f"/api/auth/users/{account_id('sam@example.com')}/models", json={"models": [PICTURE_MODEL]})
    assert refused.status_code == 403
    assert routes.model_access_store.stored_for(account_id("sam@example.com")) is None


def test_the_picture_model_is_not_a_chat_model(app, network):
    sam = login(app, "sam@example.com")
    grant("sam@example.com", [PICTURE_MODEL])
    listed = sam.get("/api/models").json()
    assert PICTURE_MODEL not in json.dumps(listed)


def test_without_an_image_service_only_admins_make_pictures(app, monkeypatch, network):
    monkeypatch.setattr(config, "image_service_url", "")
    grant("pat@example.com", [PICTURE_MODEL])
    for email, expected in (("admin@example.com", True), ("pat@example.com", False), ("sam@example.com", False)):
        with user_data.run_as(account_id(email)):
            assert builtin_tools.may_make_pictures(routes._tool_context()) is expected
    assert PICTURE_MODEL not in json.dumps(config.restricted_model_patterns())
