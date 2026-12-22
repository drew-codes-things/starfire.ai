import io
import json
import logging
import os
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import make_dataclass

import bcrypt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import access
import atomic_io
import auth
import auth_routes
import passkey_routes
import passkeys
import permissions
import routes
import upload_limits
import user_data
from auth import SessionStore, UserStore
from config import config
from software_passkey import BACKED_UP, ELIGIBLE, EXTENSIONS, NEW_CREDENTIAL, PRESENT, VERIFIED, SoftwareKey, b64, cbor, unb64

PASSWORD = "correct horse battery staple"
HOST = "starfire.example.com"
SITE = f"https://{HOST}"
HEADERS = {"X-Starfire-Client": "1"}
LOGIN = "/api/auth/passkey-login"
MINE = "/api/auth/passkeys"
NAMED = {"name": "My phone"}
FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"


def fast_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(passkey_routes, "challenges", passkeys.ChallengeStore(clock=clock))
    monkeypatch.setattr(passkey_routes, "confirmations",
                        passkeys.ExpiringEntries(passkey_routes.CONFIRMED_SECONDS, clock=clock))
    return clock


@pytest.fixture
def app(tmp_path, monkeypatch, clock):
    data_dir = str(tmp_path)
    users, sessions = UserStore(data_dir), SessionStore(data_dir)
    monkeypatch.setattr(config, "public_base_url", SITE)
    monkeypatch.setattr(auth, "hash_password", fast_hash)
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "app_keys", auth_routes.AppKeyStore(data_dir))
    monkeypatch.setattr(auth_routes, "known_addresses", auth.KnownAddresses(data_dir))
    monkeypatch.setattr(auth_routes, "limiter", auth.LoginLimiter())
    monkeypatch.setattr(auth_routes, "account_limiter", auth.LoginLimiter(max_failures=auth.ACCOUNT_MAX_FAILED_LOGINS))
    monkeypatch.setattr(passkey_routes, "ceremony_attempts", auth.LoginLimiter(
        max_failures=passkey_routes.CEREMONIES_PER_ADDRESS, lockout_seconds=60))
    monkeypatch.setattr(routes, "registry", user_data.configure(data_dir))
    for name, role in (("admin", "admin"), ("sam", "user"), ("kim", "user")):
        users.upsert(f"{name}@example.com", name.title(), role, fast_hash(PASSWORD))
    application = FastAPI()
    upload_limits.install(application, config)
    auth.install(application, users, sessions)
    application.include_router(auth_routes.router)
    application.include_router(passkey_routes.router)
    application.include_router(routes.router)
    return application


def browser(app, address=SITE):
    return TestClient(app, base_url=address, headers=HEADERS)


def logged_in(app, name="sam", confirmed=True):
    client = browser(app)
    assert client.post("/api/auth/login", json={"email": f"{name}@example.com", "password": PASSWORD}).status_code == 200
    if confirmed:
        assert client.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 200
    return client


def added(client, key=None, name="My phone", **changes):
    key = key or SoftwareKey()
    options = client.post(f"{MINE}/options", json=NAMED).json()
    response = client.post(MINE, json=key.register(options, changes.pop("origin", SITE), name, **changes))
    return key, response


def tried(client, key, **changes):
    options = client.post(f"{LOGIN}/options").json()
    return client.post(LOGIN, json=key.sign_in(options, changes.pop("origin", SITE), **changes))


def account_id(name):
    return auth_routes.users.find_by_email(f"{name}@example.com").id


@pytest.fixture
def sam_key(app):
    key, response = added(logged_in(app))
    assert response.status_code == 200, response.text
    return key


@pytest.mark.parametrize("algorithm", [-7, -8, -257])
def test_a_passkey_logs_in_to_an_ordinary_session_and_the_password_still_works(app, algorithm):
    key, response = added(logged_in(app), SoftwareKey(algorithm))
    assert response.status_code == 200 and set(response.json()) == {"id", "name", "created", "last_used"}
    client = browser(app)
    signed_in = tried(client, key)
    assert signed_in.status_code == 200 and signed_in.json()["email"] == "sam@example.com"
    assert client.get("/api/auth/me").json() == {**signed_in.json(), "role_name": "user",
                                                 "permissions": sorted(permissions.EVERYONE)}
    cookie = next(c for c in signed_in.headers.get_list("set-cookie") if c.startswith("__Host-starfire_session="))
    assert "httponly" in cookie.lower() and "secure" in cookie.lower()
    assert client.get("/api/auth/me", headers={"Host": "other.example.com"}).status_code == 401
    logged_in(app)


def test_the_login_request_is_the_same_for_everyone_and_names_no_passkey(app, sam_key):
    first, second = (browser(app).post(f"{LOGIN}/options").json() for _ in range(2))
    assert first.pop("challenge") != second.pop("challenge")
    assert first == second == {"rpId": HOST, "timeout": 300_000, "userVerification": "required", "allowCredentials": []}


@pytest.mark.parametrize("changes", [
    pytest.param({"origin": "https://evil.example"}, id="wrong origin"),
    pytest.param({"origin": SITE + ":8443"}, id="wrong port"),
    pytest.param({"origin": f"http://{HOST}"}, id="plain http"),
    pytest.param({"origin": f"https://login.{HOST}"}, id="a subdomain"),
    pytest.param({"crossOrigin": True}, id="inside another site's frame"),
    pytest.param({"topOrigin": "https://evil.example"}, id="under another site"),
    pytest.param({"host": "evil.example"}, id="wrong address hash"),
    pytest.param({"kind": "webauthn.create"}, id="wrong type"),
    pytest.param({"flags": VERIFIED}, id="nobody present"),
    pytest.param({"flags": PRESENT}, id="person not checked"),
    pytest.param({"flags": PRESENT | VERIFIED | BACKED_UP}, id="contradicting backup flags"),
    pytest.param({"tail": b"\x00"}, id="extra bytes"),
    pytest.param({"flags": PRESENT | VERIFIED | EXTENSIONS, "tail": cbor([1])}, id="extensions that are not a map"),
    pytest.param({"user_handle": b"0" * 32}, id="no such account"),
])
def test_a_login_answer_that_is_off_in_any_way_is_refused(app, sam_key, changes):
    client = browser(app)
    response = tried(client, sam_key, **changes)
    assert response.status_code == 401 and response.json()["detail"] == passkey_routes.SIGN_IN_REFUSED
    assert client.get("/api/auth/me").status_code == 401
    assert tried(browser(app), sam_key).status_code == 200


@pytest.mark.parametrize("registered, given, works", [
    (0, 0, True), (0, ELIGIBLE, False), (0, ELIGIBLE | BACKED_UP, False),
    (ELIGIBLE, ELIGIBLE, True), (ELIGIBLE, ELIGIBLE | BACKED_UP, True), (ELIGIBLE, 0, False),
    (ELIGIBLE | BACKED_UP, ELIGIBLE, True),
])
def test_a_passkey_stays_the_kind_that_was_registered_synced_or_not(app, registered, given, works):
    key, response = added(logged_in(app), flags=PRESENT | VERIFIED | NEW_CREDENTIAL | registered)
    assert response.status_code == 200
    client = browser(app)
    assert (tried(client, key, flags=PRESENT | VERIFIED | given).status_code == 200) is works
    assert (client.get("/api/auth/me").status_code == 200) is works


def test_synced_passkeys_and_extensions_are_accepted(app):
    synced = ELIGIBLE | BACKED_UP
    key, _ = added(logged_in(app), flags=PRESENT | VERIFIED | NEW_CREDENTIAL | synced)
    assert tried(browser(app), key, flags=PRESENT | VERIFIED | synced | EXTENSIONS,
                 tail=cbor({"credProtect": 2})).status_code == 200


@pytest.mark.parametrize("field", ["client_data", "authenticator_data", "signature", "credential_id"])
def test_altered_data_is_refused(app, sam_key, field):
    client = browser(app)
    body = sam_key.sign_in(client.post(f"{LOGIN}/options").json(), SITE)
    altered = bytearray(unb64(body[field]))
    position = 35 if field == "authenticator_data" else len(altered) - 2
    altered[position] ^= 1
    assert client.post(LOGIN, json={**body, field: b64(bytes(altered))}).status_code == 401


def test_an_answer_works_once(app, sam_key):
    sam_key.counts = False
    client = browser(app)
    body = sam_key.sign_in(client.post(f"{LOGIN}/options").json(), SITE)
    cookies = dict(client.cookies)
    assert client.post(LOGIN, json=body).status_code == 200
    again = browser(app)
    again.cookies.update(cookies)
    assert again.post(LOGIN, json=body).status_code == 401


def test_a_refused_answer_uses_its_challenge_up_too(app, sam_key):
    client = browser(app)
    options = client.post(f"{LOGIN}/options").json()
    assert client.post(LOGIN, json=sam_key.sign_in(options, "https://evil.example")).status_code == 401
    assert client.post(LOGIN, json=sam_key.sign_in(options, SITE)).status_code == 401


def test_a_challenge_belongs_to_the_browser_that_asked_for_it(app, sam_key):
    options = browser(app).post(f"{LOGIN}/options").json()
    other = browser(app)
    other.post(f"{LOGIN}/options")
    assert other.post(LOGIN, json=sam_key.sign_in(options, SITE)).status_code == 401


def test_an_expired_challenge_is_refused(app, sam_key, clock):
    client = browser(app)
    options = client.post(f"{LOGIN}/options").json()
    clock.now += passkeys.CHALLENGE_SECONDS
    assert client.post(LOGIN, json=sam_key.sign_in(options, SITE)).status_code == 401


def test_a_made_up_challenge_is_refused(app, sam_key):
    assert browser(app).post(LOGIN, json=sam_key.sign_in({"challenge": b64(b"x" * 32), "rpId": HOST}, SITE)).status_code == 401


def test_two_tabs_can_log_in_at_once(app, sam_key):
    client = browser(app)
    first, second = (client.post(f"{LOGIN}/options").json() for _ in range(2))
    assert client.post(LOGIN, json=sam_key.sign_in(second, SITE)).status_code == 200
    assert client.post(LOGIN, json=sam_key.sign_in(first, SITE)).status_code == 200


def test_two_tabs_can_each_add_a_passkey(app):
    client = logged_in(app)
    first, second = (client.post(f"{MINE}/options", json=NAMED).json() for _ in range(2))
    assert client.post(MINE, json=SoftwareKey().register(second, SITE, "b")).status_code == 200
    assert client.post(MINE, json=SoftwareKey().register(first, SITE, "a")).status_code == 200
    assert [p["name"] for p in client.get(MINE).json()["passkeys"]] == ["b", "a"]


@pytest.mark.parametrize("given, works", [(4, False), (5, False), (0, False), (6, True)])
def test_the_counter_must_go_up(app, sam_key, given, works):
    sam_key.sign_count = 4
    assert tried(browser(app), sam_key).status_code == 200
    sam_key.sign_count, sam_key.counts = given, False
    assert (tried(browser(app), sam_key).status_code == 200) is works


def test_a_passkey_without_a_counter_keeps_working(app):
    key, _ = added(logged_in(app), SoftwareKey(counts=False))
    assert [tried(browser(app), key).status_code for _ in range(2)] == [200, 200]


def test_a_passkey_presented_for_another_account_is_refused(app, sam_key):
    kim_key, response = added(logged_in(app, "kim"))
    assert response.status_code == 200
    assert tried(browser(app), sam_key, user_handle=account_id("kim").encode()).status_code == 401
    kim_key.credential_id = sam_key.credential_id
    assert tried(browser(app), kim_key).status_code == 401
    assert tried(browser(app), kim_key, user_handle=account_id("sam").encode()).status_code == 401


def test_unknown_disabled_and_wrong_passkeys_get_the_same_answer(app, sam_key, caplog):
    stranger = SoftwareKey()
    stranger.user_handle = sam_key.user_handle
    unknown = tried(browser(app), stranger)
    stranger.credential_id = sam_key.credential_id
    wrong = tried(browser(app), stranger)
    auth_routes.users.update(account_id("sam"), disabled=True)
    disabled = tried(browser(app), sam_key)
    assert {(r.status_code, r.text) for r in (unknown, wrong, disabled)} == {(401, unknown.text)}
    reasons = [r.getMessage().split(": ")[-1] for r in caplog.records if r.name == "passkey_routes"][-3:]
    assert reasons == ["no account has that passkey", "the passkey's signature is wrong", "the account is disabled"]
    auth_routes.users.update(account_id("sam"), disabled=False)
    assert tried(browser(app), sam_key).status_code == 200


@pytest.mark.parametrize("field", ["credential_id", "client_data", "authenticator_data", "signature", "user_handle"])
def test_oversized_missing_and_garbled_login_fields_are_refused(app, sam_key, field):
    for value in ("A" * 20_000, "", "=="):
        client = browser(app)
        body = sam_key.sign_in(client.post(f"{LOGIN}/options").json(), SITE)
        assert client.post(LOGIN, json={**body, field: value}).status_code == 401
    assert client.post(LOGIN, json={**body, field: "A" * 70_000}).status_code == 413


@pytest.mark.parametrize("raw", [b"[" * 3000, b"[]", b"5", b"\xff\xfe", b'{"type": 1}', b"{}"])
def test_client_data_that_is_not_the_expected_object_is_refused(app, sam_key, raw):
    client = browser(app)
    body = sam_key.sign_in(client.post(f"{LOGIN}/options").json(), SITE)
    assert client.post(LOGIN, json={**body, "client_data": b64(raw)}).status_code == 401


def test_passkey_tries_count_against_the_same_address_limit_as_passwords(app, sam_key):
    client = browser(app)
    for _ in range(auth.LOGIN_ATTEMPTS_PER_ADDRESS):
        assert client.post(LOGIN, json={"credential_id": "AA", "client_data": "AA", "authenticator_data": "AA",
                                        "signature": "AA", "user_handle": "AA"}).status_code == 401
    refused = tried(client, sam_key)
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0
    assert client.post("/api/auth/login", json={"email": "sam@example.com", "password": PASSWORD}).status_code == 429


def test_an_account_locked_by_wrong_passwords_is_locked_for_passkeys_and_the_other_way_round(app, sam_key):
    for _ in range(auth.MAX_FAILED_LOGINS):
        browser(app).post("/api/auth/login", json={"email": "sam@example.com", "password": "wrong"})
    assert tried(browser(app), sam_key).status_code == 429
    auth_routes.limiter.reset("testclient|sam@example.com")
    auth_routes.address_attempts.reset("testclient")
    for _ in range(auth.MAX_FAILED_LOGINS):
        tried(browser(app), sam_key, origin="https://evil.example")
    assert browser(app).post("/api/auth/login", json={"email": "sam@example.com", "password": PASSWORD}).status_code == 429


def test_challenges_are_limited_per_address(app):
    client = browser(app)
    codes = [client.post(f"{LOGIN}/options").status_code for _ in range(passkey_routes.CEREMONIES_PER_ADDRESS + 1)]
    assert codes[-2:] == [200, 429]


def test_the_site_never_comes_from_the_host_header(app, sam_key):
    client = browser(app, "https://evil.example")
    options = client.post(f"{LOGIN}/options").json()
    assert options["rpId"] == HOST and client.get(LOGIN).json()["origin"] == SITE
    assert client.post(LOGIN, json=sam_key.sign_in(options, "https://evil.example")).status_code == 401


def test_a_plain_http_address_turns_passkeys_off_with_a_message(app, monkeypatch):
    client = logged_in(app)
    monkeypatch.setattr(config, "public_base_url", "http://starfire.example.com")
    assert client.get(LOGIN).json() == {"available": False, "origin": "", "detail": passkeys.OFF_BECAUSE_OF_ADDRESS,
                                       "address_is_set": True}
    for path in (f"{LOGIN}/options", f"{MINE}/options"):
        refused = client.post(path, json=NAMED)
        assert refused.status_code == 409 and "https" in refused.json()["detail"]
    assert client.get(MINE).status_code == 200


@pytest.mark.parametrize("address, is_set", [("", False), ("  ", False), (SITE, True)])
def test_the_page_learns_whether_an_admin_has_set_the_address(app, monkeypatch, address, is_set):
    monkeypatch.setattr(config, "public_base_url", address)
    assert browser(app).get(LOGIN).json()["address_is_set"] is is_set


def test_the_browser_cookie_is_short_lived_and_out_of_reach_of_scripts_and_other_sites(app):
    response = browser(app).post(f"{LOGIN}/options")
    [cookie] = response.headers.get_list("set-cookie")
    pair, *attributes = cookie.split("; ")
    assert pair.startswith("__Host-starfire_passkey_")
    assert {attribute.lower() for attribute in attributes} == {
        "httponly", "secure", "samesite=strict", "path=/", f"max-age={passkeys.CHALLENGE_SECONDS}"}
    assert response.json()["challenge"] not in cookie


def test_the_registration_request_asks_for_a_checked_person_and_a_stored_passkey(app):
    options = logged_in(app).post(f"{MINE}/options", json=NAMED).json()
    assert len(unb64(options.pop("challenge"))) == passkeys.CHALLENGE_BYTES
    assert options == {
        "rp": {"id": HOST, "name": "starfire.ai"},
        "user": {"id": b64(account_id("sam").encode()), "name": "sam@example.com", "displayName": "Sam"},
        "pubKeyCredParams": [{"type": "public-key", "alg": algorithm} for algorithm in (-8, -7, -257)],
        "timeout": 300_000, "excludeCredentials": [], "attestation": "none",
        "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
    }


def test_the_registration_request_excludes_every_passkey_of_the_account_and_no_other(app, sam_key):
    second, _ = added(logged_in(app))
    added(logged_in(app, "kim"))
    options = logged_in(app).post(f"{MINE}/options", json=NAMED).json()
    assert options["excludeCredentials"] == [{"type": "public-key", "id": b64(key.credential_id)}
                                             for key in (sam_key, second)]


def test_an_unknown_passkey_takes_a_signature_check_like_a_known_one(app, sam_key, monkeypatch):
    real, checked = passkeys.check_signature, []

    def counting(*args):
        checked.append(args)
        return real(*args)

    monkeypatch.setattr(passkeys, "check_signature", counting)
    stranger = SoftwareKey()
    stranger.user_handle = sam_key.user_handle
    assert tried(browser(app), stranger).status_code == 401
    assert len(checked) == 1
    assert tried(browser(app), sam_key).status_code == 200
    assert len(checked) == 2


def test_managing_passkeys_needs_a_login_and_the_password_again(app, clock):
    calls = [("GET", MINE, None), ("POST", f"{MINE}/options", NAMED), ("PATCH", f"{MINE}/x", {"name": "n"}),
             ("DELETE", f"{MINE}/x", None), ("DELETE", MINE, None)]
    stranger, sam = browser(app), logged_in(app, confirmed=False)
    for method, path, body in calls:
        assert stranger.request(method, path, json=body).status_code == 401
        assert sam.request(method, path, json=body).status_code == 403
    assert stranger.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 401
    assert stranger.post(MINE, json={"name": "n", "client_data": "AA", "attestation": "AA"}).status_code == 401
    assert sam.post(f"{MINE}/confirm", json={"password": "wrong"}).status_code == 400
    assert sam.get(MINE).status_code == 403
    assert sam.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 200
    assert sam.get(MINE).status_code == 200
    assert logged_in(app, confirmed=False).get(MINE).status_code == 403
    clock.now += passkey_routes.CONFIRMED_SECONDS
    assert sam.get(MINE).status_code == 403


def test_wrong_passwords_when_confirming_are_limited_with_the_change_form(app):
    sam = logged_in(app, confirmed=False)
    for _ in range(auth.MAX_FAILED_LOGINS):
        assert sam.post(f"{MINE}/confirm", json={"password": "wrong"}).status_code == 400
    assert sam.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 429
    change = {"current": PASSWORD, "password": "a brand new password", "confirm": "a brand new password"}
    assert sam.post("/api/auth/password", json=change).status_code == 429


def test_wrong_passwords_sent_at_once_are_counted_before_they_are_checked(app, monkeypatch):
    sam, everyone_is_checking = logged_in(app, confirmed=False), threading.Barrier(auth.MAX_FAILED_LOGINS)
    checked = []

    def slow_check(_store, _email, password):
        checked.append(password)
        everyone_is_checking.wait(30)

    monkeypatch.setattr(UserStore, "verify", slow_check)
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda n: sam.post(f"{MINE}/confirm", json={"password": f"guess {n}"}).status_code, range(20)))
    assert len(checked) == auth.MAX_FAILED_LOGINS
    assert sorted(codes) == [400] * auth.MAX_FAILED_LOGINS + [429] * (20 - auth.MAX_FAILED_LOGINS)


def test_wrong_passwords_sent_at_once_to_the_change_form_are_counted_before_they_are_checked(app, monkeypatch):
    sam, everyone_is_checking = logged_in(app), threading.Barrier(auth.MAX_FAILED_LOGINS)
    checked = []

    def slow_check(_store, _email, password):
        checked.append(password)
        everyone_is_checking.wait(30)

    monkeypatch.setattr(UserStore, "verify", slow_check)

    def guess(n):
        return sam.post("/api/auth/password", json={**CHANGE, "current": f"guess {n}"}).status_code

    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(guess, range(20)))
    assert len(checked) == auth.MAX_FAILED_LOGINS
    assert sorted(codes) == [400] * auth.MAX_FAILED_LOGINS + [429] * (20 - auth.MAX_FAILED_LOGINS)


def test_a_new_password_that_is_refused_is_not_a_wrong_try(app):
    sam = logged_in(app)
    for _ in range(auth.MAX_FAILED_LOGINS + 1):
        assert sam.post("/api/auth/password", json={**CHANGE, "confirm": "different"}).status_code == 400
    assert sam.post("/api/auth/password", json=CHANGE).status_code == 200


def test_a_right_password_clears_the_count(app):
    sam = logged_in(app, confirmed=False)
    for _ in range(3):
        for _ in range(auth.MAX_FAILED_LOGINS - 1):
            assert sam.post(f"{MINE}/confirm", json={"password": "wrong"}).status_code == 400
        assert sam.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 200


@pytest.mark.parametrize("changes", [
    pytest.param({"origin": "https://evil.example"}, id="wrong origin"),
    pytest.param({"host": "evil.example"}, id="wrong address hash"),
    pytest.param({"kind": "webauthn.get"}, id="wrong type"),
    pytest.param({"flags": VERIFIED | NEW_CREDENTIAL}, id="nobody present"),
    pytest.param({"flags": PRESENT | NEW_CREDENTIAL}, id="person not checked"),
    pytest.param({"flags": PRESENT | VERIFIED}, id="no passkey flag"),
    pytest.param({"tail": b"\x00"}, id="extra bytes"),
    pytest.param({"attestation": {"fmt": "tpm"}}, id="unasked proof"),
    pytest.param({"attestation": {"attStmt": {"x": 1}}}, id="a statement on no proof"),
    pytest.param({"attestation": {"more": 1}}, id="an extra part"),
    pytest.param({"attestation": {"authData": "text"}}, id="text for bytes"),
    pytest.param({"attestation": {"authData": b"\x00" * 9000}}, id="oversized"),
    pytest.param({"self_signed": True, "attestation": {"attStmt": {"alg": -7, "sig": b"no"}}}, id="a bad self signature"),
    pytest.param({"self_signed": True, "attestation": {"attStmt": {"alg": -8, "sig": b"no"}}}, id="another algorithm"),
    pytest.param({"name": "  "}, id="no name"),
    pytest.param({"name": "x" * 81}, id="long name"),
    pytest.param({"name": "a\nb"}, id="a line break in the name"),
])
def test_a_new_passkey_that_is_off_in_any_way_is_refused(app, changes):
    client = logged_in(app)
    _, response = added(client, **changes)
    assert response.status_code == 400 and isinstance(response.json()["detail"], str)
    assert client.get(MINE).json() == {"passkeys": []}


def test_a_self_signed_new_passkey_is_checked_and_accepted(app):
    key, response = added(logged_in(app), self_signed=True)
    assert response.status_code == 200
    assert tried(browser(app), key).status_code == 200


def test_a_new_passkey_only_goes_to_the_session_that_asked(app):
    sam, kim, sam_elsewhere = logged_in(app), logged_in(app, "kim"), logged_in(app)
    options = sam.post(f"{MINE}/options", json=NAMED).json()
    assert kim.post(MINE, json=SoftwareKey().register(options, SITE)).status_code == 400
    options = sam.post(f"{MINE}/options", json=NAMED).json()
    assert sam_elsewhere.post(MINE, json=SoftwareKey().register(options, SITE)).status_code == 400
    login_options = sam.post(f"{LOGIN}/options").json()
    mixed = {**options, "challenge": login_options["challenge"]}
    assert sam.post(MINE, json=SoftwareKey().register(mixed, SITE)).status_code == 400


def test_the_same_passkey_cannot_be_added_twice_or_to_a_second_account(app, sam_key):
    assert added(logged_in(app), sam_key)[1].status_code == 400
    refused = added(logged_in(app, "kim"), sam_key)[1]
    assert refused.status_code == 400 and refused.json()["detail"] == passkeys.ALREADY_KNOWN


def test_an_account_has_a_limited_number_of_passkeys(app, monkeypatch):
    monkeypatch.setattr(passkeys, "MAX_PASSKEYS_PER_ACCOUNT", 1)
    client = logged_in(app)
    waiting = client.post(f"{MINE}/options", json=NAMED).json()
    assert added(client)[1].status_code == 200
    refused = client.post(f"{MINE}/options", json=NAMED)
    assert refused.status_code == 400 and "at most 1" in refused.json()["detail"]
    late = client.post(MINE, json=SoftwareKey().register(waiting, SITE))
    assert late.status_code == 400 and "at most 1" in late.json()["detail"]
    assert added(logged_in(app, "kim"))[1].status_code == 200


@pytest.mark.parametrize("name", ["", "  ", "x" * 81, "a\nb", "\u200d", " \u200d \u200d", "a\u202eb", "a\u200bb"])
def test_a_name_that_cannot_be_kept_is_refused_before_the_device_is_asked(app, name):
    refused = logged_in(app).post(f"{MINE}/options", json={"name": name})
    assert refused.status_code == 400 and "give the passkey a name" in refused.json()["detail"]


@pytest.mark.parametrize("name", [FAMILY, f"{FAMILY} phone", "\u2764\ufe0f\u200d\U0001f525", "Zoë's Handy", "x" * 80])
def test_names_with_joined_emoji_are_kept_as_they_are(app, name):
    client = logged_in(app)
    assert client.post(f"{MINE}/options", json={"name": name}).status_code == 200
    _, response = added(client, name=name)
    assert response.status_code == 200 and response.json()["name"] == name
    renamed = client.patch(f"{MINE}/{response.json()['id']}", json={"name": FAMILY})
    assert renamed.status_code == 200 and client.get(MINE).json()["passkeys"][0]["name"] == FAMILY


def test_a_passkey_is_not_saved_for_a_session_that_ended_meanwhile(tmp_path):
    options = {"challenge": b64(b"c" * 32), "user": {"id": b64(b"u")}, "rp": {"id": HOST}}
    body = SoftwareKey().register(options, SITE)
    data = passkeys.verify_registration(passkeys.read_client_data(body["client_data"]), body["attestation"],
                                        passkeys.PasskeySite(SITE, HOST))
    store = passkeys.PasskeyStore(str(tmp_path))
    with pytest.raises(passkeys.PasskeyError, match="logged out"):
        store.add("u", "late", data, lambda: False)
    assert store.list_for("u") == []


def test_you_can_rename_and_remove_only_your_own_and_the_last_one_never_locks_you_out(app, sam_key):
    sam, kim = logged_in(app), logged_in(app, "kim")
    [mine] = sam.get(MINE).json()["passkeys"]
    assert kim.get(MINE).json() == {"passkeys": []}
    assert kim.patch(f"{MINE}/{mine['id']}", json={"name": "stolen"}).status_code == 404
    assert kim.delete(f"{MINE}/{mine['id']}").status_code == 404
    assert sam.patch(f"{MINE}/{mine['id']}", json={"name": " Desk key "}).json()["name"] == "Desk key"
    assert sam.patch(f"{MINE}/{mine['id']}", json={"name": ""}).status_code == 400
    assert tried(browser(app), sam_key).status_code == 200
    [used] = sam.get(MINE).json()["passkeys"]
    assert used["last_used"] and used["name"] == "Desk key"
    assert sam.delete(f"{MINE}/{mine['id']}").json() == {"ok": True}
    assert tried(browser(app), sam_key).status_code == 401
    assert sam.get("/api/auth/me").status_code == 200
    logged_in(app)


def test_an_admin_can_remove_a_persons_passkeys_but_not_add_or_see_them(app, sam_key):
    admin, sam = logged_in(app, "admin"), logged_in(app)
    theirs = f"/api/auth/users/{account_id('sam')}/passkeys"
    assert sam.delete(f"/api/auth/users/{account_id('kim')}/passkeys").status_code == 403
    assert admin.post(theirs, json={}).status_code == 404 and admin.get(theirs).status_code == 404
    assert admin.delete(f"/api/auth/users/{account_id('admin')}/passkeys").status_code == 400
    assert admin.delete(f"/api/auth/users/{'0' * 32}/passkeys").status_code == 404
    assert admin.delete(theirs).json() == {"removed": 1}
    assert tried(browser(app), sam_key).status_code == 401
    logged_in(app)


def test_an_admin_password_reset_and_an_account_deletion_take_the_passkeys_along(app, sam_key):
    kim_key, _ = added(logged_in(app, "kim"))
    admin = logged_in(app, "admin")
    reset = admin.post(f"/api/auth/users/{account_id('sam')}/password", json={"password": "a brand new password"})
    assert reset.status_code == 200 and tried(browser(app), sam_key).status_code == 401
    kim_id = account_id("kim")
    assert passkeys.PasskeyStore(config.data_dir).list_for(kim_id)
    assert admin.delete(f"/api/auth/users/{kim_id}").status_code == 200
    assert passkeys.PasskeyStore(config.data_dir).list_for(kim_id) == []
    assert tried(browser(app), kim_key).status_code == 401


def given_role(name, held):
    auth_routes.users.update(account_id(name), role=access.custom_roles().add(name.title(), held).id)


def test_a_manager_takes_passkeys_only_from_accounts_that_hold_no_more(app, sam_key):
    admin_key, _ = added(logged_in(app, "admin"))
    given_role("kim", sorted(permissions.EVERYONE | {permissions.MANAGE_ACCOUNTS}))
    manager = logged_in(app, "kim")
    admins, sams = (f"/api/auth/users/{account_id(name)}" for name in ("admin", "sam"))
    assert manager.delete(f"{admins}/passkeys").status_code == 403
    assert manager.post(f"{admins}/password", json={"password": "a brand new password"}).status_code == 403
    assert tried(browser(app), admin_key).status_code == 200
    assert manager.delete(f"{sams}/passkeys").json() == {"removed": 1}
    assert tried(browser(app), sam_key).status_code == 401
    again, _ = added(logged_in(app))
    assert manager.post(f"{sams}/password", json={"password": "a brand new password"}).status_code == 200
    assert tried(browser(app), again).status_code == 401


def test_a_passkey_gives_an_account_with_a_made_role_that_role_and_no_more(app, sam_key):
    given_role("sam", ["notes.read"])
    client = browser(app)
    assert tried(client, sam_key).status_code == 200
    assert client.get("/api/auth/me").json()["permissions"] == ["notes.read"]
    assert client.get("/api/notes").status_code == 200 and client.get("/api/memory").status_code == 403
    assert client.post(f"{MINE}/confirm", json={"password": PASSWORD}).status_code == 200
    assert len(client.get(MINE).json()["passkeys"]) == 1
    auth_routes.users.update(account_id("sam"), disabled=True)
    assert client.get(MINE).status_code == 401 and tried(browser(app), sam_key).status_code == 401


def run_before(monkeypatch, target, name, action):
    real, calls = getattr(target, name), []

    def patched(*args, **kwargs):
        if not calls:
            calls.append(name)
            action()
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, patched)


def run_after(monkeypatch, target, name, action):
    real, calls = getattr(target, name), []

    def patched(*args, **kwargs):
        result = real(*args, **kwargs)
        if not calls:
            calls.append(name)
            action()
        return result

    monkeypatch.setattr(target, name, patched)


def sessions_of(name):
    with open(auth_routes.sessions.path, encoding="utf-8") as handle:
        return [s for s in json.load(handle).values() if s["user_id"] == account_id(name)]


def reset_by_admin(admin):
    sam = account_id("sam")
    return lambda: admin.post(f"/api/auth/users/{sam}/password", json={"password": "a brand new password"})


@pytest.mark.parametrize("step", ["revoke_all_for", "remove_all_for"])
@pytest.mark.parametrize("hook", [run_before, run_after])
def test_a_passkey_sign_in_at_any_step_of_an_admin_reset_leaves_no_session(app, sam_key, monkeypatch, step, hook):
    admin, thief = logged_in(app, "admin"), browser(app)
    target = {"revoke_all_for": SessionStore, "remove_all_for": passkeys.PasskeyStore}[step]
    hook(monkeypatch, target, step, lambda: tried(thief, sam_key))
    assert reset_by_admin(admin)().status_code == 200
    assert sessions_of("sam") == [] and stored_rows() == []


@pytest.mark.parametrize("target, step", [
    pytest.param(passkeys.PasskeyStore, "record_use", id="after the passkey was found"),
    pytest.param(SessionStore, "create", id="after the passkey was checked"),
])
@pytest.mark.parametrize("removal", ["reset", "remove", "admin removal", "disabled"])
def test_a_passkey_gone_in_the_middle_of_a_sign_in_leaves_no_session(app, sam_key, monkeypatch, target, step, removal):
    admin, owner, thief = logged_in(app, "admin"), logged_in(app), browser(app)
    [mine] = owner.get(MINE).json()["passkeys"]
    owner_sessions = len(sessions_of("sam"))
    sam = account_id("sam")
    act = {"reset": reset_by_admin(admin),
           "remove": lambda: owner.delete(f"{MINE}/{mine['id']}"),
           "admin removal": lambda: admin.delete(f"/api/auth/users/{sam}/passkeys"),
           "disabled": lambda: admin.patch(f"/api/auth/users/{sam}", json={"disabled": True})}[removal]
    answers = []
    run_before(monkeypatch, target, step, lambda: answers.append(act().status_code))
    refused = tried(thief, sam_key)
    assert answers == [200]
    assert refused.status_code == 401 and refused.json()["detail"] == passkey_routes.SIGN_IN_REFUSED
    assert thief.get("/api/auth/me").status_code == 401
    assert len(sessions_of("sam")) == (owner_sessions if "remov" in removal else 0)


def test_using_a_passkey_that_was_just_removed_is_refused(tmp_path):
    with pytest.raises(passkeys.PasskeyError, match="removed during the sign-in"):
        passkeys.PasskeyStore(str(tmp_path)).record_use("gone", 1, "token")


@pytest.mark.parametrize("hook", [run_before, run_after])
def test_a_passkey_added_during_an_admin_reset_does_not_survive_it(app, monkeypatch, hook):
    admin, thief = logged_in(app, "admin"), logged_in(app)
    options = thief.post(f"{MINE}/options", json=NAMED).json()
    body = SoftwareKey().register(options, SITE)
    hook(monkeypatch, passkeys.PasskeyStore, "remove_all_for", lambda: thief.post(MINE, json=body))
    assert reset_by_admin(admin)().status_code == 200
    assert passkeys.PasskeyStore(config.data_dir).list_for(account_id("sam")) == []


@pytest.mark.parametrize("end_session", [
    pytest.param(lambda app, sam: sam.post("/api/auth/logout"), id="logging out"),
    pytest.param(lambda app, sam: reset_by_admin(logged_in(app, "admin"))(), id="an admin reset"),
])
def test_logging_out_while_a_passkey_is_being_added_refuses_it(app, monkeypatch, end_session):
    sam = logged_in(app)
    body = SoftwareKey().register(sam.post(f"{MINE}/options", json=NAMED).json(), SITE)
    run_before(monkeypatch, passkeys.PasskeyStore, "add", lambda: end_session(app, sam))
    refused = sam.post(MINE, json=body)
    assert refused.status_code == 400 and "logged out" in refused.json()["detail"]
    assert passkeys.PasskeyStore(config.data_dir).list_for(account_id("sam")) == []


def test_an_admin_reset_ends_the_sessions_even_when_the_passkeys_cannot_be_removed(app, sam_key, monkeypatch):
    admin = logged_in(app, "admin")

    def fail(*_args):
        tried(browser(app), sam_key)
        raise OSError("disk trouble")

    monkeypatch.setattr(passkeys.PasskeyStore, "remove_all_for", fail)
    with pytest.raises(OSError, match="disk trouble"):
        reset_by_admin(admin)()
    assert sessions_of("sam") == []


@pytest.mark.parametrize("change", ["reset", "disabled", "deleted"])
def test_an_account_changed_in_the_middle_of_a_password_sign_in_leaves_no_session(app, monkeypatch, change):
    admin, thief, sam = logged_in(app, "admin"), browser(app), account_id("sam")
    act = {"reset": reset_by_admin(admin),
           "disabled": lambda: admin.patch(f"/api/auth/users/{sam}", json={"disabled": True}),
           "deleted": lambda: admin.delete(f"/api/auth/users/{sam}")}[change]
    answers = []
    run_before(monkeypatch, SessionStore, "create", lambda: answers.append(act().status_code))
    refused = thief.post("/api/auth/login", json={"email": "sam@example.com", "password": PASSWORD})
    assert answers == [200]
    assert refused.status_code == 401 and refused.json()["detail"] == "wrong email or password"
    assert not any(cookie.startswith(auth.SESSION_COOKIE) for cookie in refused.headers.get_list("set-cookie"))
    with open(auth_routes.sessions.path, encoding="utf-8") as handle:
        assert [s for s in json.load(handle).values() if s["user_id"] == sam] == []


@pytest.mark.parametrize("target, step, status", [
    pytest.param(UserStore, "verify", 400, id="after the old password was checked"),
    pytest.param(SessionStore, "create", 409, id="after the new password was saved"),
])
def test_an_admin_reset_in_the_middle_of_changing_your_own_password_wins(app, monkeypatch, target, step, status):
    admin, sam = logged_in(app, "admin"), logged_in(app)
    hook = run_after if step == "verify" else run_before
    hook(monkeypatch, target, step, reset_by_admin(admin))
    change = {"current": PASSWORD, "password": "the thief's password", "confirm": "the thief's password"}
    assert sam.post("/api/auth/password", json=change).status_code == status
    assert auth_routes.users.verify("sam@example.com", "a brand new password")
    assert sessions_of("sam") == []


def test_changing_your_own_password_logs_out_passkey_sessions_and_pending_adds(app, sam_key):
    phone = browser(app)
    assert tried(phone, sam_key).status_code == 200
    laptop = logged_in(app)
    options = laptop.post(f"{MINE}/options", json=NAMED).json()
    change = {"current": PASSWORD, "password": "a brand new password", "confirm": "a brand new password"}
    assert phone.post("/api/auth/password", json=change).status_code == 200
    assert laptop.post(MINE, json=SoftwareKey().register(options, SITE)).status_code == 401
    assert phone.get(MINE).status_code == 403
    assert tried(laptop, sam_key).status_code == 200


CHANGE = {"current": PASSWORD, "password": "a brand new password", "confirm": "a brand new password"}


def test_changing_your_password_lists_your_passkeys_and_marks_the_new_ones_and_the_one_in_use(app, sam_key):
    added(logged_in(app), name="Old")
    added(logged_in(app, "kim"), name="Kim's")
    laptop, phone = logged_in(app), browser(app)
    first = laptop.post("/api/auth/password", json=CHANGE).json()["passkeys"]
    assert [(p["name"], p["in_use"], p["is_new"]) for p in first] == [("My phone", False, True), ("Old", False, True)]
    assert tried(phone, sam_key).status_code == 200
    _, late = added_with(phone, "a brand new password", "Late")
    again = {"current": CHANGE["password"], "password": "one more password", "confirm": "one more password"}
    listed = phone.post("/api/auth/password", json=again).json()["passkeys"]
    assert [(p["name"], p["in_use"], p["is_new"]) for p in listed] == [
        ("My phone", True, False), ("Old", False, False), ("Late", False, True)]
    assert set(listed[0]) == {"id", "name", "created", "last_used", "in_use", "is_new"} and listed[0]["last_used"]


def added_with(client, password, name):
    assert client.post(f"{MINE}/confirm", json={"password": password}).status_code == 200
    return added(client, name=name)


def marks_after_change(client, current, new):
    body = {"current": current, "password": new, "confirm": new}
    return [(p["in_use"], p["is_new"]) for p in client.post("/api/auth/password", json=body).json()["passkeys"]]


def test_a_stored_passkey_without_the_mark_counts_as_new_once(app, sam_key):
    store_rows([{name: value for name, value in row.items() if name not in ("kept_through_change", "sessions")}
                for row in stored_rows()])
    sam = logged_in(app)
    assert marks_after_change(sam, PASSWORD, "a second password") == [(False, True)]
    assert marks_after_change(sam, "a second password", "a third password") == [(False, False)]


def test_the_passkey_in_use_stays_in_use_through_several_password_changes(app, sam_key):
    phone = browser(app)
    assert tried(phone, sam_key).status_code == 200
    assert marks_after_change(phone, PASSWORD, "a second password") == [(True, True)]
    assert marks_after_change(phone, "a second password", "a third password") == [(True, False)]


def test_a_passkey_forgets_the_sessions_that_ran_out(app, sam_key):
    [row] = stored_rows()
    store_rows([{**row, "sessions": {"over": time.time() - 1, "live": time.time() + 60}}])
    assert tried(browser(app), sam_key).status_code == 200
    [row] = stored_rows()
    assert len(row["sessions"]) == 2 and "live" in row["sessions"] and "over" not in row["sessions"]


def test_a_reset_marks_no_passkey_as_kept(app, sam_key):
    sam = account_id("sam")
    auth_routes.users.set_password(sam, "set by an admin", "set by an admin")
    assert [row["kept_through_change"] for row in stored_rows()] == [False]
    assert reset_by_admin(logged_in(app, "admin"))().status_code == 200
    assert stored_rows() == []
    client = browser(app)
    login = {"email": "sam@example.com", "password": "a brand new password"}
    assert client.post("/api/auth/login", json=login).status_code == 200
    added_with(client, "a brand new password", "After the reset")
    assert marks_after_change(client, "a brand new password", "a third password") == [(False, True)]


def test_a_first_password_change_marks_a_passkey_added_since_the_account_was_made(app):
    made = auth_routes.users.create("new@example.com", "New", PASSWORD)
    client = browser(app)
    assert client.post("/api/auth/login", json={"email": made.email, "password": PASSWORD}).status_code == 200
    added_with(client, PASSWORD, "Phone")
    [listed] = client.post("/api/auth/password", json=CHANGE).json()["passkeys"]
    assert listed["is_new"] is True and listed["in_use"] is False


def test_a_password_change_succeeds_and_says_so_when_the_passkeys_cannot_be_read(app, sam_key):
    sam = logged_in(app)
    with open(os.path.join(config.data_dir, passkeys.PASSKEYS_FILE), "w", encoding="utf-8") as handle:
        handle.write("broken")
    changed = sam.post("/api/auth/password", json=CHANGE)
    assert changed.status_code == 200 and changed.json() == {"ok": True, "passkeys": None}


def test_a_passkey_being_saved_during_a_password_change_is_listed(app, monkeypatch):
    sam, laptop = logged_in(app), logged_in(app)
    body = SoftwareKey().register(sam.post(f"{MINE}/options", json=NAMED).json(), SITE)
    is_writing, may_write = threading.Event(), threading.Event()
    real_write, real_start = passkeys.PasskeyStore._write, auth_routes._start_session

    def slow_write(store, *rows):
        if not is_writing.is_set():
            is_writing.set()
            assert may_write.wait(30)
        real_write(store, *rows)

    def start_then_let_the_add_finish_soon(*args, **kwargs):
        token = real_start(*args, **kwargs)
        threading.Timer(0.3, may_write.set).start()
        return token

    monkeypatch.setattr(passkeys.PasskeyStore, "_write", slow_write)
    with ThreadPoolExecutor(1) as pool:
        adding = pool.submit(sam.post, MINE, json=body)
        assert is_writing.wait(30)
        monkeypatch.setattr(auth_routes, "_start_session", start_then_let_the_add_finish_soon)
        changed = laptop.post("/api/auth/password", json=CHANGE)
        assert adding.result(30).status_code == 200
    assert [(p["name"], p["is_new"]) for p in changed.json()["passkeys"]] == [("My phone", True)]


@pytest.mark.parametrize("hook", [run_before, run_after])
def test_a_passkey_added_while_the_others_are_removed_does_not_survive(app, monkeypatch, hook):
    owner, thief = logged_in(app), logged_in(app)
    body = SoftwareKey().register(thief.post(f"{MINE}/options", json=NAMED).json(), SITE)
    answers = []
    hook(monkeypatch, passkeys.PasskeyStore, "remove_all_for",
         lambda: answers.append(thief.post(MINE, json=body).status_code))
    assert owner.delete(MINE).status_code == 200
    assert answers == [401] and passkeys.PasskeyStore(config.data_dir).list_for(account_id("sam")) == []
    assert owner.get("/api/auth/me").status_code == 200


def test_a_passkey_sign_in_while_the_others_are_removed_leaves_no_session(app, sam_key, monkeypatch):
    owner, thief = logged_in(app), browser(app)
    answers = []
    run_before(monkeypatch, passkeys.PasskeyStore, "remove_all_for",
               lambda: answers.append(tried(thief, sam_key).status_code))
    assert owner.delete(MINE).status_code == 200 and answers == [200]
    assert thief.get("/api/auth/me").status_code == 401 and len(sessions_of("sam")) == 1


@pytest.mark.parametrize("file_name", ["sessions.json", passkeys.PASSKEYS_FILE])
def test_a_login_that_waited_too_long_for_a_locked_file_says_so(app, sam_key, monkeypatch, file_name):
    with_passkey = file_name == passkeys.PASSKEYS_FILE
    real_lock = atomic_io.lock_between_processes

    def busy(descriptor, path):
        if path.endswith(file_name):
            raise atomic_io.StoreBusy(f"another process kept {path} locked")
        real_lock(descriptor, path)

    monkeypatch.setattr(atomic_io, "lock_between_processes", busy)
    client = browser(app)
    login = {"email": "sam@example.com", "password": PASSWORD}
    refused = tried(client, sam_key) if with_passkey else client.post("/api/auth/login", json=login)
    assert refused.status_code == 503 and refused.json() == {"detail": auth.LOGIN_FILES_BUSY}
    assert not any(cookie.startswith(auth.SESSION_COOKIE) for cookie in refused.headers.get_list("set-cookie"))


def keep_locked_elsewhere(monkeypatch, file_name, after=0):
    real_lock, entered = atomic_io.lock_between_processes, []

    def busy(descriptor, path):
        if path.endswith(file_name):
            entered.append(path)
            if len(entered) > after:
                raise atomic_io.StoreBusy(f"another process kept {path} locked")
        real_lock(descriptor, path)

    monkeypatch.setattr(atomic_io, "lock_between_processes", busy)


def test_a_password_change_that_cannot_end_the_old_sign_ins_changes_nothing(app, monkeypatch):
    owner = logged_in(app)
    with monkeypatch.context() as busy:
        keep_locked_elsewhere(busy, "sessions.json")
        refused = owner.post("/api/auth/password", json=CHANGE)
    assert refused.status_code == 503 and refused.json() == {"detail": auth.LOGIN_FILES_BUSY}
    assert auth_routes.users.verify("sam@example.com", PASSWORD)
    assert owner.post("/api/auth/password", json=CHANGE).status_code == 200


def test_a_password_change_that_cannot_sign_in_again_says_what_to_do(app, monkeypatch):
    owner, thief = logged_in(app), logged_in(app)
    with monkeypatch.context() as busy:
        keep_locked_elsewhere(busy, "sessions.json", after=1)
        answer = owner.post("/api/auth/password", json=CHANGE)
    assert answer.status_code == 503 and answer.json() == {"detail": auth_routes.PASSWORD_CHANGED_LOG_IN_AGAIN}
    assert auth_routes.users.verify("sam@example.com", CHANGE["password"])
    assert [client.get("/api/auth/me").status_code for client in (owner, thief)] == [401, 401]


def test_a_new_account_that_waited_too_long_for_a_locked_file_says_so(app, monkeypatch):
    admin = logged_in(app, "admin")
    keep_locked_elsewhere(monkeypatch, "users.json")
    account = {"email": "new@example.com", "name": "New", "password": PASSWORD, "role": "user"}
    refused = admin.post("/api/auth/users", json=account)
    assert refused.status_code == 503 and refused.json() == {"detail": auth.LOGIN_FILES_BUSY}


def test_a_sign_in_that_ends_early_does_not_clear_the_counted_tries(app, monkeypatch):
    login = {"email": "sam@example.com", "password": PASSWORD}
    client, wrong_tries = browser(app), auth.MAX_FAILED_LOGINS - 1
    for _ in range(wrong_tries):
        assert client.post("/api/auth/login", json={**login, "password": "wrong"}).status_code == 401
    run_before(monkeypatch, SessionStore, "create", lambda: auth_routes.users.update(account_id("sam"), disabled=True))
    assert client.post("/api/auth/login", json=login).status_code == 401
    assert auth_routes.limiter.seconds_locked("testclient|sam@example.com") > 0
    assert len(auth_routes.address_attempts._failures["testclient"]) == wrong_tries + 1


OLD_USER_FIELDS = ("id", "email", "name", "role", "password_hash", "disabled", "created")
OLD_SESSION_FIELDS = {"user_id", "expires", "hosts", "created"}


def login_files():
    for store in (auth_routes.users, auth_routes.sessions):
        with open(store.path, encoding="utf-8") as handle:
            yield json.load(handle)


def test_the_login_files_still_open_in_the_version_before_passkeys(app, sam_key):
    phone, admin = browser(app), logged_in(app, "admin")
    assert tried(phone, sam_key).status_code == 200
    assert phone.post("/api/auth/password", json=CHANGE).status_code == 200
    made = admin.post("/api/auth/users", json={"email": "new@example.com", "password": PASSWORD})
    assert made.status_code == 200
    reset = admin.post(f"/api/auth/users/{account_id('kim')}/password", json={"password": "a brand new password"})
    assert reset.status_code == 200
    accounts, signed_in = login_files()
    old_user = make_dataclass("OldUser", OLD_USER_FIELDS)
    assert len([old_user(**row) for row in accounts]) == 4
    assert signed_in and all(set(session) == OLD_SESSION_FIELDS for session in signed_in.values())


def test_login_files_with_the_retired_fields_are_read_and_cleaned(app):
    sam = logged_in(app)
    accounts, signed_in = login_files()
    with open(auth_routes.users.path, "w", encoding="utf-8") as handle:
        json.dump([{**row, "password_changed": "2026-12-20T00:00:00+00:00"} for row in accounts], handle)
    with open(auth_routes.sessions.path, "w", encoding="utf-8") as handle:
        json.dump({key: {**session, "passkey_id": "some passkey"} for key, session in signed_in.items()}, handle)
    assert sam.get("/api/auth/me").json()["email"] == "sam@example.com"
    auth.install(FastAPI(), auth_routes.users, auth_routes.sessions)
    logged_in(app, "kim")
    cleaned_accounts, cleaned_sessions = login_files()
    assert cleaned_accounts == accounts
    assert all(set(session) == OLD_SESSION_FIELDS for session in cleaned_sessions.values())
    assert signed_in.items() <= cleaned_sessions.items()


@pytest.mark.parametrize("with_passkey", [True, False])
def test_removing_the_other_passkeys_keeps_the_one_in_use_and_ends_every_other_session(app, sam_key, with_passkey):
    thief_key, _ = added(logged_in(app), name="Thief's")
    kim_key, _ = added(logged_in(app, "kim"))
    owner, thief = browser(app), browser(app)
    if with_passkey:
        assert tried(owner, sam_key).status_code == 200
    else:
        owner = logged_in(app)
    assert owner.post("/api/auth/password", json=CHANGE).status_code == 200
    assert tried(thief, thief_key).status_code == 200
    assert owner.delete(MINE).status_code == 403
    assert owner.post(f"{MINE}/confirm", json={"password": CHANGE["password"]}).status_code == 200
    assert owner.delete(MINE).json() == {"removed": 1 if with_passkey else 2}
    assert thief.get("/api/auth/me").status_code == 401 and owner.get("/api/auth/me").status_code == 200
    assert tried(browser(app), thief_key).status_code == 401
    assert tried(browser(app), sam_key).status_code == (200 if with_passkey else 401)
    assert tried(browser(app), kim_key).status_code == 200


def test_a_backup_leaves_passkeys_out_and_a_restore_cannot_plant_one(app, sam_key):
    admin = logged_in(app, "admin")
    path = os.path.join(config.data_dir, passkeys.PASSKEYS_FILE)
    before = open(path, "rb").read()
    with zipfile.ZipFile(io.BytesIO(), "w") as backup:
        for name in ("users.json", passkeys.PASSKEYS_FILE):
            routes._add_to_backup(backup, os.path.join(config.data_dir, name), name)
        assert backup.namelist() == ["users.json"]
    planted = io.BytesIO()
    with zipfile.ZipFile(planted, "w") as archive:
        archive.writestr("passkeys.json", "[]")
        archive.writestr("PASSKEYS.JSON", "[]")
    assert admin.post("/api/restore", files={"file": ("b.zip", planted.getvalue(), "application/zip")}).status_code == 200
    assert open(path, "rb").read() == before


def test_every_step_is_logged_without_key_material(app, caplog):
    with caplog.at_level(logging.INFO):
        sam = logged_in(app)
        key, response = added(sam)
        passkey_id = response.json()["id"]
        tried(browser(app), key)
        tried(browser(app), key, origin="https://evil.example")
        added(sam, origin="https://evil.example")
        sam.patch(f"{MINE}/{passkey_id}", json={"name": "Desk"})
        sam.delete(f"{MINE}/{passkey_id}")
        sam.post(f"{MINE}/confirm", json={"password": "a wrong guess"})
        logged_in(app, "admin").delete(f"/api/auth/users/{account_id('sam')}/passkeys")
    lines = [record.getMessage() for record in caplog.records if record.name == "passkey_routes"]
    assert lines == [
        f"sam@example.com added passkey {passkey_id} from testclient",
        f"sam@example.com signed in with passkey {passkey_id} from testclient",
        "failed passkey sign-in for sam@example.com from testclient: the answer was made on another site",
        "sam@example.com could not add a passkey from testclient: the answer was made on another site",
        f"sam@example.com renamed passkey {passkey_id} from testclient",
        f"sam@example.com removed passkey {passkey_id} from testclient",
        "wrong password from testclient when sam@example.com opened their passkeys",
        "admin@example.com removed 0 passkey(s) of sam@example.com from testclient",
    ]
    for secret in (b64(key.credential_id), b64(cbor(key.cose())), "a wrong guess", PASSWORD):
        assert secret not in caplog.text


def test_the_stored_file_holds_only_the_public_half(app, sam_key):
    [stored] = json.loads(open(os.path.join(config.data_dir, passkeys.PASSKEYS_FILE), encoding="utf-8").read())
    assert set(stored) == {"id", "user_id", "name", "credential_id", "public_key", "sign_count", "created", "last_used",
                           "backup_eligible", "kept_through_change", "sessions"}


def stored_rows():
    with open(os.path.join(config.data_dir, passkeys.PASSKEYS_FILE), encoding="utf-8") as handle:
        return json.load(handle)


def store_rows(rows):
    with open(os.path.join(config.data_dir, passkeys.PASSKEYS_FILE), "w", encoding="utf-8") as handle:
        json.dump(rows, handle)


@pytest.mark.parametrize("damage", [
    pytest.param(lambda row: "not a row", id="not an object"),
    pytest.param(lambda row: None, id="nothing"),
    pytest.param(lambda row: {**row, "surprise": 1}, id="an unknown field"),
    pytest.param(lambda row: {k: v for k, v in row.items() if k != "credential_id"}, id="a missing field"),
    pytest.param(lambda row: {**row, "credential_id": "=="}, id="an id that is not base64url"),
    pytest.param(lambda row: {**row, "user_id": None}, id="no owner"),
    pytest.param(lambda row: {**row, "public_key": 5}, id="a number for the key"),
    pytest.param(lambda row: {**row, "sign_count": "7"}, id="text for the counter"),
    pytest.param(lambda row: {**row, "backup_eligible": "no"}, id="text for the backup flag"),
    pytest.param(lambda row: {**row, "kept_through_change": "no"}, id="text for the kept mark"),
    pytest.param(lambda row: {**row, "sessions": []}, id="a list for the sessions"),
    pytest.param(lambda row: {**row, "sessions": {"a": "soon"}}, id="text for a session's end"),
])
def test_a_damaged_row_is_skipped_logged_and_kept_and_everyone_else_signs_in(app, sam_key, caplog, damage):
    [row] = stored_rows()
    damaged = damage({**row, "id": "broken", "user_id": account_id("kim"), "credential_id": b64(b"other")})
    store_rows([damaged, row])
    assert tried(browser(app), sam_key).status_code == 200
    assert "1 damaged" in caplog.text and b64(b"other") not in caplog.text
    sam = logged_in(app)
    assert [p["name"] for p in sam.get(MINE).json()["passkeys"]] == ["My phone"]
    assert added(sam)[1].status_code == 200
    assert damaged in stored_rows()


def test_an_admin_reset_finishes_and_takes_the_persons_damaged_rows_along(app, sam_key):
    [row] = stored_rows()
    theirs, nobodys = {"user_id": account_id("sam"), "sign_count": "x"}, "garbage"
    store_rows([theirs, nobodys, row])
    reset = logged_in(app, "admin").post(f"/api/auth/users/{account_id('sam')}/password", json={"password": "a brand new password"})
    assert reset.status_code == 200 and stored_rows() == ["garbage"]


def test_the_login_page_can_load_what_it_needs_without_a_login():
    with open(os.path.join(ROOT, "static", "login.html"), encoding="utf-8") as page:
        html = page.read()
    for script in ("passkeyLogic.js", "passkeyLogin.js"):
        assert f'src="{script}"' in html and auth.is_public(f"/{script}")
    assert not auth.is_public("/settingsPasskeys.js") and not auth.is_public(MINE)
