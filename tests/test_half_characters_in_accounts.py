import io
import json
import zipfile
from pathlib import Path

import pytest

import app_key_api
import auth_routes
import passkey_routes
import test_auth
import test_channels
from account_creation import import_account
from auth import UNUSED_HASH, UserStore
from config import config
from role_store import ROLES_FILE, RoleStore
from test_auth import setup_body
from test_channels import ANA, BEN, PASSWORD, account, client_for, listed, made, said
from test_half_characters_in_channels import HALF, JSON, is_refused, sent
from writable_text import HALF_A_CHARACTER

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients
users, sessions, setup_client = test_auth.users, test_auth.sessions, test_auth.setup_client
SHOWN = "a\ufffd"
NEW = {"email": "eve@example.com", "name": "Eve", "password": PASSWORD}


def accounts_file():
    return Path(auth_routes.users.path)


def with_stored(of, **changed):
    stored = json.loads(accounts_file().read_text(encoding="utf-8"))
    accounts_file().write_text(json.dumps([{**item, **changed} if item["email"] == of else item for item in stored]),
                               encoding="utf-8")


@pytest.mark.parametrize("changed", [{"name": HALF}, {"email": f"{HALF}@example.com"}, {"password": PASSWORD + HALF}, {"role": HALF}])
def test_no_account_is_made_of_half_a_character(clients, changed):
    before = accounts_file().read_bytes()
    assert is_refused(sent(clients[0], "POST", "/api/auth/users", {**NEW, **changed}))
    assert accounts_file().read_bytes() == before


@pytest.mark.parametrize("changed", [{"name": HALF}, {"role": HALF}])
def test_an_account_takes_no_half_character(clients, changed):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    before = accounts_file().read_bytes()
    assert is_refused(sent(ana, "PATCH", f"/api/auth/users/{account(BEN)}", changed))
    assert accounts_file().read_bytes() == before
    assert ana.get("/api/auth/users").status_code == 200 and listed(ben, channel)


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/api/auth/login", {"email": ANA, "password": HALF}),
    ("POST", "/api/auth/login", {"email": HALF, "password": PASSWORD}),
    ("POST", "/api/auth/password", {"current": PASSWORD, "password": PASSWORD + HALF, "confirm": PASSWORD + HALF}),
    ("POST", "/api/roles", {"name": HALF, "permissions": ["accounts.manage"]}),
    ("POST", "/api/roles", {"name": "Helper", "permissions": [HALF]})])
def test_what_belongs_to_an_account_takes_no_half_character(clients, method, path, body):
    assert is_refused(sent(clients[0], method, path, body))


@pytest.mark.parametrize("body, fields", [
    (app_key_api.NewKeyBody, {"name": HALF, "user_id": "a"}), (app_key_api.KeyChangeBody, {"name": HALF}),
    (passkey_routes.NameRequest, {"name": HALF}), (passkey_routes.ConfirmRequest, {"password": HALF}),
    (passkey_routes.NewPasskeyRequest, {"name": HALF, "client_data": "", "attestation": ""})])
def test_the_names_of_app_keys_and_passkeys_take_no_half_character(body, fields):
    with pytest.raises(auth_routes.HTTPException) as refused:
        body.model_validate(fields)
    assert refused.value.status_code == 400 and refused.value.detail == HALF_A_CHARACTER


@pytest.mark.parametrize("changed", [{"name": HALF}, {"email": f"{HALF}@example.com"},
                                     {"password": PASSWORD + HALF, "confirm": PASSWORD + HALF}, {"code": HALF}])
def test_nobody_signs_up_with_half_a_character(setup_client, users, changed):
    assert is_refused(sent(setup_client, "POST", "/api/auth/setup", setup_body(**changed)))
    assert not users.has_users() and not users.was_set_up()
    assert setup_client.post("/api/auth/setup", json=setup_body()).status_code == 200


@pytest.mark.parametrize("kept_as", [
    lambda users, held: users.create(NEW["email"], HALF, PASSWORD),
    lambda users, held: users.create(f"{HALF}@example.com", "Eve", PASSWORD),
    lambda users, held: users.update(held.id, name=HALF),
    lambda users, held: import_account(users, config.data_dir, NEW["email"], HALF, "user", UNUSED_HASH),
    lambda users, held: import_account(users, config.data_dir, f"{HALF}@example.com", "Eve", "user", UNUSED_HASH)])
def test_the_store_and_an_import_keep_no_half_character(tmp_path, kept_as):
    users = UserStore(str(tmp_path))
    held = users.upsert(ANA, "Ana", "admin", UNUSED_HASH)
    before = Path(users.path).read_bytes()
    with pytest.raises(ValueError, match="half of a character"):
        kept_as(users, held)
    assert Path(users.path).read_bytes() == before


def test_a_backup_with_half_a_character_in_an_account_is_restored_and_shown_with_a_replacement(app, clients):
    ana = clients[0]
    accounts = [{**item, "name": HALF} for item in json.loads(accounts_file().read_bytes())]
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("notes.txt", "x")
        archive.writestr("users.json", json.dumps(accounts))
    answer = ana.post("/api/restore", files={"file": ("backup.zip", packed.getvalue(), "application/zip")})
    assert answer.status_code == 200 and (accounts_file().parent / "notes.txt").exists()
    again = client_for(app, ANA)
    assert [shown["name"] for shown in again.get("/api/auth/users").json()["users"]] == [SHOWN] * 4


def test_an_account_that_already_holds_half_a_character_is_shown_and_can_be_put_right(app, clients):
    ana, ben, _, _ = clients
    channel = made(ana, members=[BEN])
    said(ben, channel, "hello")
    with_stored(BEN, name=HALF)
    assert SHOWN in [shown["name"] for shown in ana.get("/api/auth/users").json()["users"]]
    assert [shown["name"] for shown in ana.get(f"{channel}/messages").json()["messages"]] == [SHOWN]
    with_stored(BEN, name=HALF)
    again = client_for(app, BEN)
    assert again.get("/api/auth/me").json()["name"] == SHOWN and listed(again, channel)
    assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"name": "Ben"}).status_code == 200
    assert "ud800" not in accounts_file().read_text(encoding="utf-8")
    assert "Ben" in [shown["name"] for shown in ana.get("/api/auth/users").json()["users"]]


def test_one_damaged_account_does_not_stop_a_change_of_another(clients):
    ana = clients[0]
    with_stored(BEN, name=HALF, email=f"{HALF}@example.com")
    assert ana.post("/api/auth/users", json=NEW).status_code == 200
    assert [SHOWN, f"{SHOWN}@example.com"] in [[shown["name"], shown["email"]] for shown in ana.get("/api/auth/users").json()["users"]]


def test_a_role_that_already_holds_half_a_character_leaves_the_lists_whole(clients):
    ana = clients[0]
    role = RoleStore(config.data_dir).add("Helper", ["accounts.manage"])
    path = Path(config.data_dir) / ROLES_FILE
    path.write_text(json.dumps([{**role.for_file(), "name": HALF}]), encoding="utf-8")
    assert ana.patch(f"/api/auth/users/{account(BEN)}", json={"role": role.id}).status_code == 200
    assert SHOWN in [shown["role_name"] for shown in ana.get("/api/auth/users").json()["users"]]
    assert ana.get("/api/roles").status_code == 200
    assert ana.patch(f"/api/roles/{role.id}", json={"name": "Helper"}).json()["name"] == "Helper"


@pytest.mark.parametrize("content, kind", [(b"abc", "text/plain"), (b"[1]", JSON["Content-Type"]), (b"7", JSON["Content-Type"])])
def test_a_body_that_is_no_object_is_still_told_so(clients, content, kind):
    for path in ("/api/auth/login", "/api/channels"):
        assert clients[0].post(path, content=content, headers={"Content-Type": kind}).status_code == 422
