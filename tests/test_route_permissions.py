import importlib
import importlib.util
import os
import shutil
import sys

import bcrypt
import dotenv
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Mount, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, ROOT)

import access
import auth
import auth_routes
import builtin_tools
import key_access
import permissions
import user_data
from app_keys import AppKeyStore
from auth import SessionStore, UserStore
from role_store import RoleStore

PASSWORD = "correct horse battery staple"
HEADERS = {"X-Starfire-Client": "1"}
PAGES_AND_DOCS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc", "/"}
ROUTES = sorted(permissions.ROUTE_NEEDS)
OLD_ADMIN_PREFIXES = ("/api/model-endpoints", "/api/mcp/servers", "/api/comfyui", "/api/piper", "/api/custom-workflows",
                      "/api/hardware", "/api/restore", "/api/auth/users")
OLD_ADMIN_FOR_EVERY_METHOD = ("/api/app-keys", "/api/arty-devices", "/api/arty-cli", "/api/arty-memory", "/api/arty-live",
                              "/api/browse-dir", "/api/discover", "/api/hardware", "/api/model-endpoints",
                              "/api/comfyui/config", "/api/piper/config", "/api/auth/users", "/api/backup")
OLD_REFUSED_IN_THE_HANDLER = {
    "GET /api/admin/data-problems", "GET /api/auth/new-account-models", "PUT /api/auth/new-account-models",
    "GET /api/auto-model", "PUT /api/auto-model", "PUT /api/approval-policy", "POST /api/pending-edits/{edit_id}/approve",
    "POST /api/screen-looks/{request_id}/claim", "POST /api/screen-looks/{request_id}/result",
    "POST /api/control-steps/{request_id}/claim", "POST /api/control-steps/{request_id}/result",
    "POST /api/browser-opens/{request_id}/claim", "POST /api/browser-opens/{request_id}/result",
}
NEW_ROUTES = {"GET /api/roles", "POST /api/roles", "PATCH /api/roles/{role_id}", "DELETE /api/roles/{role_id}",
              "PATCH /api/app-keys/{key_id}", "POST /api/roles/repair", "PUT /api/artybox",
              "GET /api/search-server", "PUT /api/search-server", "POST /api/search-server/test",
              "GET /api/webhooks", "POST /api/webhooks", "PATCH /api/webhooks/{webhook_id}",
              "DELETE /api/webhooks/{webhook_id}", "POST /api/webhooks/{webhook_id}/secret",
              "POST /api/webhooks/{webhook_id}/test", "GET /api/webhooks/{webhook_id}/deliveries",
              "GET /api/analytics", "GET /api/model-checks", "POST /api/model-checks",
              "GET /api/plugins", "POST /api/plugins/check", "POST /api/plugins", "PATCH /api/plugins/{plugin_id}",
              "DELETE /api/plugins/{plugin_id}", "POST /api/channels", "GET /api/auth/ownerless-channels",
              "PUT /api/auth/ownerless-channels/{channel_id}/owner", "DELETE /api/auth/ownerless-channels/{channel_id}"}
OPEN_TO_ANYONE = {"GET /api/health", "GET /api/auth/status", "POST /api/auth/setup", "POST /api/auth/login",
                  "POST /hooks/{user_id}/{task_id}", "GET /api/auth/passkey-login", "POST /api/auth/passkey-login",
                  "POST /api/auth/passkey-login/options"}
OPEN_TO_KEYS = {
    "GET /v1/models", "POST /v1/chat/completions", "GET /api/chat/sessions",
    "GET /api/chat/sessions/export", "GET /api/chat/sessions/{session_id}/export", "GET /api/chat/tags", "GET /api/chat/sessions/{session_id}/branches",
    "GET /api/chat/sessions/{session_id}", "GET /api/folders", "POST /api/chat/sessions", "POST /api/chat/sessions/import",
    "POST /api/chat/sessions/archive-all", "POST /api/chat/sessions/unarchive-all", "DELETE /api/chat/sessions",
    "PUT /api/chat/sessions/{session_id}", "DELETE /api/chat/sessions/{session_id}", "POST /api/folders",
    "PUT /api/folders/{folder_id}", "DELETE /api/folders/{folder_id}", "POST /api/chat/sessions/{session_id}/clone",
    "POST /api/chat/sessions/{session_id}/compact/undo", "GET /api/documents", "GET /api/documents/{document_id}/text",
    "POST /api/documents", "DELETE /api/documents/{document_id}", "GET /api/prompts", "GET /api/presets",
    "POST /api/prompts", "PUT /api/prompts/{prompt_id}", "DELETE /api/prompts/{prompt_id}", "POST /api/presets",
    "DELETE /api/presets/{preset_id}", "GET /api/generated", "GET /api/generated/{file_id}",
    "DELETE /api/generated/{file_id}", "GET /api/usage", "GET /api/memory", "POST /api/memory",
    "PUT /api/memory/{memory_id}", "DELETE /api/memory/{memory_id}", "POST /api/memory/{memory_id}/pin", "GET /api/notes",
    "GET /api/notes/{note_id}", "GET /api/note-templates", "POST /api/notes", "PUT /api/notes/{note_id}",
    "DELETE /api/notes/{note_id}", "POST /api/notes/{note_id}/pin", "POST /api/notes/{note_id}/archive",
    "POST /api/notes/{note_id}/items/{index}/toggle", "POST /api/note-templates",
    "DELETE /api/note-templates/{template_id}", "POST /api/note-templates/{template_id}/use", "GET /api/tasks",
    "GET /api/tasks/{task_id}/runs", "GET /api/tasks/runs/recent", "GET /api/email/accounts",
    "GET /api/documents/{document_id}/passage", "GET /api/documents/{document_id}/file",
    "GET /api/projects", "POST /api/projects", "PUT /api/projects/{project_id}", "DELETE /api/projects/{project_id}",
    "GET /api/projects/{project_id}/documents", "POST /api/projects/{project_id}/documents",
    "GET /api/projects/{project_id}/documents/{document_id}/text",
    "GET /api/projects/{project_id}/documents/{document_id}/passage",
    "GET /api/projects/{project_id}/documents/{document_id}/file",
    "DELETE /api/projects/{project_id}/documents/{document_id}", "GET /api/projects/{project_id}/memory",
    "POST /api/projects/{project_id}/memory", "PUT /api/projects/{project_id}/memory/{memory_id}",
    "DELETE /api/projects/{project_id}/memory/{memory_id}", "POST /api/projects/{project_id}/memory/{memory_id}/pin",
    "GET /api/chat/sessions/{session_id}/project", "PUT /api/chat/sessions/{session_id}/project",
    "GET /api/email/{account_id}/folders", "GET /api/email/{account_id}/messages",
    "GET /api/email/{account_id}/message/{uid}", "GET /api/email/{account_id}/search", "GET /api/email/rules",
    "POST /api/email/accounts", "DELETE /api/email/accounts/{account_id}", "POST /api/email/{account_id}/send",
    "POST /api/email/{account_id}/message/{uid}/reply", "POST /api/email/{account_id}/message/{uid}/mark-read",
    "POST /api/email/{account_id}/message/{uid}/archive", "DELETE /api/email/{account_id}/message/{uid}",
}


def fast_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


def example_of(route: str) -> tuple[str, str]:
    method, template = route.split(" ", 1)
    return method, permissions.PLACEHOLDER.sub("some-id", template)


def built_server_app(load):
    folder = os.getcwd()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(shutil, "which", lambda name, *rest, **named: name)
        patch.setattr(dotenv, "load_dotenv", lambda *rest, **named: False)
        os.chdir(ROOT)
        try:
            return load().app
        finally:
            os.chdir(folder)


@pytest.fixture(scope="module")
def shipped_app():
    before = list(auth.admin_only_addon_prefixes)
    yield built_server_app(lambda: importlib.import_module("server"))
    auth.admin_only_addon_prefixes[:] = before


def flat_routes(routes):
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from flat_routes(included.routes)
        else:
            yield route


def ways_in(route) -> set[str]:
    if isinstance(route, WebSocketRoute):
        return {"WEBSOCKET"}
    if isinstance(route, Mount):
        return set() if route.path == "" and route.name == auth.STATIC_MOUNT else {"MOUNT"}
    return set(route.methods or {"ANY"}) - {"HEAD"}


def served_routes(application) -> set[str]:
    return {f"{method} {route.path}" for route in flat_routes(application.routes) if route.path not in PAGES_AND_DOCS
            for method in ways_in(route)}


def missing_entries(served: set[str]) -> str:
    return (f"no entry for {', '.join(sorted(served))}: add it to ROUTES_BY_NEED in server_configs/permissions.py, "
            "as docs/development.md explains under Adding a route")


def test_every_route_the_server_offers_has_an_entry_and_no_entry_is_left_over(shipped_app):
    served = served_routes(shipped_app)
    assert len(served) > 150
    addon = {route for route in served if route.split(" ", 1)[1].startswith(tuple(auth.admin_only_addon_prefixes))}
    unlisted = served - addon - set(ROUTES)
    assert not unlisted, missing_entries(unlisted)
    left_over = set(ROUTES) - served
    assert not left_over, f"remove {', '.join(sorted(left_over))} from server_configs/permissions.py; nothing serves it"
    for route in addon:
        assert permissions.needs_of(*example_of(route)) == {permissions.FULL_ADMIN_AREA}


def test_a_route_without_an_entry_is_noticed():
    application = FastAPI()
    application.add_api_route("/api/brand-new", lambda: {}, methods=["GET"])
    assert served_routes(application) - set(ROUTES) == {"GET /api/brand-new"}
    assert "GET /api/brand-new" in missing_entries({"GET /api/brand-new"})
    assert "server_configs/permissions.py" in missing_entries({"GET /api/brand-new"})


def test_a_websocket_and_a_mounted_app_without_an_entry_are_noticed():
    application = FastAPI()
    application.add_api_websocket_route("/api/live", answering_websocket)
    application.mount("/files", FastAPI())
    assert served_routes(application) - set(ROUTES) == {"WEBSOCKET /api/live", "MOUNT /files"}


def test_a_route_is_listed_once_and_only_needs_permissions_that_exist():
    listed = [route for routes in permissions.ROUTES_BY_NEED.values() for route in routes]
    assert len(listed) == len(set(listed))
    markers = {permissions.ANYONE, permissions.SIGNED_IN}
    for needs in permissions.ROUTES_BY_NEED:
        assert needs and set(needs) <= permissions.EVERYTHING | markers


@pytest.mark.parametrize("route", ROUTES)
def test_each_route_opens_only_for_the_permissions_it_needs(route):
    method, path = example_of(route)
    needs = set(permissions.ROUTE_NEEDS[route]) - {permissions.ANYONE, permissions.SIGNED_IN}
    assert permissions.allows(frozenset(needs), method, path)
    assert permissions.allows(permissions.EVERYTHING, method, path)
    for name in permissions.PERMISSIONS:
        assert permissions.allows(frozenset({name}), method, path) == (needs <= {name}), (route, name)
        if name in needs:
            assert not permissions.allows(permissions.EVERYTHING - {name}, method, path), (route, name)


def refused_to_ordinary_accounts_before_roles(route: str) -> bool:
    method, path = example_of(route)
    if path.startswith(OLD_ADMIN_FOR_EVERY_METHOD) or route in OLD_REFUSED_IN_THE_HANDLER:
        return True
    return method != "GET" and path.startswith(OLD_ADMIN_PREFIXES)


@pytest.mark.parametrize("route", sorted(set(ROUTES) - NEW_ROUTES))
def test_an_ordinary_account_reaches_exactly_the_routes_it_did_before_roles(route):
    allowed = permissions.allows(permissions.EVERYONE, *example_of(route))
    assert allowed == (not refused_to_ordinary_accounts_before_roles(route))


def test_app_keys_can_only_ever_open_the_listed_routes():
    opened = {route for route in ROUTES if permissions.allows(permissions.FOR_KEYS, *example_of(route), signed_in=False)}
    assert opened == OPEN_TO_KEYS | OPEN_TO_ANYONE
    assert {route for route, needs in permissions.ROUTE_NEEDS.items() if permissions.ANYONE in needs} == OPEN_TO_ANYONE


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/brand-new"), ("GET", "/api/notes/"), ("GET", "/api//notes"), ("DELETE", "/api/notes"),
    ("GET", "/api/backup\n"), ("GET", "/api/notes/a/b"), ("TRACE", "/api/notes"), ("GET", "/api/backup/../notes"),
])
def test_an_address_without_an_entry_is_refused_even_to_an_admin(method, path):
    assert permissions.needs_of(method, path) is None
    assert not permissions.allows(permissions.EVERYTHING, method, path)


def test_a_need_that_is_not_a_known_permission_is_never_met(monkeypatch):
    index = {("GET", 2): [(permissions._path_pattern("/api/odd"), ("made.up",))]}
    monkeypatch.setattr(permissions, "_ROUTE_INDEX", index)
    assert not permissions.allows(permissions.EVERYTHING | {"made.up"}, "GET", "/api/odd")


def test_two_entries_for_one_address_need_both(monkeypatch):
    index = {("GET", 3): [(permissions._path_pattern("/api/things/{id}"), ("notes.read",)),
                          (permissions._path_pattern("/api/things/secret"), ("backup.manage",))]}
    monkeypatch.setattr(permissions, "_ROUTE_INDEX", index)
    assert permissions.needs_of("GET", "/api/things/secret") == {"notes.read", "backup.manage"}


def test_every_builtin_tool_names_its_permissions():
    assert set(permissions.TOOL_NEEDS) == builtin_tools._TOOL_NAMES
    for needs in permissions.TOOL_NEEDS.values():
        assert set(needs) <= permissions.EVERYTHING
    assert permissions.need_of_tool("brand_new_tool", False) not in permissions.EVERYTHING


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    users, sessions, keys = UserStore(str(tmp_path)), SessionStore(str(tmp_path)), AppKeyStore(str(tmp_path))
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "app_keys", keys)
    user_data.configure(str(tmp_path))
    application = FastAPI()
    auth.install(application, users, sessions, key_access.answer_for_key)
    for route in [*ROUTES, "GET /api/brand-new"]:
        method, template = route.split(" ", 1)
        application.add_api_route(template, lambda: {"reached": True}, methods=[method])
    users.upsert("admin@example.com", "Admin", "admin", fast_hash(PASSWORD))
    member = users.upsert("sam@example.com", "Sam", "user", fast_hash(PASSWORD))
    client = TestClient(application, base_url="https://testserver", headers=HEADERS)
    client.cookies.set(auth.SESSION_COOKIE, sessions.create(member.id, "testserver"))
    return client, member


async def answering_websocket(websocket: WebSocket):
    await websocket.accept()
    await websocket.send_json({"reached": True})
    await websocket.close()


class ReachedInsteadOfTheHandler:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        checks_keys_itself = scope["path"].startswith(auth.APP_KEY_PREFIX)
        if scope["type"] == "http" and not checks_keys_itself:
            await JSONResponse({"reached": True})(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class RunningServer:

    def __init__(self, application, data_dir: str):
        self.application = application
        self.roles = RoleStore(data_dir)
        self.role = self.roles.add("Tester", ["usage.read"])
        auth_routes.users.upsert("admin@example.com", "Admin", "admin", fast_hash(PASSWORD))
        self.member = auth_routes.users.upsert("sam@example.com", "Sam", "user", fast_hash(PASSWORD))
        auth_routes.users.update(self.member.id, role=self.role.id)
        self.stranger = TestClient(application, base_url="https://testserver", headers=HEADERS, follow_redirects=False)
        self.client = self.signed_in(self.member.id)
        self.admin = self.signed_in(auth_routes.users.find_by_email("admin@example.com").id)

    def signed_in(self, user_id: str) -> TestClient:
        client = TestClient(self.application, base_url="https://testserver", headers=HEADERS, follow_redirects=False)
        client.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(user_id, "testserver"))
        return client

    def hold(self, names) -> None:
        self.roles.change(self.role.id, None, sorted(names))


@pytest.fixture
def running_server(tmp_path, monkeypatch):
    prefixes = list(auth.admin_only_addon_prefixes)
    monkeypatch.setattr(auth_routes, "users", UserStore(str(tmp_path)))
    monkeypatch.setattr(auth_routes, "sessions", SessionStore(str(tmp_path)))
    monkeypatch.setattr(auth_routes, "app_keys", AppKeyStore(str(tmp_path)))
    monkeypatch.setattr(os, "fsync", lambda handle: None)
    user_data.configure(str(tmp_path))

    def load():
        spec = importlib.util.spec_from_file_location("server_under_test", os.path.join(ROOT, "server.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    application = built_server_app(load)
    application.user_middleware.append(Middleware(ReachedInsteadOfTheHandler))
    yield RunningServer(application, str(tmp_path))
    auth.admin_only_addon_prefixes[:] = prefixes


def reached(response) -> bool:
    return response.status_code == 200 and response.json() == {"reached": True}


def test_the_running_server_refuses_every_route_it_offers_without_the_right(running_server):
    offered = served_routes(running_server.application)
    assert len(offered) > 150
    for route in sorted(offered):
        method, path = example_of(route)
        needs = permissions.needs_of(method, path)
        assert needs, missing_entries({route})
        if permissions.ANYONE in needs:
            continue
        assert not reached(running_server.stranger.request(method, path)), f"{route} answers without a login"
        for need in sorted(needs - {permissions.SIGNED_IN}):
            running_server.hold(permissions.FOR_ROLES - {need})
            answer = running_server.client.request(method, path)
            assert answer.status_code in (401, 403), f"{route} opens without {need}"


def test_the_running_server_checks_a_listed_route_outside_api(running_server, monkeypatch):
    entry = (permissions._path_pattern("/previews/{id}"), ("backup.manage",))
    monkeypatch.setitem(permissions._ROUTE_INDEX, ("GET", 2), [*permissions._ROUTE_INDEX[("GET", 2)], entry])
    running_server.hold(permissions.FOR_ROLES)
    assert running_server.client.get("/previews/a").status_code == 403
    assert running_server.client.head("/previews/a").status_code == 403
    assert running_server.stranger.get("/previews/a").status_code == 303
    assert reached(running_server.admin.get("/previews/a"))


@pytest.mark.parametrize("prefix", ["/previews", "/assets/room", "/vendor/fonts/room", "/api/extra"])
def test_the_admin_prefix_of_an_add_on_is_refused_wherever_it_is(running_server, prefix):
    auth.admin_only_addon_prefixes.append(prefix)
    running_server.hold(permissions.FOR_ROLES)
    for path in (prefix, f"{prefix}/a/b", f"{prefix}/"):
        for method in ("GET", "HEAD", "POST", "DELETE"):
            assert running_server.client.request(method, path).status_code == 403, (method, path)
            assert running_server.stranger.request(method, path).status_code in (303, 401), (method, path)
        assert reached(running_server.admin.get(path))
    for path in (f"{prefix.upper()}/a", f"/{prefix}/a", f"/x/..{prefix}/a", "/x\\.." + prefix.replace("/", "\\"),
                 "/x%5C.." + prefix.replace("/", "%5C")):
        assert permissions.needs_of("GET", path) == {permissions.FULL_ADMIN_AREA}, path


def test_the_running_server_never_runs_an_unlisted_route_or_mounted_app(running_server):
    unlisted = FastAPI()
    unlisted.add_api_route("/unlisted/{id}", lambda: {}, methods=["GET"])
    unlisted.mount("/files", FastAPI())
    running_server.application.router.routes[:0] = [route for route in unlisted.routes if route.path not in PAGES_AND_DOCS]
    for path in ("/unlisted/a", "/files/a"):
        assert running_server.admin.get(path).status_code == 404, path
        assert running_server.stranger.get(path).status_code == 404, path
    assert reached(running_server.client.get("/index.html"))


def test_the_running_server_refuses_websockets_to_everyone(running_server):
    running_server.application.add_api_websocket_route("/api/live", answering_websocket)
    running_server.application.router.routes.insert(0, running_server.application.router.routes.pop())
    for client in (running_server.stranger, running_server.client, running_server.admin):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/live") as connection:
            connection.receive_json()


@pytest.mark.parametrize("path", ["/api/auth/users/", "/api/auth/users//", "/api/auth/users%0A", "/api/auth/users;a=1",
                                  "/api/auth/users/a/b/c", "/api/auth/users%20", "/api/backup/", "/api/backup.zip",
                                  "/api/backup%00", "/api/hardware/", "/api/arty-memory/", "/api/roles/", "/api/roles/a/"])
def test_an_admin_path_with_an_odd_ending_is_refused_like_the_path_itself(running_server, path):
    auth_routes.users.update(running_server.member.id, role="user")
    for method in ("GET", "HEAD", "POST", "PUT", "DELETE"):
        assert running_server.client.request(method, path).status_code == 403, method
        assert running_server.admin.request(method, path).status_code in (200, 404), method
    assert running_server.client.get("/api/notes/").status_code == 404


def test_a_head_request_needs_what_a_get_request_needs(running_server):
    running_server.hold(["usage.read"])
    assert permissions.needs_of("HEAD", "/api/notes") == {"notes.read"}
    assert running_server.client.head("/api/notes").status_code == 403
    running_server.hold(["notes.read"])
    assert running_server.client.head("/api/notes").status_code == 200


def test_the_running_checks_follow_the_table_for_every_route(stand_in, tmp_path, monkeypatch):
    client, member = stand_in
    monkeypatch.setattr(os, "fsync", lambda handle: None)
    roles = RoleStore(str(tmp_path))
    role = roles.add("Tester", ["usage.read"])
    auth_routes.users.update(member.id, role=role.id)
    for route in ROUTES:
        method, path = example_of(route)
        if path.startswith(auth.APP_KEY_PREFIX) or path in auth.SETUP_PATHS:
            continue
        needs = set(permissions.ROUTE_NEEDS[route]) - {permissions.ANYONE, permissions.SIGNED_IN}
        grantable = needs <= permissions.FOR_ROLES
        roles.change(role.id, None, sorted(needs & permissions.FOR_ROLES) or ["usage.read"])
        assert client.request(method, path).status_code == (200 if grantable else 403), route
        if needs:
            roles.change(role.id, None, sorted(permissions.FOR_ROLES - {sorted(needs)[0]}))
            assert client.request(method, path).status_code == 403, route
    assert client.get("/api/brand-new").status_code == 404


def test_an_unlisted_route_is_refused_to_an_admin_too(stand_in):
    client, member = stand_in
    auth_routes.users.update(member.id, role="admin")
    assert client.get("/api/notes").status_code == 200
    refused = client.get("/api/brand-new")
    assert refused.status_code == 404 and refused.json() == {"detail": "Not Found"}


def test_a_role_that_is_gone_or_unreadable_holds_nothing(stand_in, tmp_path):
    client, member = stand_in
    role = RoleStore(str(tmp_path)).add("Notes", ["notes.read"])
    auth_routes.users.update(member.id, role=role.id)
    assert client.get("/api/notes").status_code == 200
    (tmp_path / "roles.json").write_text("{ not json", encoding="utf-8")
    assert client.get("/api/notes").status_code == 403
    assert access.permissions_of_role("admin") == permissions.EVERYTHING
    (tmp_path / "roles.json").write_text("[]", encoding="utf-8")
    assert client.get("/api/notes").status_code == 403
