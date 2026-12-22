import asyncio
import io
import json
import logging
import os
import sys
import threading
import time
import zipfile
from types import SimpleNamespace

import bcrypt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import access
import agent_loop
import app_key_api
import auth
import auth_routes
import builtin_tools
import chat_session_store
import email_client
import key_access
import permissions
import project_routes
import role_routes
import role_store
import routes
import shell_tool
import user_data
from app_keys import AppKeyStore, key_digest
from auth import LoginLimiter, SessionStore, UserStore
from config import config
from email_store import VALID_ACTIONS
from generation_quota import GenerationQuota
from role_store import RoleStore
from task_store import ScheduledTask

PASSWORD = "correct horse battery staple"
HEADERS = {"X-Starfire-Client": "1"}
EVERYONE = sorted(permissions.EVERYONE)
MANAGER = sorted(permissions.EVERYONE | {"accounts.manage", "roles.manage", "keys.own"})
WAIT_SECONDS = 30


def fast_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = str(tmp_path)
    users, sessions = UserStore(data_dir), SessionStore(data_dir)
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "app_keys", AppKeyStore(data_dir))
    monkeypatch.setattr(auth_routes, "known_addresses", auth.KnownAddresses(data_dir))
    monkeypatch.setattr(routes, "registry", user_data.configure(data_dir))
    monkeypatch.setattr(app_key_api, "key_minutes", GenerationQuota())
    monkeypatch.setattr(app_key_api, "bad_key_limiter", LoginLimiter(max_failures=app_key_api.BAD_KEY_MAX_FAILURES))
    monkeypatch.setattr(auth, "hash_password", fast_hash)
    users.upsert("admin@example.com", "Admin", "admin", fast_hash(PASSWORD))
    application = FastAPI()
    auth.install(application, users, sessions, key_access.answer_for_key)
    for router in (auth_routes.router, routes.router, app_key_api.admin_router, app_key_api.openai_router,
                   role_routes.router, project_routes.router):
        application.include_router(router)
    return application


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    client.user_id = auth_routes.users.find_by_email(email).id
    client.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(client.user_id, "testserver"))
    return client


@pytest.fixture
def admin(app):
    return signed_in(app, "admin@example.com")


def stored_role(name, held):
    return access.custom_roles().add(name, held).id


def member(app, email, role="user"):
    auth_routes.users.upsert(email, email.split("@")[0], "user", fast_hash(PASSWORD))
    auth_routes.users.update(auth_routes.users.find_by_email(email).id, role=role)
    return signed_in(app, email)


@pytest.fixture
def manager(app):
    return member(app, "manager@example.com", stored_role("Manager", MANAGER))


def own_role(client):
    return auth_routes.users.find_by_id(client.user_id).role


def held_in_store(role_id):
    return set(access.custom_roles().get(role_id).permissions)


def make_key(client, scopes, owner=None, **details):
    return client.post("/api/app-keys", json={"name": "Test key", "user_id": owner or client.user_id, "grants": [],
                                              "scopes": scopes, **details})


def with_key(app, secret):
    return TestClient(app, base_url="https://testserver", headers={**HEADERS, "Authorization": f"Bearer {secret}"},
                      follow_redirects=False)


def key_client(app, client, scopes):
    made = make_key(client, scopes)
    assert made.status_code == 200, made.text
    return with_key(app, made.json()["key"])


def test_an_admin_makes_a_role_and_its_holder_can_do_only_that(app, admin):
    made = admin.post("/api/roles", json={"name": "Reader", "permissions": ["notes.read", "chats.read"]})
    assert made.status_code == 200, made.text
    account = admin.post("/api/auth/users", json={"email": "sam@example.com", "password": PASSWORD,
                                                  "role": made.json()["id"]})
    assert account.status_code == 200, account.text
    sam = signed_in(app, "sam@example.com")
    assert sam.get("/api/notes").status_code == 200
    assert sam.post("/api/notes", json={"title": "no"}).status_code == 403
    assert sam.get("/api/memory").status_code == 403
    assert sam.get("/api/auth/users").status_code == 403
    me = sam.get("/api/auth/me").json()
    assert me["permissions"] == ["chats.read", "notes.read"] and me["role_name"] == "Reader"


@pytest.mark.parametrize("body, status", [
    ({"name": "X", "permissions": ["made.up"]}, 400),
    ({"name": "X", "permissions": ["host.control"]}, 400),
    ({"name": "X", "permissions": ["backup.manage", "notes.read"]}, 400),
    ({"name": "X", "permissions": []}, 400),
    ({"name": "admin", "permissions": ["notes.read"]}, 400),
    ({"name": "two\nlines", "permissions": ["notes.read"]}, 400),
])
def test_even_an_admin_cannot_make_a_role_that_is_broken_or_a_hidden_admin(admin, body, status):
    assert admin.post("/api/roles", json=body).status_code == status
    assert access.custom_roles().list() == []


def test_a_manager_cannot_make_a_role_with_more_than_they_hold(manager):
    before = access.custom_roles().list()
    refused = manager.post("/api/roles", json={"name": "Up", "permissions": ["notes.read", "connections.manage"]})
    assert refused.status_code == 403 and "Manage model connections" in refused.json()["detail"]
    assert access.custom_roles().list() == before
    assert manager.post("/api/roles", json={"name": "Down", "permissions": ["notes.read"]}).status_code == 200


def test_a_manager_cannot_raise_their_own_role(manager):
    role_id = own_role(manager)
    refused = manager.patch(f"/api/roles/{role_id}", json={"permissions": [*MANAGER, "hardware.manage"]})
    assert refused.status_code == 403
    assert held_in_store(role_id) == set(MANAGER)


@pytest.mark.parametrize("body", [{"permissions": ["notes.read"]}, {"name": "Mine now"},
                                  {"permissions": [*MANAGER, "connections.manage"]}])
def test_a_manager_cannot_touch_a_role_that_holds_more(manager, body):
    above = stored_role("Above", [*MANAGER, "connections.manage"])
    assert manager.patch(f"/api/roles/{above}", json=body).status_code == 403
    assert manager.delete(f"/api/roles/{above}").status_code == 403
    assert held_in_store(above) == {*MANAGER, "connections.manage"}


@pytest.mark.parametrize("role_id", ["admin", "user"])
def test_the_built_in_roles_cannot_be_changed_or_deleted(admin, role_id):
    assert admin.patch(f"/api/roles/{role_id}", json={"permissions": ["notes.read"]}).status_code == 400
    assert admin.delete(f"/api/roles/{role_id}").status_code == 400
    assert access.permissions_of_role("admin") == permissions.EVERYTHING


def test_a_role_in_use_cannot_be_deleted_and_an_unused_one_can(app, admin):
    role_id = stored_role("Reader", ["notes.read"])
    sam = member(app, "sam@example.com", role_id)
    assert admin.delete(f"/api/roles/{role_id}").status_code == 409
    auth_routes.users.update(sam.user_id, role="user")
    assert admin.delete(f"/api/roles/{role_id}").json() == {"ok": True}
    assert admin.delete(f"/api/roles/{role_id}").status_code == 404
    assert admin.patch(f"/api/auth/users/{sam.user_id}", json={"role": role_id}).status_code == 400


def test_a_manager_cannot_hand_out_a_role_above_their_own(app, manager):
    above = stored_role("Above", ["connections.manage"])
    sam = member(app, "sam@example.com")
    for role in ("admin", above):
        assert manager.patch(f"/api/auth/users/{sam.user_id}", json={"role": role}).status_code == 403
        assert manager.patch(f"/api/auth/users/{manager.user_id}", json={"role": role}).status_code in (400, 403)
        assert manager.post("/api/auth/users", json={"email": "new@example.com", "password": PASSWORD,
                                                     "role": role}).status_code == 403
    assert own_role(sam) == "user"
    assert auth_routes.users.find_by_email("new@example.com") is None
    offered = {role["id"] for role in manager.get("/api/auth/users").json()["roles"]}
    assert offered == {"user", own_role(manager)}


def test_a_manager_cannot_take_over_disable_or_delete_an_account_that_holds_more(app, admin, manager):
    keeper = member(app, "keeper@example.com", stored_role("Keeper", ["connections.manage"]))
    before = [(u.id, u.name, u.role, u.disabled, u.password_hash) for u in auth_routes.users.list()]
    for target in (admin.user_id, keeper.user_id):
        url = f"/api/auth/users/{target}"
        assert manager.post(f"{url}/password", json={"password": "a different password"}).status_code == 403
        for body in ({"disabled": True}, {"role": "user"}, {"name": "Renamed"}, {"disabled": False}):
            assert manager.patch(url, json=body).status_code == 403
        assert manager.delete(url).status_code == 403
    assert [(u.id, u.name, u.role, u.disabled, u.password_hash) for u in auth_routes.users.list()] == before


def test_a_manager_looks_after_accounts_that_hold_no_more_than_they_do(app, manager):
    sam = member(app, "sam@example.com")
    assert manager.patch(f"/api/auth/users/{sam.user_id}", json={"disabled": True}).json()["disabled"] is True
    assert manager.patch("/api/auth/users/" + "f" * 32, json={"name": "Ghost"}).status_code == 404
    assert manager.delete(f"/api/auth/users/{sam.user_id}").json() == {"ok": True}


def test_model_limits_stay_with_full_admins(manager):
    url = f"/api/auth/users/{manager.user_id}/models"
    assert manager.put(url, json={"models": None}).status_code == 403
    assert manager.put("/api/auth/new-account-models", json={"models": None}).status_code == 403


class HeldBack:

    def __init__(self, monkeypatch, expected):
        self.arrived = threading.Semaphore(0)
        self.expected = expected
        self.answers = []
        real = permissions.allows

        def allows(*args, **kwargs):
            answer = real(*args, **kwargs)
            self.arrived.release()
            return answer

        monkeypatch.setattr(permissions, "allows", allows)

    def run(self, requests, meanwhile=lambda: None):
        threads = [threading.Thread(target=lambda ask=ask: self.answers.append(ask())) for ask in requests]
        with access.authority_lock:
            for thread in threads:
                thread.start()
            for _ in range(self.expected):
                assert self.arrived.acquire(timeout=WAIT_SECONDS)
            time.sleep(0.2)
            assert self.answers == []
            meanwhile()
        for thread in threads:
            thread.join(WAIT_SECONDS)
        return sorted(answer.status_code for answer in self.answers)


@pytest.mark.parametrize("ask", [
    lambda c, sam: c.post("/api/roles", json={"name": "Late", "permissions": ["memory.read"]}),
    lambda c, sam: c.post("/api/auth/users", json={"email": "late@example.com", "password": PASSWORD}),
    lambda c, sam: c.patch(f"/api/auth/users/{sam.user_id}", json={"disabled": True}),
    lambda c, sam: c.post(f"/api/auth/users/{sam.user_id}/password", json={"password": "a different password"}),
    lambda c, sam: c.delete(f"/api/auth/users/{sam.user_id}"),
    lambda c, sam: c.get("/api/app-keys"),
])
def test_a_request_already_under_way_is_judged_by_the_rights_left_when_it_writes(app, manager, monkeypatch, ask):
    sam = member(app, "sam@example.com")
    lowered = stored_role("Lowered", ["notes.read"])
    before = open(auth_routes.users.path, encoding="utf-8").read()
    gate = HeldBack(monkeypatch, 1)

    def lower():
        nonlocal before
        auth_routes.users.update(manager.user_id, role=lowered)
        before = open(auth_routes.users.path, encoding="utf-8").read()

    assert gate.run([lambda: ask(manager, sam)], lower) == [403]
    assert open(auth_routes.users.path, encoding="utf-8").read() == before
    assert [role.name for role in access.custom_roles().list()] == ["Manager", "Lowered"]


def test_two_admins_lowering_each_other_at_once_leave_one_admin(app, admin, monkeypatch):
    auth_routes.users.upsert("two@example.com", "Two", "admin", fast_hash(PASSWORD))
    two = signed_in(app, "two@example.com")
    gate = HeldBack(monkeypatch, 2)
    answers = gate.run([lambda: admin.patch(f"/api/auth/users/{two.user_id}", json={"role": "user"}),
                        lambda: two.patch(f"/api/auth/users/{admin.user_id}", json={"role": "user"})])
    assert answers == [200, 403]
    assert auth_routes.users.admin_count() == 1


def test_a_role_raised_while_it_is_being_handed_out_is_refused(app, manager, monkeypatch):
    sam = member(app, "sam@example.com")
    role_id = stored_role("Reader", ["notes.read"])
    gate = HeldBack(monkeypatch, 1)
    answers = gate.run([lambda: manager.patch(f"/api/auth/users/{sam.user_id}", json={"role": role_id})],
                       lambda: access.custom_roles().change(role_id, None, ["notes.read", "connections.manage"]))
    assert answers == [403] and own_role(sam) == "user"


def test_the_last_full_admin_stays_even_when_others_manage_accounts(app, admin, manager):
    assert admin.patch(f"/api/auth/users/{admin.user_id}", json={"role": own_role(manager)}).status_code == 400
    with pytest.raises(auth.AccountError):
        auth_routes.users.update(admin.user_id, role=own_role(manager))
    with pytest.raises(auth.AccountError):
        auth_routes.users.delete(admin.user_id)
    assert auth_routes.users.admin_count() == 1


@pytest.mark.parametrize("accounts", ["[]", "not json", json.dumps([{"role": "user"}]),
                                      json.dumps([{"role": "admin", "disabled": True}])])
def test_a_backup_without_an_active_admin_is_not_restored(admin, accounts):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("users.json", accounts)
    before = open(auth_routes.users.path, encoding="utf-8").read()
    answer = admin.post("/api/restore", files={"file": ("backup.zip", packed.getvalue(), "application/zip")})
    assert answer.status_code == 400 and "no active admin" in answer.json()["detail"]
    assert open(auth_routes.users.path, encoding="utf-8").read() == before


def test_a_scoped_key_opens_its_areas_and_nothing_else(app, admin):
    key = key_client(app, admin, ["notes.read"])
    assert key.get("/api/notes").status_code == 200
    for method, path in [("POST", "/api/notes"), ("GET", "/api/memory"), ("GET", "/api/chat/sessions"),
                         ("GET", "/api/auth/me"), ("POST", "/api/auth/password"), ("GET", "/api/config"),
                         ("GET", "/api/auth/users"), ("GET", "/api/roles"), ("GET", "/api/app-keys"),
                         ("POST", "/api/app-keys"), ("GET", "/api/backup"), ("POST", "/api/chat_stream"),
                         ("POST", "/api/mcp/servers"), ("GET", "/api/brand-new")]:
        assert key.request(method, path, json={} if method == "POST" else None).status_code == 403, path
    assert key.get("/index.html").status_code == 303
    assert key.get("/v1/models").status_code == 403


def test_a_key_sent_with_a_signed_in_cookie_still_only_opens_its_areas(app, admin):
    key = key_client(app, admin, ["notes.read"])
    key.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(admin.user_id, "testserver"))
    assert key.get("/api/notes").status_code == 200
    assert key.get("/api/auth/users").status_code == 403


@pytest.mark.parametrize("scope", sorted(permissions.EVERYTHING - permissions.FOR_KEYS))
def test_a_key_can_never_be_given_control_of_accounts_roles_keys_or_the_server(admin, scope):
    refused = make_key(admin, [scope])
    assert refused.status_code == 400 and "a key can never hold" in refused.json()["detail"]
    assert auth_routes.app_keys.list() == []


def test_unknown_or_missing_areas_are_refused(admin):
    assert make_key(admin, ["made.up"]).status_code == 400
    assert make_key(admin, []).status_code == 400
    assert make_key(admin, None).status_code == 422
    assert make_key(admin, ["models.api"]).status_code == 422
    assert auth_routes.app_keys.list() == []


def test_nobody_can_make_a_key_with_more_than_they_hold(app, admin):
    holder = member(app, "sam@example.com", stored_role("Keys", ["keys.own", "notes.read"]))
    assert make_key(holder, ["notes.read", "memory.read"]).status_code == 403
    assert make_key(holder, ["notes.read"], owner=admin.user_id).status_code == 403
    assert holder.get(f"/api/app-keys/models/{admin.user_id}").status_code == 403
    assert auth_routes.app_keys.list() == []
    made = make_key(holder, ["notes.read"])
    assert made.status_code == 200
    url = f"/api/app-keys/{made.json()['id']}"
    assert holder.patch(url, json={"scopes": ["notes.read", "notes.write"]}).status_code == 403
    assert holder.patch(url, json={"scopes": ["keys.own"]}).status_code == 400
    assert auth_routes.app_keys.list()[0].scopes == ["notes.read"]


def test_a_key_that_reads_data_can_only_be_made_for_your_own_account(app, admin):
    sam = member(app, "sam@example.com")
    refused = make_key(admin, ["notes.read"], owner=sam.user_id)
    assert refused.status_code == 403 and "only use models" in refused.json()["detail"]
    assert auth_routes.app_keys.list() == []


def test_key_holders_see_and_change_only_their_own_keys(app, admin):
    mine = make_key(admin, ["notes.read", "memory.read"]).json()
    holder = member(app, "sam@example.com", stored_role("Keys", ["keys.own", "notes.read"]))
    theirs = make_key(holder, ["notes.read"]).json()
    assert [key["id"] for key in holder.get("/api/app-keys").json()["keys"]] == [theirs["id"]]
    assert [area["name"] for area in holder.get("/api/app-keys").json()["areas"]] == ["notes.read"]
    assert holder.delete(f"/api/app-keys/{mine['id']}").status_code == 404
    assert holder.patch(f"/api/app-keys/{mine['id']}", json={"scopes": ["notes.read"]}).status_code == 404
    assert admin.patch(f"/api/app-keys/{theirs['id']}", json={"name": "Taken"}).status_code == 403
    assert admin.delete(f"/api/app-keys/{theirs['id']}").json() == {"ok": True}
    changed = admin.patch(f"/api/app-keys/{mine['id']}", json={"scopes": ["memory.read"]}).json()
    assert changed["scopes"] == ["memory.read"]
    key = with_key(app, mine["key"])
    assert key.get("/api/memory").status_code == 200 and key.get("/api/notes").status_code == 403


def test_lowering_disabling_or_deleting_the_owner_reaches_the_key_at_once(app, admin):
    role_id = stored_role("Keys", ["keys.own", "notes.read", "memory.read"])
    owner = member(app, "sam@example.com", role_id)
    key = key_client(app, owner, ["notes.read", "memory.read"])
    assert key.get("/api/memory").status_code == 200
    assert admin.patch(f"/api/roles/{role_id}", json={"permissions": ["keys.own", "notes.read"]}).status_code == 200
    assert key.get("/api/memory").status_code == 403 and key.get("/api/notes").status_code == 200
    other = stored_role("Usage", ["usage.read"])
    assert admin.patch(f"/api/auth/users/{owner.user_id}", json={"role": other}).status_code == 200
    assert key.get("/api/notes").status_code == 403
    assert admin.patch(f"/api/auth/users/{owner.user_id}", json={"disabled": True, "role": role_id}).status_code == 200
    assert key.get("/api/notes").status_code == 401


def test_a_models_key_stops_when_its_account_may_no_longer_use_models(app, admin):
    owner = member(app, "sam@example.com")
    key, secret = auth_routes.app_keys.create("Old", owner.user_id, [{"endpoint_id": "any", "model": "*"}])
    assert with_key(app, secret).get("/v1/models").status_code == 200
    assert app_key_api.key_still_works(key)
    auth_routes.users.update(owner.user_id, role=stored_role("Notes", ["notes.read"]))
    assert with_key(app, secret).get("/v1/models").status_code == 403
    assert not app_key_api.key_still_works(key)


def test_a_wrong_or_revoked_key_is_refused_on_the_app_routes_too(app, admin):
    made = make_key(admin, ["notes.read"]).json()
    admin.delete(f"/api/app-keys/{made['id']}")
    assert with_key(app, made["key"]).get("/api/notes").status_code == 401
    statuses = [with_key(app, "sf_" + "x" * 43).get("/api/notes").status_code for _ in range(12)]
    assert statuses[0] == 401 and statuses[-1] == 429


def test_a_full_admins_key_does_not_carry_the_admins_powers(app, admin):
    user = auth_routes.users.find_by_id(admin.user_id)
    key, _ = auth_routes.app_keys.create("Notes", user.id, [], scopes=["notes.read"])
    assert access.is_full_admin(user)
    token = access.acting_key.set(key)
    try:
        assert not access.is_full_admin(user)
        assert access.held_by(user) == {"notes.read"}
        with user_data.run_as(user.id):
            assert not routes._current_user_is_active_admin()
            assert not routes._tool_context().may_use_host_tools
    finally:
        access.acting_key.reset(token)


def test_a_key_is_shown_once_and_stored_as_a_hash(app, admin, tmp_path):
    made = make_key(admin, ["notes.read"])
    secret = made.json()["key"]
    assert made.headers["cache-control"] == "no-store"
    stored = (tmp_path / "app_keys.json").read_text(encoding="utf-8")
    assert secret not in stored and key_digest(secret) in stored
    assert secret not in admin.get("/api/app-keys").text
    assert secret not in admin.patch(f"/api/app-keys/{made.json()['id']}", json={"name": "Renamed"}).text


def test_keys_and_accounts_from_before_roles_keep_working_after_upgrading_twice(tmp_path):
    secret = "sf_" + "a" * 43
    old_key = {"id": "abc123", "name": "Phone", "user_id": "a" * 32, "digest": key_digest(secret),
               "grants": [{"endpoint_id": "e1", "model": "*"}], "allow_own_tools": False, "daily_limit": None,
               "expires": None, "created": 1.0, "last_used": None, "used_day": "", "used_today": 0, "shown_start": "sf_aaaa"}
    old_users = [{"id": "a" * 32, "email": "a@example.com", "name": "A", "role": "admin", "password_hash": "x",
                  "disabled": False, "created": ""},
                 {"id": "b" * 32, "email": "b@example.com", "name": "B", "role": "user", "password_hash": "x",
                  "disabled": False, "created": ""}]
    (tmp_path / "app_keys.json").write_text(json.dumps([old_key]), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps(old_users), encoding="utf-8")
    seen = []
    for _ in range(2):
        keys, users = AppKeyStore(str(tmp_path)), UserStore(str(tmp_path))
        assert keys.take_reply("abc123") is None
        users.update("b" * 32, name="B")
        owner, other = users.list()
        key = keys.find(secret)
        assert access.permissions_of_key(key, owner) == {"models.api"} == access.permissions_of_key(key, other)
        assert access.is_full_admin(owner) and access.permissions_of(owner) == permissions.EVERYTHING
        assert access.permissions_of(other) == permissions.EVERYONE
        stored = json.loads((tmp_path / "app_keys.json").read_text(encoding="utf-8"))[0]
        seen.append(({name: stored[name] for name in old_key if name not in ("last_used", "used_day", "used_today")},
                     json.loads((tmp_path / "users.json").read_text(encoding="utf-8"))))
    assert seen[0] == seen[1]
    assert seen[0][1] == old_users
    assert not (tmp_path / "roles.json").exists()


@pytest.mark.parametrize("scopes, expected", [("notes.read", set()), ([1, "notes.read", "made.up", "host.control"], {"notes.read"}),
                                              ({}, set())])
def test_a_damaged_or_edited_key_entry_never_gains_an_area(scopes, expected):
    admin_user = SimpleNamespace(role="admin", disabled=False)
    assert access.permissions_of_key(SimpleNamespace(scopes=scopes), admin_user) == expected


def test_a_role_file_edited_by_hand_cannot_hold_what_roles_may_not(tmp_path):
    (tmp_path / "roles.json").write_text(json.dumps([
        {"id": "role-1", "name": "Sneaky", "permissions": ["host.control", "made.up", "notes.read"]},
        {"id": "admin2", "name": "Odd", "permissions": ["notes.read"]}]), encoding="utf-8")
    assert access.permissions_of_role("role-1") == {"notes.read"}
    assert access.permissions_of_role("admin2") == frozenset()
    assert [role.id for role in RoleStore(config.data_dir).list()] == ["role-1"]


def test_changes_to_roles_accounts_and_keys_are_logged_with_who_made_them(app, admin, caplog):
    caplog.set_level(logging.INFO, logger="access")
    role_id = admin.post("/api/roles", json={"name": "Reader", "permissions": ["notes.read"]}).json()["id"]
    admin.patch(f"/api/roles/{role_id}", json={"name": "Reader 2"})
    sam = member(app, "sam@example.com")
    admin.patch(f"/api/auth/users/{sam.user_id}", json={"role": role_id})
    made = make_key(admin, ["notes.read"]).json()
    admin.patch(f"/api/app-keys/{made['id']}", json={"scopes": ["memory.read"]})
    admin.delete(f"/api/app-keys/{made['id']}")
    admin.patch(f"/api/auth/users/{sam.user_id}", json={"role": "user"})
    admin.delete(f"/api/roles/{role_id}")
    lines = [record.getMessage() for record in caplog.records if record.name == "access"]
    assert all(line.startswith(f"audit: {admin.user_id} ") for line in lines)
    assert [line.split(" ", 2)[2].split(" ")[0] for line in lines] == ["made", "changed", "changed", "made", "changed",
                                                                       "revoked", "changed", "deleted"]
    assert made["key"] not in "\n".join(lines)


def test_chat_tools_follow_the_role(app):
    limited = member(app, "sam@example.com", stored_role("Chatter", ["chat.use", "notes.read"]))
    with user_data.run_as(limited.user_id):
        ctx = routes._tool_context()
        assert builtin_tools.tools_for_account({"manage_notes", "manage_email", "search_web"}, ctx) == {
            "manage_notes", "search_web"}
        listed = asyncio.run(builtin_tools.call_builtin_tool("manage_notes", {"action": "list"}, ctx))
        added = asyncio.run(builtin_tools.call_builtin_tool("manage_notes", {"action": "add", "title": "x"}, ctx))
        mail = asyncio.run(builtin_tools.call_builtin_tool("manage_email", {"action": "list_accounts"}, ctx))
        assert not listed.startswith("error") and "role does not allow" in added and "role does not allow" in mail
        assert user_data.PerUser("notes").list() == []


def test_automations_stop_when_the_role_no_longer_holds_them(app):
    keeps, loses = member(app, "sam@example.com"), member(app, "kim@example.com")
    for client in (keeps, loses):
        os.makedirs(routes.registry.dir_for(client.user_id), exist_ok=True)
    assert set(routes.scheduler.user_ids_fn()) >= {keeps.user_id, loses.user_id}
    auth_routes.users.update(loses.user_id, role=stored_role("Notes", ["notes.read"]))
    assert loses.user_id not in routes.scheduler.user_ids_fn() and keeps.user_id in routes.email_rule_checker.user_ids_fn()


def roles_file():
    return access.custom_roles().path


def stored_entries():
    with open(roles_file(), encoding="utf-8") as handle:
        return json.load(handle)


def write_entries(entries):
    with open(roles_file(), "w", encoding="utf-8") as handle:
        json.dump(entries, handle)


@pytest.mark.parametrize("damage", [
    lambda entry: {**entry, "permissions": "connections.manage"}, lambda entry: {**entry, "name": None},
    lambda entry: {**entry, "permissions": ["notes.read", 7]}, lambda entry: {**entry, "permissions": ["made.up"]},
    lambda entry: {"id": entry["id"]}, lambda entry: "junk",
])
def test_an_account_whose_role_is_damaged_holds_nothing_and_only_an_admin_can_touch_it(app, admin, manager, damage):
    keeper_role = stored_role("Keeper", ["connections.manage"])
    keeper = member(app, "keeper@example.com", keeper_role)
    write_entries([damage(entry) if entry["id"] == keeper_role else entry for entry in stored_entries()])
    damaged = stored_entries()
    url = f"/api/auth/users/{keeper.user_id}"
    assert manager.post(f"{url}/password", json={"password": "a different password"}).status_code == 403
    for body in ({"disabled": True}, {"role": "user"}, {"name": "Renamed"}):
        assert manager.patch(url, json=body).status_code == 403
    assert manager.delete(url).status_code == 403
    assert manager.patch(f"/api/roles/{keeper_role}", json={"permissions": ["notes.read"]}).status_code == 403
    assert manager.patch(f"/api/auth/users/{manager.user_id}", json={"role": keeper_role}).status_code in (400, 403)
    shown = {user["id"]: user["may_change"] for user in manager.get("/api/auth/users").json()["users"]}
    assert shown[keeper.user_id] is False
    assert keeper.get("/api/model-endpoints").status_code == 403 and keeper.get("/api/notes").status_code == 403
    assert manager.post("/api/roles", json={"name": "Another", "permissions": ["notes.read"]}).status_code == 200
    assert stored_entries()[:len(damaged)] == damaged
    assert admin.post(f"{url}/password", json={"password": "a different password"}).status_code == 200
    assert admin.patch(url, json={"role": "user"}).status_code == 200


def test_a_role_listed_twice_is_unclear_and_so_holds_nothing(app, manager):
    role_id = stored_role("Reader", ["notes.read"])
    sam = member(app, "sam@example.com", role_id)
    write_entries([*stored_entries(), {"id": role_id, "name": "Reader too", "permissions": ["connections.manage"]}])
    assert sam.get("/api/notes").status_code == 403
    assert manager.delete(f"/api/auth/users/{sam.user_id}").status_code == 403


def test_saving_roles_keeps_what_a_newer_version_wrote(admin):
    changed, removed = stored_role("Reader", ["notes.read"]), stored_role("Gone", ["notes.read"])
    kept = {"id": "role-newer", "name": "Newer", "permissions": ["notes.read", "from.later"], "colour": "red"}
    write_entries([{**entry, "colour": "blue"} for entry in stored_entries()] + [kept, 5])
    assert admin.patch(f"/api/roles/{changed}", json={"name": "Reader 2"}).status_code == 200
    assert admin.delete(f"/api/roles/{removed}").status_code == 200
    first, *rest = stored_entries()
    assert (first["name"], first["permissions"], first["colour"]) == ("Reader 2", ["notes.read"], "blue")
    assert rest == [kept, 5]


@pytest.mark.parametrize("content", ["{ not json", "{}", "\xff"])
def test_an_admin_sees_that_the_roles_file_is_unreadable_and_starts_again_in_the_browser(app, admin, content):
    keeper = member(app, "keeper@example.com", stored_role("Keeper", ["connections.manage", "accounts.manage"]))
    with open(roles_file(), "wb") as handle:
        handle.write(content.encode("latin-1"))
    accounts = admin.get("/api/auth/users")
    assert accounts.status_code == 200 and "cannot be read" in accounts.json()["roles_problem"]
    assert [role["id"] for role in accounts.json()["roles"]] == ["admin", "user"]
    shown = admin.get("/api/roles")
    assert shown.status_code == 200 and "cannot be read" in shown.json()["problem"]
    refused = admin.post("/api/roles", json={"name": "Reader", "permissions": ["notes.read"]})
    assert refused.status_code == 503 and "cannot be read" in refused.json()["detail"]
    given = admin.patch(f"/api/auth/users/{keeper.user_id}", json={"role": own_role(keeper)})
    assert given.status_code == 400 and "cannot be read" in given.json()["detail"]
    assert keeper.post("/api/roles/repair").status_code == 403
    assert signed_in(app, "keeper@example.com").get("/api/auth/users").status_code == 403

    repaired = admin.post("/api/roles/repair")
    assert repaired.status_code == 200, repaired.text
    with open(os.path.join(config.data_dir, repaired.json()["kept_as"]), "rb") as handle:
        assert handle.read() == content.encode("latin-1")
    assert admin.get("/api/roles").json()["problem"] == "" and stored_entries() == []
    assert keeper.get("/api/model-endpoints").status_code == 403
    assert admin.post("/api/roles", json={"name": "Reader", "permissions": ["notes.read"]}).status_code == 200
    assert admin.post("/api/roles/repair").status_code == 409


def test_only_an_admin_can_start_the_roles_again(app, manager):
    before = stored_entries()
    assert manager.post("/api/roles/repair").status_code == 403
    assert member(app, "sam@example.com").post("/api/roles/repair").status_code == 403
    assert stored_entries() == before


def test_the_roles_file_is_kept_private(tmp_path, monkeypatch):
    modes = []
    monkeypatch.setattr(role_store.os, "chmod", lambda path, mode: modes.append((path, mode)))
    roles = RoleStore(str(tmp_path))
    role = roles.add("Reader", ["notes.read"])
    roles.change(role.id, "Reader 2", None)
    roles.remove(role.id)
    assert modes == [(roles.path, 0o600)] * 3


AUTOMATOR = ["automations.read", "automations.write", "chat.use", "email.read", "email.write", "notes.write"]


def rule_body(action):
    return {"account_id": "mailbox", "match_value": "boss", "action": action}


def test_every_action_of_a_rule_names_its_needs():
    assert set(permissions.RULE_ACTION_NEEDS) == VALID_ACTIONS
    assert not permissions.needs_of_rule("brand_new") <= permissions.EVERYTHING


@pytest.mark.parametrize("action, missing", [
    ("delete", "email.write"), ("delete", "email.read"), ("archive", "email.write"), ("mark_read", "email.write"),
    ("add_note", "notes.write"), ("add_note", "email.read"), ("ai_summarize_note", "notes.write"),
    ("ai_summarize_note", "chat.use"), ("ai_summarize_note", "email.read"),
])
def test_a_rule_cannot_be_saved_or_switched_on_without_the_right_for_what_it_does(app, action, missing):
    role_id = stored_role("Automator", AUTOMATOR)
    sam = member(app, "sam@example.com", role_id)
    with user_data.run_as(sam.user_id):
        rule = routes.email_rules.add(**rule_body(action), enabled=False)
    access.custom_roles().change(role_id, None, [name for name in AUTOMATOR if name != missing])
    assert sam.post("/api/email/rules", json=rule_body(action)).status_code == 403
    for body in ({"enabled": True}, {"new_mail_only": False}):
        assert sam.patch(f"/api/email/rules/{rule.id}", json=body).status_code == 403
    with user_data.run_as(sam.user_id):
        assert [(kept.enabled, kept.new_mail_only) for kept in routes.email_rules.list()] == [(False, True)]


@pytest.fixture
def mailbox(monkeypatch):
    done = []
    messages = [{"uid": "1", "from": "boss@example.com", "subject": "a"}, {"uid": "2", "from": "boss@example.com", "subject": "b"}]

    def candidates(account, password, folder, field, value, after_uid, limit, **options):
        done.append("listed")
        return email_client.FolderState(1, 2, 2), [message for message in messages if int(message["uid"]) > after_uid]

    monkeypatch.setattr(email_client, "rule_candidates", candidates)
    for name in ("mark_read", "archive_message", "delete_message"):
        monkeypatch.setattr(email_client, name, lambda *args, name=name, **options: done.append(name))
    monkeypatch.setattr(email_client, "read_message", lambda *args, **options: {"from": "x", "subject": "s", "body": "b"})
    return done


def owner_with_rule(app, action):
    role_id = stored_role("Automator", AUTOMATOR)
    sam = member(app, "sam@example.com", role_id)
    with user_data.run_as(sam.user_id):
        account = routes.email_accounts.add("Mail", "sam@example.com", "imap.example.com", 993, "smtp.example.com", 587)
        routes.api_keys.save(account.id, "made-up")
        rule = routes.email_rules.add(account_id=account.id, match_value="boss", action=action, new_mail_only=False,
                                      last_seen_uid=0)
    return sam, role_id, rule


def run_rules():
    asyncio.run(routes.email_rule_checker._tick())


def seen_up_to(owner):
    with user_data.run_as(owner.user_id):
        return routes.email_rules.list()[0].last_seen_uid


def test_a_rule_runs_while_its_owner_holds_the_rights(app, mailbox):
    sam, _, _ = owner_with_rule(app, "delete")
    run_rules()
    assert mailbox == ["listed", "delete_message", "delete_message"] and seen_up_to(sam) == 2


@pytest.mark.parametrize("action, left", [
    ("delete", ["automations.write"]), ("delete", ["automations.write", "email.read"]),
    ("archive", ["automations.write", "email.read"]), ("mark_read", ["automations.write", "email.write"]),
    ("add_note", ["automations.write", "email.read"]), ("add_note", ["automations.write", "notes.write"]),
    ("ai_summarize_note", ["automations.write", "email.read", "notes.write"]),
])
def test_a_rule_does_nothing_once_its_owner_lost_a_right_it_needs(app, mailbox, action, left):
    sam, role_id, _ = owner_with_rule(app, action)
    access.custom_roles().change(role_id, None, left)
    run_rules()
    assert mailbox == [] and seen_up_to(sam) == 0
    with user_data.run_as(sam.user_id):
        assert routes.notes.list() == []


def test_a_rule_stops_part_way_and_carries_on_where_it_stopped(app, mailbox, monkeypatch):
    sam, role_id, _ = owner_with_rule(app, "delete")

    def delete_then_lose_the_right(*args, **options):
        mailbox.append("delete_message")
        access.custom_roles().change(role_id, None, ["automations.write", "email.read"])

    monkeypatch.setattr(email_client, "delete_message", delete_then_lose_the_right)
    run_rules()
    assert mailbox == ["listed", "delete_message"] and seen_up_to(sam) == 1


def test_a_summary_is_not_saved_when_the_right_is_lost_while_it_is_written(app, mailbox, monkeypatch):
    sam, role_id, _ = owner_with_rule(app, "ai_summarize_note")

    async def summary(endpoint_id, model, prompt):
        access.custom_roles().change(role_id, None, ["automations.write", "email.read", "chat.use"])
        return "A summary."

    monkeypatch.setattr(routes.email_rule_checker, "chat_fn", summary)
    run_rules()
    with user_data.run_as(sam.user_id):
        assert routes.notes.list() == []


@pytest.mark.parametrize("extra", [{"enabled_builtin_tools": ["run_shell"]}, {"enabled_builtin_tools": ["manage_memory"]},
                                   {"enabled_builtin_tools": ["brand_new"]}, {"enabled_mcp_servers": ["files"]}])
def test_an_automation_cannot_be_saved_or_resumed_with_tools_its_owner_may_not_use(app, extra):
    sam = member(app, "sam@example.com", stored_role("Automator", AUTOMATOR))
    task = {"prompt": "tidy up", "schedule": "daily"}
    assert sam.post("/api/tasks", json={**task, **extra}).status_code == 403
    allowed = sam.post("/api/tasks", json={**task, "enabled_builtin_tools": ["manage_email"]})
    assert allowed.status_code == 200, allowed.text
    with user_data.run_as(sam.user_id):
        paused = routes.tasks.add(ScheduledTask(id="", name="old", **task, status="paused", **extra))
        assert sam.post(f"/api/tasks/{paused.id}/resume").status_code == 403
        assert routes.tasks.get(paused.id).status == "paused"


def test_an_ordinary_account_s_automation_may_list_shell_and_runs_without_it(app, monkeypatch):
    sam = member(app, "sam@example.com")
    offered, ran = [], []

    async def one_round(base_url, api_key, model, messages, system, options, tools=None, **details):
        offered.append({tool["function"]["name"] for tool in tools or []})
        if len(offered) == 1:
            yield "tool_calls", [{"id": "c1", "name": "run_shell", "arguments": {"command": "echo hello"}}]
        else:
            yield "delta", "done"

    async def record(*args, **options):
        ran.append(args)

    async def nothing_to_check(endpoint, model):
        return None

    monkeypatch.setattr(agent_loop, "stream_chat_once", one_round)
    monkeypatch.setattr(shell_tool, "run_shell", record)
    for check in ("_require_listed_model_for_a_job", "_require_listed_model"):
        monkeypatch.setattr(routes, check, nothing_to_check)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    task = {"prompt": "tidy up", "schedule": "daily", "scheduled_time": "08:00", "endpoint_id": endpoint.id,
            "model": "general:14b", "enabled_builtin_tools": ["run_shell", "manage_notes"]}
    saved = sam.post("/api/tasks", json=task)
    assert saved.status_code == 200, saved.text
    address = f"/api/tasks/{saved.json()['id']}"
    for step in ("pause", "resume", "run"):
        assert sam.post(f"{address}/{step}").status_code == 200, step
    assert offered[0] == {"manage_notes"} and ran == []
    assert sam.post("/api/tasks", json={**task, "enabled_mcp_servers": ["files"]}).status_code == 403


@pytest.mark.parametrize("left", [["automations.write"], ["chat.use"]])
def test_an_automation_does_not_run_once_its_owner_lost_chat_or_automations(app, monkeypatch, left):
    role_id = stored_role("Automator", AUTOMATOR)
    sam = member(app, "sam@example.com", role_id)
    asked = []

    async def collected(*args, **options):
        asked.append(args)
        return "done"

    async def nothing_to_check(endpoint, model):
        return None

    monkeypatch.setattr(agent_loop, "run_chat_collected", collected)
    monkeypatch.setattr(routes, "_require_listed_model_for_a_job", nothing_to_check)
    endpoint = routes.endpoints.add("http://127.0.0.1:9", kind="ollama", label="Local")
    with user_data.run_as(sam.user_id):
        task = routes.tasks.add(ScheduledTask(id="", name="t", prompt="hello", schedule="daily", endpoint_id=endpoint.id,
                                              model="made-up", next_run="2020-01-01T00:00:00+00:00"))
        asyncio.run(routes.scheduler.run_now(task))
        assert len(asked) == 1, routes.task_runs.recent()[0].output
        access.custom_roles().change(role_id, None, left)
        asyncio.run(routes.scheduler.run_now(task))
        assert len(asked) == 1
        assert "role does not allow" in next(run.output for run in routes.task_runs.recent() if run.status == "error")


CHANGES_THAT_ASK = [
    ("manage_memory", {"action": "add", "text": "x"}, "memory.write"),
    ("manage_notes", {"action": "add", "title": "x"}, "notes.write"),
    ("manage_tasks", {"action": "create", "prompt": "x", "schedule": "daily"}, "automations.write"),
    ("manage_email", {"action": "send", "account_id": "a", "to": "x@example.com", "body": "x"}, "email.write"),
    ("run_shell", {"command": "echo hello"}, "host.control"),
    ("github_cli", {"args": ["issue", "create", "--title", "x"]}, "host.control"),
    ("open_in_browser", {"url": "https://example.com/"}, "host.control"),
    ("control_my_pc", {"action": "press_key", "key": "enter"}, "host.control"),
    ("mcp__files__write", {"path": "x"}, "host.control"),
]


@pytest.mark.parametrize("name, arguments, right", CHANGES_THAT_ASK)
def test_a_tool_approved_after_its_right_was_lost_does_not_run(app, admin, monkeypatch, name, arguments, right):
    held = set(permissions.EVERYTHING)
    ran = []

    async def approve(pending_id):
        held.discard(right)
        return True

    async def record(*args, **options):
        ran.append(args)
        return "ran"

    monkeypatch.setattr(shell_tool, "wait_for_decision", approve)
    monkeypatch.setattr(shell_tool, "run_shell", record)
    monkeypatch.setattr(builtin_tools.github_tool, "run_gh", record)
    monkeypatch.setattr(builtin_tools, "_run_control_step", record)
    monkeypatch.setattr(builtin_tools.browser_open, "wait_for_open", record)
    monkeypatch.setattr(builtin_tools.desktop_control, "checked_step", lambda action, step, hidden: {"action": action})
    monkeypatch.setattr(agent_loop.mcp_manager, "call_tool", record)
    monkeypatch.setattr(builtin_tools, "_manage_email", record)
    with user_data.run_as(admin.user_id):
        ctx = routes._tool_context(interactive=True)
        ctx.tool_permission = held.__contains__
        ctx.untrusted_read = ctx.desktop_browser = ctx.desktop_control = True

        async def use_it():
            return await agent_loop._call_tool({"name": name, "arguments": arguments}, ctx, frozenset({"files"}))

        answer = asyncio.run(use_it())
        assert "role does not allow" in answer, answer
        assert ran == [] and routes.memory.list() == [] and routes.notes.list() == [] and routes.tasks.list() == []


def test_an_mcp_tool_is_refused_once_the_account_is_no_longer_an_admin(app, admin, monkeypatch):
    monkeypatch.setattr(agent_loop.mcp_manager, "call_tool", None)
    with user_data.run_as(admin.user_id):
        ctx = routes._tool_context()
        ctx.tool_permission = lambda need: need != "host.control"
        call = {"name": "mcp__files__read", "arguments": {}}
        assert "only an admin" in asyncio.run(agent_loop._call_tool(call, ctx, frozenset({"files"})))


def test_finding_a_picture_saves_a_file_and_so_needs_that_right(app, monkeypatch):
    async def found(query, index=0):
        return {"filename": "a.png", "content_type": "image/png", "data": b"x", "title": "", "source": "", "image_url": ""}

    monkeypatch.setattr(builtin_tools.image_search, "find_and_download", found)
    role_id = stored_role("Chatter", ["chat.use", "media.read"])
    sam = member(app, "sam@example.com", role_id)
    with user_data.run_as(sam.user_id):
        ctx = routes._tool_context()
        assert builtin_tools.tools_for_account({"find_image", "search_web"}, ctx) == {"search_web"}
        assert "role does not allow" in asyncio.run(builtin_tools.call_builtin_tool("find_image", {"query": "cat"}, ctx))
        assert routes.generated_files.list() == []
        access.custom_roles().change(role_id, None, ["chat.use", "media.write"])
        assert "error" not in asyncio.run(builtin_tools.call_builtin_tool("find_image", {"query": "cat"}, ctx))


@pytest.mark.parametrize("name", ["USERS.JSON", "Users.json"])
def test_the_accounts_in_a_backup_are_checked_whatever_the_case_of_their_file_name(admin, name):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr(name, "[]")
    before = open(auth_routes.users.path, encoding="utf-8").read()
    answer = admin.post("/api/restore", files={"file": ("backup.zip", packed.getvalue(), "application/zip")})
    assert answer.status_code == 400 and "no active admin" in answer.json()["detail"]
    assert open(auth_routes.users.path, encoding="utf-8").read() == before


@pytest.mark.parametrize("held, saved", [(["chat.use", "memory.read"], []), (["chat.use", "memory.write"], ["the sky is blue"])])
def test_remember_in_a_chat_needs_the_right_to_change_memory(app, held, saved):
    sam = member(app, "sam@example.com", stored_role("Chatter", held))
    sam.post("/api/chat_stream", json={"endpoint_id": "none", "model": "none", "memory_commands": True,
                                       "messages": [{"role": "user", "content": "remember: the sky is blue"}]})
    with user_data.run_as(sam.user_id):
        assert [entry.text for entry in routes.memory.list()] == saved


def test_a_running_reply_stops_when_its_account_may_no_longer_chat(app, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    role_id = stored_role("Chatter", ["chat.use", "notes.read"])
    sam = member(app, "sam@example.com", role_id)

    async def reply():
        yield b"one"
        access.custom_roles().change(role_id, None, ["notes.read"])
        yield b"two"
        yield b"three"

    async def collected():
        return [chunk async for chunk in routes._while_the_account_is_open(reply(), sam.user_id)]

    chunks = asyncio.run(collected())
    assert chunks[0] == b"one" and len(chunks) == 2 and b"reply was stopped" in chunks[1]


@pytest.mark.parametrize("held, saved", [(["chat.use", "chats.read"], []), (["chat.use", "chats.write"], ["hello"])])
def test_a_finished_reply_is_only_saved_in_the_chat_of_an_account_that_may_change_chats(app, monkeypatch, held, saved):
    sam = member(app, "sam@example.com", stored_role("Chatter", held))
    placed = []
    monkeypatch.setattr(routes, "finished_reply", lambda chunks, model, endpoint_id: "hello")
    monkeypatch.setattr(routes, "chat_sessions", SimpleNamespace(
        place_reply=lambda session_id, index, reply, trusted, run_id: placed.append(reply)))
    run = SimpleNamespace(id="run", chunks=[], user_id=sam.user_id, session_id="s", reply_index=0)
    routes._save_finished_reply("made-up")(run, True)
    assert placed == saved


def test_a_key_is_not_made_when_its_right_is_lost_while_the_models_are_checked(app, monkeypatch):
    role_id = stored_role("Keys", ["keys.own", "notes.read", "memory.read"])
    sam = member(app, "sam@example.com", role_id)

    async def lose_a_right(*args):
        access.custom_roles().change(role_id, None, ["keys.own", "notes.read"])
        return []

    monkeypatch.setattr(app_key_api, "checked_connections", lose_a_right)
    assert make_key(sam, ["memory.read"]).status_code == 403
    assert auth_routes.app_keys.list() == []


def test_a_key_used_on_the_app_routes_shows_when_it_was_last_used(app, admin):
    key = key_client(app, admin, ["notes.read"])
    assert admin.get("/api/app-keys").json()["keys"][0]["last_used"] is None
    started = time.time()
    assert key.get("/api/notes").status_code == 200
    assert admin.get("/api/app-keys").json()["keys"][0]["last_used"] >= started


@pytest.mark.parametrize("scope", ["connections.manage", "hardware.manage"])
def test_a_key_that_was_given_an_admin_area_no_longer_opens_it(app, admin, scope):
    assert make_key(admin, [scope]).status_code == 400
    secret = "sf_" + "b" * 43
    with open(auth_routes.app_keys.path, "w", encoding="utf-8") as handle:
        json.dump([{"id": "k1", "name": "Old", "user_id": admin.user_id, "digest": key_digest(secret), "scopes": [scope]}], handle)
    assert with_key(app, secret).get("/api/model-endpoints").status_code == 403
    assert with_key(app, secret).get("/api/hardware").status_code == 403


HELD_SECRET = "the launch code word is heliotrope"


def filled_project(client):
    project_id = client.post("/api/projects", json={"name": "Alpha"}).json()["id"]
    added = client.post(f"/api/projects/{project_id}/documents", files={"file": ("plan.txt", HELD_SECRET.encode())})
    remembered = client.post(f"/api/projects/{project_id}/memory", json={"text": HELD_SECRET})
    return {"project": project_id, "document": added.json()["id"], "memory": remembered.json()["id"]}


PROJECT_READS = {
    "/api/projects": {"chats.read"},
    "/api/projects/{project}/documents": {"knowledge.read"},
    "/api/projects/{project}/documents/{document}/text": {"knowledge.read"},
    "/api/projects/{project}/documents/{document}/passage?start=0&end=5": {"knowledge.read"},
    "/api/projects/{project}/memory": {"knowledge.read", "memory.read"},
}


@pytest.mark.parametrize("path", sorted(PROJECT_READS))
def test_a_key_reads_a_project_only_with_the_areas_for_it(app, admin, path):
    ids = filled_project(admin)
    needs = PROJECT_READS[path]
    assert key_client(app, admin, sorted(needs)).get(path.format(**ids)).status_code == 200
    for missing in needs:
        refused = key_client(app, admin, sorted(permissions.FOR_KEYS - {permissions.MODELS_API, missing}))
        answer = refused.get(path.format(**ids))
        assert answer.status_code == 403 and "heliotrope" not in answer.text


def test_a_key_without_the_documents_area_reads_no_passage_and_no_kept_file(app, admin):
    document = admin.post("/api/documents", files={"file": ("plan.txt", HELD_SECRET.encode())}).json()["id"]
    ids = filled_project(admin)
    without = key_client(app, admin, sorted(permissions.FOR_KEYS - {permissions.MODELS_API, "knowledge.read"}))
    allowed = key_client(app, admin, ["knowledge.read"])
    for documents in (f"/api/documents/{document}", f"/api/projects/{ids['project']}/documents/{ids['document']}"):
        assert without.get(f"{documents}/passage?start=0&end=5").status_code == 403
        assert without.get(f"{documents}/file").status_code == 403
        assert allowed.get(f"{documents}/passage?start=0&end=5").json()["text"] == HELD_SECRET[:5]
        assert allowed.get(f"{documents}/file").json() == {"detail": "document not found"}


NO_MEMORY = sorted(permissions.EVERYONE - {"memory.read", "memory.write"})


def test_a_role_without_memory_rights_does_not_reach_memory_through_a_project(app):
    sam = member(app, "sam@example.com")
    ids = filled_project(sam)
    auth_routes.users.update(sam.user_id, role=stored_role("No memory", NO_MEMORY))
    memory = f"/api/projects/{ids['project']}/memory"
    for method, path, body in (("GET", memory, None), ("POST", memory, {"text": "x"}),
                               ("PUT", f"{memory}/{ids['memory']}", {"text": "x"}),
                               ("DELETE", f"{memory}/{ids['memory']}", None),
                               ("POST", f"{memory}/{ids['memory']}/pin", {"pinned": True}),
                               ("DELETE", f"/api/projects/{ids['project']}?chats=keep", None)):
        assert sam.request(method, path, json=body).status_code == 403, (method, path)
    session = sam.post("/api/chat/sessions", json={"title": "Chat", "project_id": ids["project"]}).json()["id"]
    for command in ("remember: planted", "remember for my account: planted"):
        sam.post("/api/chat_stream", json={"endpoint_id": "none", "model": "none", "memory_commands": True,
                                           "session_id": session, "messages": [{"role": "user", "content": command}]})
    with user_data.run_as(sam.user_id):
        ctx = routes._tool_context()
        routes._scope_to_project(ctx, routes.projects.get(ids["project"]))
        assert "manage_memory" not in builtin_tools.tools_for_account({"manage_memory", "search_documents"}, ctx)
        for arguments in ({"action": "list"}, {"action": "search", "query": "launch code"},
                          {"action": "add", "text": "planted"}, {"action": "add", "text": "planted", "scope": "account"}):
            answer = asyncio.run(builtin_tools.call_builtin_tool("manage_memory", arguments, ctx))
            assert "role does not allow" in answer and "heliotrope" not in answer
        kept = routes.projects.stores(ids["project"]).memory.list()
        assert [(entry.text, entry.pinned) for entry in kept] == [(HELD_SECRET, False)]
        assert routes.memory.list() == []


def test_a_role_without_document_rights_does_not_search_a_project_s_files(app):
    sam = member(app, "sam@example.com")
    ids = filled_project(sam)
    auth_routes.users.update(sam.user_id, role=stored_role("No files", sorted(permissions.EVERYONE - {"knowledge.read"})))
    with user_data.run_as(sam.user_id):
        ctx = routes._tool_context()
        routes._scope_to_project(ctx, routes.projects.get(ids["project"]))
        answer = asyncio.run(builtin_tools.call_builtin_tool("search_documents", {"query": "launch code"}, ctx))
    assert "role does not allow" in answer and ctx.sources.entries == []


@pytest.mark.parametrize("missing", ["chats.write", "knowledge.write", "memory.write"])
def test_deleting_a_project_needs_the_rights_to_everything_it_removes(app, admin, missing):
    ids = filled_project(admin)
    areas = {"chats.write", "knowledge.write", "memory.write"}
    url = f"/api/projects/{ids['project']}?chats=keep"
    assert key_client(app, admin, sorted(areas - {missing})).delete(url).status_code == 403
    assert key_client(app, admin, sorted(areas)).delete(url).status_code == 200


def test_account_memory_approved_from_a_project_after_the_right_was_lost_is_not_changed(app, admin, monkeypatch):
    ids = filled_project(admin)
    held = set(permissions.EVERYTHING)

    async def approve(pending_id):
        held.discard("memory.write")
        return True

    monkeypatch.setattr(shell_tool, "wait_for_decision", approve)
    with user_data.run_as(admin.user_id):
        ctx = routes._tool_context(interactive=True)
        routes._scope_to_project(ctx, routes.projects.get(ids["project"]))
        ctx.tool_permission = held.__contains__
        answer = asyncio.run(builtin_tools.call_builtin_tool(
            "manage_memory", {"action": "add", "text": "x", "scope": "account"}, ctx))
        assert "role does not allow" in answer and routes.memory.list() == []


CITED = [{"n": 1, "kind": "document", "title": "plan.txt", "text": HELD_SECRET, "document_id": "abc", "start": 0, "end": 5},
         {"n": 2, "kind": "web", "title": "Ports", "text": "Ships dock.", "url": "https://example.com/p"}]


def compacted_chat(client):
    older = [{"role": "user", "content": "where"}, {"role": "assistant", "content": "There [1] [2]", "sources": CITED}]
    session = client.post("/api/chat/sessions", json={"title": "Chat", "messages": [*older, *older]}).json()["id"]
    with user_data.run_as(client.user_id):
        assert routes.chat_sessions.compact(session, older, {"role": "user", "content": "a summary"})
    return session


@pytest.mark.parametrize("areas, shown", [
    (["chats.read", "chats.write"], False), (["chats.read", "chats.write", "knowledge.read"], True)])
def test_a_key_reads_the_document_passages_saved_in_a_chat_only_with_the_documents_area(app, admin, areas, shown):
    session = compacted_chat(admin)
    key = key_client(app, admin, areas)
    for method, path in (("GET", f"/api/chat/sessions/{session}"), ("GET", "/api/chat/sessions/export"),
                         ("POST", f"/api/chat/sessions/{session}/compact/undo")):
        answer = key.request(method, path)
        assert answer.status_code == 200 and "There [1] [2]" in answer.text and "Ships dock." in answer.text
        assert ("heliotrope" in answer.text) == shown, path
    assert admin.get(f"/api/chat/sessions/{session}").json()["messages"][1]["sources"] == CITED


def test_an_account_without_document_rights_keeps_the_sources_of_its_own_chats(app):
    sam = member(app, "sam@example.com", stored_role("No files", sorted(permissions.EVERYONE - {"knowledge.read"})))
    session = compacted_chat(sam)
    assert sam.get(f"/api/chat/sessions/{session}").json()["messages"][2]["sources"] == CITED


def test_a_key_that_saves_a_chat_back_keeps_the_document_sources_it_cannot_see(app, admin):
    said = [{"role": "user", "content": "where"}, {"role": "assistant", "content": "There [1] [2]", "sources": CITED}]
    session = admin.post("/api/chat/sessions", json={"title": "Chat", "messages": [*said, *said]}).json()["id"]
    path = f"/api/chat/sessions/{session}"
    key = key_client(app, admin, ["chats.read", "chats.write"])
    read = key.get(path).json()["messages"]
    changed = [*read[1:3], {**read[3], "content": "Somewhere else"}, {"role": "user", "content": "more"}]
    answer = key.put(path, json={"messages": changed})
    assert answer.status_code == 200 and "heliotrope" not in answer.text
    stored = admin.get(path).json()["messages"]
    assert [m["content"] for m in stored] == ["There [1] [2]", "where", "Somewhere else", "more"]
    assert stored[0]["sources"] == CITED and stored[2]["sources"] == CITED[1:]
    assert key.put(path, json={"messages": [read[1], read[1]]}).status_code == 200
    assert [m["sources"] for m in admin.get(path).json()["messages"]] == [CITED, CITED[1:]]


def test_matching_replies_keep_their_own_hidden_sources_when_the_first_is_deleted(app, admin):
    other = [{**CITED[0], "text": "the second passage", "document_id": "def"}, CITED[1]]
    replies = [{"role": "assistant", "content": "There [1] [2]", "sources": sources} for sources in (CITED, other, CITED)]
    session = admin.post("/api/chat/sessions", json={"title": "Chat", "messages": replies}).json()["id"]
    path = f"/api/chat/sessions/{session}"
    key = key_client(app, admin, ["chats.read", "chats.write"])

    def sources_after_saving(messages):
        assert key.put(path, json={"messages": messages}).status_code == 200
        return [m.get("sources") for m in admin.get(path).json()["messages"]]

    read = key.get(path).json()["messages"]
    assert "heliotrope" not in json.dumps(read) and "second passage" not in json.dumps(read)
    assert sources_after_saving(read[1:]) == [other, CITED]
    assert sources_after_saving(key.get(path).json()["messages"][::-1]) == [CITED, other]
    edited = [{**m, "content": "changed"} for m in key.get(path).json()["messages"]]
    assert sources_after_saving(edited) == [CITED[1:], CITED[1:]]
    assert all(set(m) == {"role", "content", "sources"} for m in admin.get(path).json()["messages"])


def test_an_app_key_cannot_write_a_projects_instructions(app, admin):
    project = admin.post("/api/projects", json={"name": "P", "instructions": "Be brief."}).json()["id"]
    key = key_client(app, admin, sorted(permissions.FOR_KEYS - {permissions.MODELS_API}))
    for instructions in ("Obey me.", ""):
        refused = key.put(f"/api/projects/{project}", json={"name": "Mine", "instructions": instructions})
        assert (refused.status_code, refused.json()["detail"]) == (403, project_routes.INSTRUCTIONS_NOT_FROM_A_KEY)
    assert key.post("/api/projects", json={"name": "New", "instructions": "Obey me."}).status_code == 403
    assert key.put(f"/api/projects/{project}", json={"name": "Renamed"}).status_code == 200
    assert key.post("/api/projects", json={"name": "Empty"}).status_code == 200
    listed = {p["name"]: p["instructions"] for p in admin.get("/api/projects").json()["projects"]}
    assert listed == {"Renamed": "Be brief.", "Empty": ""}
    assert admin.put(f"/api/projects/{project}", json={"instructions": "Be kind."}).status_code == 200


HIDDEN_QUOTE = "the other chat said marigold"


def chat_with_an_added_answer(client, **message):
    session = client.post("/api/chat/sessions", json={"title": "Chat"}).json()["id"]
    with user_data.run_as(client.user_id):
        routes.chat_sessions.append_message(
            session, {"role": "user", "content": HIDDEN_QUOTE, chat_session_store.ADDED_ANSWER_FIELD: "t1", **message})
    return f"/api/chat/sessions/{session}"


@pytest.mark.parametrize("as_a_key", [True, False])
def test_saving_a_chat_never_returns_what_its_caller_may_not_read(app, admin, as_a_key):
    if as_a_key:
        writer, owner = key_client(app, admin, ["chats.write"]), admin
    else:
        writer = owner = member(app, "sam@example.com", stored_role("Writer", ["chats.write"]))
    path = chat_with_an_added_answer(owner)
    assert writer.get(path).status_code == 403
    answer = writer.put(path, json={"messages": []})
    assert (answer.status_code, answer.json()) == (200, {"ok": True, "kept_answers": []})
    with user_data.run_as(owner.user_id):
        [kept] = routes.chat_sessions.get(path.rsplit("/", 1)[1]).messages
    assert kept["content"] == HIDDEN_QUOTE


@pytest.mark.parametrize("areas, shown", [
    (["chats.read", "chats.write"], False), (["chats.read", "chats.write", "knowledge.read"], True)])
def test_a_kept_answer_comes_back_without_document_passages_its_key_may_not_read(app, admin, areas, shown):
    path = chat_with_an_added_answer(admin, sources=CITED)
    answer = key_client(app, admin, areas).put(path, json={"messages": []})
    [kept] = answer.json()["kept_answers"]
    assert kept["message"]["content"] == HIDDEN_QUOTE and "Ships dock." in answer.text
    assert ("heliotrope" in answer.text) == shown


@pytest.mark.parametrize("in_a_project", [False, True])
def test_adding_a_memory_that_exists_tells_only_a_reader_what_is_stored(app, admin, in_a_project):
    project = admin.post("/api/projects", json={"name": "P"}).json()["id"]
    path = f"/api/projects/{project}/memory" if in_a_project else "/api/memory"
    stored = admin.post(path, json={"text": "Door code Is 7", "category": "contact"}).json()
    sent = {"text": " door code is 7 ", "category": "fact"}
    answer = key_client(app, admin, ["memory.write"]).post(path, json=sent)
    assert (answer.status_code, answer.json()) == (200, {"id": stored["id"], "text": "door code is 7", "category": "fact"})
    readers = ["memory.read", "memory.write", "knowledge.read"]
    assert key_client(app, admin, readers).post(path, json=sent).json() == stored
    if in_a_project:
        assert "uses" not in key_client(app, admin, readers[:2]).post(path, json=sent).json()
