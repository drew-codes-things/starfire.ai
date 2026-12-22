import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields

import bcrypt
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import access
from app_keys import AppKeyStore, key_digest
from auth import UserStore
from role_store import RoleStore

PASSWORD = "correct horse battery staple"


@dataclass
class AccountBeforeRoles:
    id: str
    email: str
    name: str
    role: str
    password_hash: str
    disabled: bool = False
    created: str = ""


@dataclass
class KeyBeforeAreas:
    id: str
    name: str
    user_id: str
    digest: str
    grants: list[dict] = field(default_factory=list)
    allow_own_tools: bool = False
    daily_limit: int | None = None
    expires: float | None = None
    created: float = 0.0
    last_used: float | None = None
    used_day: str = ""
    used_today: int = 0
    shown_start: str = ""


KEY_FIELDS_BEFORE_AREAS = {stored.name for stored in fields(KeyBeforeAreas)}


class VersionBeforeRoles:

    def __init__(self, data_dir):
        self.users_file, self.keys_file = data_dir / "users.json", data_dir / "app_keys.json"
        self.users = [AccountBeforeRoles(**item) for item in json.loads(self.users_file.read_text(encoding="utf-8"))]
        self.keys = [KeyBeforeAreas(**{name: value for name, value in item.items() if name in KEY_FIELDS_BEFORE_AREAS})
                     for item in json.loads(self.keys_file.read_text(encoding="utf-8"))]

    def may_sign_in(self, email):
        return any(user.email == email and not user.disabled for user in self.users)

    def accepts(self, secret):
        return any(key.digest == key_digest(secret) for key in self.keys)

    def save_everything(self):
        self.users_file.write_text(json.dumps([asdict(user) for user in self.users]), encoding="utf-8")
        self.keys_file.write_text(json.dumps([asdict(key) for key in self.keys]), encoding="utf-8")


@pytest.fixture
def stores(tmp_path):
    users, keys = UserStore(str(tmp_path)), AppKeyStore(str(tmp_path))
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    role = RoleStore(str(tmp_path)).add("Notes only", ["notes.read"])
    for name, given in (("admin", "admin"), ("sam", "user"), ("nora", role.id), ("olaf", role.id)):
        account = users.upsert(f"{name}@example.com", name, "admin" if given == "admin" else "user", hashed)
        users.update(account.id, role=given)
    users.update(users.find_by_email("olaf@example.com").id, disabled=True)
    return users, keys


def test_the_older_version_refuses_a_made_role_and_a_narrowed_key_and_nothing_is_lost(tmp_path, stores):
    users, keys = stores
    admin, nora = users.find_by_email("admin@example.com"), users.find_by_email("nora@example.com")
    models = [{"endpoint_id": "e1", "model": "*"}]
    _, plain = keys.create("Phone", admin.id, models)
    _, narrowed = keys.create("Notes", nora.id, [], scopes=["notes.read"])
    changed, was_models = keys.create("Was models", admin.id, models)
    keys.change(changed.id, None, ["memory.read", "notes.read"])
    before = users.list(), keys.list()
    for _ in range(2):
        older = VersionBeforeRoles(tmp_path)
        assert [older.may_sign_in(f"{name}@example.com") for name in ("admin", "sam", "nora", "olaf")] == [
            True, True, False, False]
        assert [older.accepts(secret) for secret in (plain, narrowed, was_models)] == [True, False, False]
        older.save_everything()
        assert (users.list(), keys.list()) == before
        assert users.verify("nora@example.com", PASSWORD).role == nora.role
        assert users.verify("olaf@example.com", PASSWORD) is None
        assert keys.find(narrowed).scopes == ["notes.read"]
        assert keys.find(was_models).scopes == ["memory.read", "notes.read"]
        assert keys.find(plain).scopes is None
        assert access.permissions_of(users.find_by_email("nora@example.com")) == {"notes.read"}
        users.update(admin.id, name="admin")
        keys.change(changed.id, "Was models", None)


def test_an_account_given_an_ordinary_role_in_the_older_version_stays_disabled(tmp_path, stores):
    users, keys = stores
    keys.create("Phone", users.first_admin().id, [{"endpoint_id": "e1", "model": "*"}])
    older = VersionBeforeRoles(tmp_path)
    next(user for user in older.users if user.email == "nora@example.com").role = "user"
    older.save_everything()
    nora = users.find_by_email("nora@example.com")
    assert nora.role == "user" and nora.disabled


@pytest.mark.parametrize("stored, scopes", [
    ("areas:notes.read:", ["notes.read"]), ("areas::", []), ("areas:", []), ("areas:host.control,notes.read:", ["notes.read"]),
])
def test_a_key_entry_never_gains_an_area_from_how_it_is_written(tmp_path, stores, stored, scopes):
    secret = "sf_" + "a" * 43
    (tmp_path / "app_keys.json").write_text(json.dumps([{
        "id": "k1", "name": "Odd", "user_id": "u", "digest": stored + key_digest(secret)}]), encoding="utf-8")
    key = AppKeyStore(str(tmp_path)).find(secret)
    assert key is None or access.areas_of_key(key) == set(scopes)


@pytest.mark.parametrize("damaged", ["notes.read", {}, 7, [["notes.read"]], ["x,notes.read"]])
def test_a_key_with_damaged_areas_holds_nothing_after_it_is_saved(tmp_path, damaged):
    secret = "sf_" + "a" * 43
    keys = AppKeyStore(str(tmp_path))
    (tmp_path / "app_keys.json").write_text(json.dumps([{
        "id": "k1", "name": "Odd", "user_id": "u", "digest": key_digest(secret), "scopes": damaged}]), encoding="utf-8")
    assert access.areas_of_key(keys.find(secret)) == frozenset()
    keys.mark_used("k1")
    assert access.areas_of_key(keys.find(secret)) == frozenset()
