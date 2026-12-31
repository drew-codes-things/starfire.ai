import io
import json
import zipfile
from pathlib import Path

import pytest

import app_key_api
import auth_routes
import passkey_routes
import routes
import test_auth
import test_channels
from app_keys import AppKeyStore
from config import config
from passkeys import PASSKEYS_FILE, PasskeyStore
from test_channels import ANA, BEN, PASSWORD, account
from test_half_characters_in_accounts import accounts_file, with_stored
from test_half_characters_in_channels import HALF

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
app, clients = test_channels.app, test_channels.clients
users, sessions, setup_client = test_auth.users, test_auth.sessions, test_auth.setup_client
SHOWN = "a\ufffd"


def a_backup(accounts: bytes) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("users.json", accounts)
    return packed.getvalue()


def test_a_backup_whose_accounts_are_no_text_is_not_restored(clients):
    before = accounts_file().read_bytes()
    accounts = json.dumps([{**item, "name": "#"} for item in json.loads(before)]).encode().replace(b"#", b"\xed\xa0\x80")
    answer = clients[0].post("/api/restore", files={"file": ("backup.zip", a_backup(accounts), "application/zip")})
    assert answer.status_code == 400 and accounts_file().read_bytes() == before


def test_a_damaged_app_key_name_leaves_the_list_of_its_owner_whole(app, clients, monkeypatch):
    keys = AppKeyStore(config.data_dir)
    monkeypatch.setattr(auth_routes, "app_keys", keys)
    app.include_router(app_key_api.admin_router)
    key, _ = keys.create("Laptop", account(ANA), [{"endpoint_id": "e1", "model": "*"}])
    path = Path(keys.path)
    path.write_text(path.read_text(encoding="utf-8").replace("Laptop", "a\\ud800"), encoding="utf-8")
    answer = clients[0].get("/api/app-keys")
    assert answer.status_code == 200 and [shown["name"] for shown in answer.json()["keys"]] == [SHOWN]
    assert clients[0].patch(f"/api/app-keys/{key.id}", json={"name": "Laptop"}).status_code == 200


def test_a_damaged_passkey_name_leaves_the_list_of_its_owner_whole(app, clients):
    app.include_router(passkey_routes.router)
    ana = clients[0]
    row = {"id": "p1", "user_id": account(ANA), "name": HALF, "credential_id": "YWJj", "public_key": "YWJj"}
    (Path(config.data_dir) / PASSKEYS_FILE).write_text(json.dumps([row, "no passkey"]), encoding="utf-8")
    assert ana.post("/api/auth/passkeys/confirm", json={"password": PASSWORD}).status_code == 200
    answer = ana.get("/api/auth/passkeys")
    assert answer.status_code == 200 and [shown["name"] for shown in answer.json()["passkeys"]] == [SHOWN]


def restored(client, accounts):
    packed = a_backup(json.dumps(accounts).encode())
    return client.post("/api/restore", files={"file": ("backup.zip", packed, "application/zip")})


def made_up(number, **changed):
    return {"id": f"made{number}", "email": f"made{number}@example.com", "name": "Made", "role": "admin",
            "password_hash": "x", **changed}


@pytest.mark.parametrize("field, first, second", [
    ("id", "x\ud800", "x\udfff"), ("email", "x\ud800@example.com", "x\udfff@example.com"),
    ("id", "x\ud800", "x\ufffd"), ("email", "X\ud800@example.com", "x\udfff@EXAMPLE.com"),
    ("id", "same", "same"), ("email", "same@example.com", "Same@example.com")])
def test_a_backup_whose_accounts_would_share_an_identity_is_not_restored(clients, field, first, second):
    before = accounts_file().read_bytes()
    answer = restored(clients[0], [made_up(1, **{field: first}), made_up(2, **{field: second})])
    assert answer.status_code == 400 and "share an id or an email address" in answer.json()["detail"]
    assert accounts_file().read_bytes() == before


@pytest.mark.parametrize("field, here, there", [
    ("id", "x\ud800", "x\udfff"), ("email", "x\ud800@example.com", "x\udfff@example.com")])
def test_nor_one_that_would_share_it_with_an_account_that_exists(clients, field, here, there):
    with_stored(BEN, **{field: here})
    before = accounts_file().read_bytes()
    answer = restored(clients[0], [made_up(1), made_up(2, **{field: there})])
    assert answer.status_code == 400 and accounts_file().read_bytes() == before


def test_a_damaged_account_that_is_the_one_here_is_restored(clients):
    accounts = [{**item, "id": "x\ud800"} if item["email"] == BEN else item
                for item in json.loads(accounts_file().read_text(encoding="utf-8"))]
    accounts_file().write_text(json.dumps(accounts), encoding="utf-8")
    assert restored(clients[0], accounts).status_code == 200


def test_a_healthy_account_made_again_under_another_id_is_restored(clients):
    accounts = [{**item, "id": "older"} if item["email"] == BEN else item
                for item in json.loads(accounts_file().read_text(encoding="utf-8"))]
    assert restored(clients[0], accounts).status_code == 200


def test_missing_ids_and_addresses_are_not_the_same_one():
    without_ids = [{"email": "one@example.com"}, {"email": "two@example.com"}, "no account", None]
    assert not routes._shares_an_identity(without_ids, [])
    assert not routes._shares_an_identity([{"id": "one"}, {"id": "two"}], [])


def test_names_may_be_shared_in_a_backup(clients):
    assert restored(clients[0], [made_up(1, name="a\ud800"), made_up(2, name="a\udfff")]).status_code == 200


def passkey_row(passkey_id, **changed):
    return {"id": passkey_id, "user_id": account(ANA), "name": "Key", "credential_id": "YWJj", "public_key": "YWJj", **changed}


@pytest.mark.parametrize("changed", [{"id": "p\ud800"}, {"user_id": "u\ud800"}, {"public_key": "\udfff"},
                                     {"sessions": {"\ud800": 1}}])
def test_a_passkey_damaged_beyond_its_name_is_left_as_it_is(clients, changed):
    path = Path(config.data_dir) / PASSKEYS_FILE
    path.write_text(json.dumps([passkey_row("p1"), passkey_row("p2", **changed)]), encoding="utf-8")
    store = PasskeyStore(config.data_dir)
    passkeys, damaged_rows = store._load()
    assert [passkey.id for passkey in passkeys] == ["p1"] and damaged_rows == [passkey_row("p2", **changed)]


@pytest.mark.parametrize("field", ["id", "user_id"])
def test_app_keys_damaged_beyond_their_name_do_not_become_one(clients, field):
    keys = AppKeyStore(config.data_dir)
    for name in ("First", "Second"):
        keys.create(name, account(ANA), [{"endpoint_id": "e1", "model": "*"}])
    path = Path(keys.path)
    stored = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps([{**stored[0], field: "k\ud800"}, {**stored[1], field: "k\udfff"}]), encoding="utf-8")
    assert keys.list() == []
