import asyncio
import hashlib
import hmac
import io
import ipaddress
import json
import os
import sys
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app_key_api
import auth
import auth_routes
import chat_stream
import permissions
import plugin_routes
import routes
import server_events
import test_plugins
import test_reply_rejoin as rejoin
import webhook_routes
import webhook_sender
import webhook_store
from api_key_manager import APIKeyManager
from config import config
from test_reply_rejoin import HEADERS, MODEL, PASSWORD, chat_with_question, line, wait_for
from webhook_store import DELIVERED, FAILED, WAITING, DeliveryLog, WebhookStore

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = rejoin.app
ALL_EVENTS = list(server_events.EVENT_LABELS)
QUESTION = "tell me a story"
REPLY = "once upon a time"
PUBLIC_URL = "https://hooks.example.com/in"
MADE_UP_KEY = "Zq8vLm2nR4tY6uW0"


class Receiver:

    def __init__(self):
        self.calls = []
        self.answers = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                receiver.calls.append((dict(self.headers), body))
                status = receiver.answers.pop(0) if receiver.answers else 200
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", receiver.url + "/moved")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def bodies(self, event):
        return [json.loads(body) for headers, body in self.calls if json.loads(body)["event"] == event]


@pytest.fixture
def receiver():
    made = Receiver()
    yield made
    made.server.shutdown()
    made.server.server_close()


@pytest.fixture
def pauses():
    return []


@pytest.fixture
def app(plain_app, monkeypatch, pauses):
    async def short_sleep(seconds):
        pauses.append(seconds)

    sender = webhook_sender.WebhookSender(sleep=short_sleep)
    monkeypatch.setattr(server_events, "_listeners", [sender.take])
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    auth_routes.users.upsert("admin@example.com", "Admin", "admin", hashed)
    plain_app.include_router(webhook_routes.router)
    plain_app.include_router(plugin_routes.router)

    @asynccontextmanager
    async def lifespan(_):
        sender.start()
        yield
        await sender.stop()

    application = FastAPI(lifespan=lifespan)
    application.mount("/", plain_app)
    return application


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    client.user_id = auth_routes.users.find_by_email(email).id
    client.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(client.user_id, "testserver"))
    return client


@pytest.fixture
def admin(app):
    with signed_in(app, "admin@example.com") as client:
        yield client


def add_webhook(admin, url, events=ALL_EVENTS, **fields):
    response = admin.post("/api/webhooks", json={"name": "Home", "url": url, "events": events,
                                                 "allow_private_address": True, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def deliveries(admin, webhook):
    return admin.get(f"/api/webhooks/{webhook['id']}/deliveries").json()["deliveries"]


def settled(admin, webhook, count=1):
    def all_settled():
        found = deliveries(admin, webhook)
        return found if len(found) == count and all(d["state"] != WAITING for d in found) else None
    return wait_for(all_settled)


def resolving_to(monkeypatch, *addresses):
    async def resolve(host):
        return [ipaddress.ip_address(address) for address in addresses]

    import public_fetch
    monkeypatch.setattr(webhook_sender, "resolve_addresses", resolve)
    monkeypatch.setattr(public_fetch, "resolve_addresses", resolve)


def test_only_a_full_admin_may_look_at_or_change_webhooks(app, admin):
    webhook = add_webhook(admin, "http://127.0.0.1:9/x")
    sam = signed_in(app, "sam@example.com")
    paths = [route.split(" ", 1) for route, needs in permissions.ROUTE_NEEDS.items()
             if permissions.MANAGE_WEBHOOKS in needs]
    assert len(paths) == 7
    for method, path in paths:
        response = sam.request(method, path.replace("{webhook_id}", webhook["id"]), json={})
        assert response.status_code == 403, (method, path)
    assert permissions.MANAGE_WEBHOOKS not in permissions.FOR_ROLES | permissions.FOR_KEYS | permissions.EVERYONE


def test_the_events_are_offered_in_words_that_say_what_happens(admin):
    offered = {event["name"]: event["label"] for event in admin.get("/api/webhooks").json()["events"]}
    assert offered == {"chat.created": "New chat", "reply.finished": "Reply finished", "user.created": "Account added",
                       "model.error": "Model error"}


def test_nothing_is_sent_or_logged_without_a_webhook(admin, tmp_path):
    assert admin.post("/api/chat/sessions", json={"title": "Private plans"}).status_code == 200
    assert not (tmp_path / webhook_store.WEBHOOKS_FILE).exists()
    assert not (tmp_path / webhook_store.DELIVERIES_FILE).exists()


def test_a_delivery_is_signed_with_the_secret_that_was_shown_once(admin, receiver):
    webhook = add_webhook(admin, receiver.url)
    chat = admin.post("/api/chat/sessions", json={"title": "Private plans"}).json()
    assert settled(admin, webhook)[0]["state"] == DELIVERED
    headers, body = receiver.calls[0]
    expected = hmac.new(webhook["secret"].encode(), headers["X-Starfire-Timestamp"].encode() + b"." + body,
                        hashlib.sha256).hexdigest()
    assert headers["X-Starfire-Signature"] == f"sha256={expected}"
    sent = json.loads(body)
    assert (headers["X-Starfire-Event"], headers["X-Starfire-Delivery"]) == ("chat.created", sent["id"])
    assert sent["data"] == {"account_id": admin.user_id, "chat_id": chat["id"]}
    assert "secret" not in admin.get("/api/webhooks").json()["webhooks"][0]


def test_the_secret_and_address_are_not_stored_in_the_clear(admin, tmp_path):
    webhook = add_webhook(admin, "http://127.0.0.1:9/token-in-the-path")
    stored = (tmp_path / webhook_store.WEBHOOKS_FILE).read_text(encoding="utf-8")
    assert webhook["secret"] not in stored and "token-in-the-path" not in stored


def test_a_new_secret_replaces_the_old_one(admin, receiver):
    webhook = add_webhook(admin, receiver.url)
    renewed = admin.post(f"/api/webhooks/{webhook['id']}/secret").json()["secret"]
    assert renewed != webhook["secret"]
    admin.post(f"/api/webhooks/{webhook['id']}/test")
    headers, body = receiver.calls[0]
    assert headers["X-Starfire-Signature"] == webhook_sender.signature_of(renewed, headers["X-Starfire-Timestamp"], body)


def ask(client, session_id, question):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    return client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": MODEL, "messages": question,
                                                 "session_id": session_id, "reply_index": 1})


def replying_with(monkeypatch, *events):
    async def fake_stream(base_url, api_key, model, messages, system, options):
        for event in events:
            yield line(event)

    monkeypatch.setattr(routes, "stream_chat", fake_stream)


@pytest.mark.parametrize("include_private_text", [False, True])
def test_a_finished_reply_sends_chat_text_only_when_the_box_is_ticked(admin, receiver, monkeypatch, include_private_text):
    replying_with(monkeypatch, {"delta": REPLY}, {"done": True})
    webhook = add_webhook(admin, receiver.url, ["reply.finished"], include_private_text=include_private_text)
    session_id, question = chat_with_question(admin)
    assert ask(admin, session_id, question).status_code == 200
    assert settled(admin, webhook)
    data = receiver.bodies("reply.finished")[0]["data"]
    private = {"question": data.pop("question", None), "reply": data.pop("reply", None)}
    assert private == ({"question": QUESTION, "reply": REPLY} if include_private_text else {"question": None, "reply": None})
    assert isinstance(data.pop("duration_ms"), int)
    assert data == {"account_id": admin.user_id, "chat_id": session_id, "provider": "openai", "model": MODEL}


def test_a_reply_of_a_chat_deleted_meanwhile_is_not_announced(admin, receiver, monkeypatch):
    deleted = []

    async def deleting_stream(base_url, api_key, model, messages, system, options):
        yield line({"delta": REPLY})
        deleted.append(routes.chat_sessions.delete(session_id))
        yield line({"done": True})

    monkeypatch.setattr(routes, "stream_chat", deleting_stream)
    webhook = add_webhook(admin, receiver.url, ["reply.finished", "chat.created"], include_private_text=True)
    session_id, question = chat_with_question(admin)
    assert ask(admin, session_id, question).status_code == 200
    assert settled(admin, webhook) and deleted == [True]
    assert receiver.bodies("reply.finished") == []


def test_a_reply_that_failed_is_not_announced_as_finished(admin, receiver, monkeypatch):
    replying_with(monkeypatch, {"delta": "half"}, {"error": "it broke"})
    webhook = add_webhook(admin, receiver.url, ["reply.finished", "chat.created"])
    session_id, question = chat_with_question(admin)
    ask(admin, session_id, question)
    assert settled(admin, webhook)
    assert receiver.bodies("reply.finished") == []


def test_no_event_without_the_box_carries_private_text(admin, receiver):
    webhook = add_webhook(admin, receiver.url)
    admin.post("/api/chat/sessions", json={"title": "Private plans"})
    admin.post("/api/auth/users", json={"email": "new@example.com", "name": "New Person", "password": PASSWORD})
    chat_stream.announce_model_error("a", "openai", MODEL, {"kind": "failed"}, "quoted: Private plans")
    assert settled(admin, webhook, 3)
    sent = b"".join(body for _, body in receiver.calls)
    assert not [text for text in (b"Private plans", b"new@example.com", b"New Person") if text in sent]


def test_a_ticked_webhook_does_not_open_the_text_to_one_without_the_tick(admin, receiver):
    ticked = add_webhook(admin, receiver.url + "/ticked", ["chat.created"], include_private_text=True)
    plain = add_webhook(admin, receiver.url + "/plain", ["chat.created"])
    admin.post("/api/chat/sessions", json={"title": "Private plans"})
    assert settled(admin, ticked) and settled(admin, plain)
    titles = {body["id"]: body["data"].get("title") for body in receiver.bodies("chat.created")}
    assert titles == {deliveries(admin, ticked)[0]["id"]: "Private plans", deliveries(admin, plain)[0]["id"]: None}


def test_the_title_of_a_new_chat_stays_here_while_a_plugin_blocks_messages(admin, receiver):
    webhook = add_webhook(admin, receiver.url, ["chat.created"], include_private_text=True)
    block = {"do": "block", "pattern": "4111", "reason": "No card numbers."}
    test_plugins.switched_on(admin, test_plugins.plugin("Cards", request=[block]))
    chat = admin.post("/api/chat/sessions", json={"title": "my card is 4111 2222"}).json()
    admin.post(f"/api/chat/sessions/{chat['id']}/clone")
    admin.post("/api/chat/sessions", json={"title": "my card is 411"})
    assert settled(admin, webhook, 3)
    assert [body["data"].get("title") for body in receiver.bodies("chat.created")] == [None] * 3
    assert not [body for _, body in receiver.calls if b"my card" in body]


def test_the_title_of_a_new_chat_stays_here_while_a_rule_cannot_be_used(admin, receiver, tmp_path):
    webhook = add_webhook(admin, receiver.url, ["chat.created"], include_private_text=True)
    test_plugins.switched_on(admin, test_plugins.replacing("Tidy", "a", "b"))
    path = tmp_path / test_plugins.plugin_store.PLUGINS_FILE
    held = json.loads(path.read_text(encoding="utf-8"))
    held[0]["content"]["reply"] = [{"do": "hide", "pattern": 5}]
    path.write_text(json.dumps(held), encoding="utf-8")
    admin.post("/api/chat/sessions", json={"title": "my card is 4111"})
    assert settled(admin, webhook)
    assert receiver.bodies("chat.created")[0]["data"].get("title") is None


def test_a_plugin_that_only_changes_replies_keeps_the_title_in_a_webhook(admin, receiver):
    webhook = add_webhook(admin, receiver.url, ["chat.created"], include_private_text=True)
    test_plugins.switched_on(admin, test_plugins.replacing("Tidy", "a", "b"))
    admin.post("/api/chat/sessions", json={"title": "Private plans"})
    assert settled(admin, webhook)
    assert receiver.bodies("chat.created")[0]["data"]["title"] == "Private plans"


def test_a_ticked_webhook_gets_the_error_text_without_keys(admin, receiver):
    webhook = add_webhook(admin, receiver.url, ["model.error"], include_private_text=True)
    chat_stream.announce_model_error("a", "openai", MODEL, {"kind": "refused", "status": 401},
                                     f"401: no account for Authorization: Bearer {MADE_UP_KEY}")
    assert settled(admin, webhook)
    assert receiver.bodies("model.error")[0]["data"]["error"] == "401: no account for Authorization: __secret_removed__"
    assert MADE_UP_KEY.encode() not in receiver.calls[0][1]


def test_a_new_account_is_announced_with_its_role_and_with_its_name_when_ticked(admin, receiver):
    webhook = add_webhook(admin, receiver.url, ["user.created"], include_private_text=True)
    made = admin.post("/api/auth/users", json={"email": "new@example.com", "name": "New", "password": PASSWORD}).json()
    assert settled(admin, webhook)
    assert receiver.bodies("user.created")[0]["data"] == {"account_id": made["id"], "role": "user", "name": "New",
                                                          "email": "new@example.com"}


def test_cloning_a_chat_announces_it_and_importing_does_not(admin, receiver):
    chat = admin.post("/api/chat/sessions", json={"title": "q"}).json()
    webhook = add_webhook(admin, receiver.url, ["chat.created"])
    clone = admin.post(f"/api/chat/sessions/{chat['id']}/clone").json()
    admin.post("/api/chat/sessions/import", json={"chats": [{"title": "old", "messages": [
        {"role": "user", "content": "a"}]}]})
    assert settled(admin, webhook)
    assert [body["data"]["chat_id"] for body in receiver.bodies("chat.created")] == [clone["id"]]


def test_a_failing_address_is_tried_again_with_growing_pauses_then_given_up(admin, receiver, pauses):
    receiver.answers = [500, 503, 429, 500, 500]
    webhook = add_webhook(admin, receiver.url)
    admin.post("/api/chat/sessions", json={})
    last = settled(admin, webhook)[0]
    assert (last["state"], last["attempts"], last["status"], last["next_try"]) == (FAILED, 5, 500, "")
    assert pauses == list(webhook_sender.RETRY_PAUSES_SECONDS) == sorted(set(pauses))
    assert len({headers["X-Starfire-Delivery"] for headers, _ in receiver.calls}) == 1


def test_an_address_that_recovers_gets_the_event(admin, receiver):
    receiver.answers = [500, 200]
    webhook = add_webhook(admin, receiver.url)
    admin.post("/api/chat/sessions", json={})
    last = settled(admin, webhook)[0]
    assert (last["state"], last["attempts"], last["status"], last["problem"]) == (DELIVERED, 2, 200, "")


@pytest.mark.parametrize("status", [302, 400, 410])
def test_a_refusal_or_redirect_is_not_tried_again_or_followed(admin, receiver, status):
    receiver.answers = [status]
    webhook = add_webhook(admin, receiver.url)
    admin.post("/api/chat/sessions", json={})
    last = settled(admin, webhook)[0]
    assert (last["state"], last["attempts"], last["status"]) == (FAILED, 1, status)
    assert len(receiver.calls) == 1


@pytest.mark.parametrize("change", [{"enabled": False}, {"events": ["user.created"]}])
def test_a_webhook_turned_off_or_unticked_between_two_tries_gets_nothing_more(admin, receiver, monkeypatch, change):
    receiver.answers = [500]
    webhook = add_webhook(admin, receiver.url)

    async def changed_meanwhile(seconds):
        WebhookStore(config.data_dir).change(webhook["id"], **change)

    monkeypatch.setattr(server_events._listeners[0].__self__, "_sleep", changed_meanwhile)
    admin.post("/api/chat/sessions", json={})
    assert settled(admin, webhook)[0]["problem"] == webhook_sender.TURNED_OFF
    assert len(receiver.calls) == 1


def test_the_test_button_tries_once_and_says_what_happened(admin, receiver):
    webhook = add_webhook(admin, receiver.url)
    receiver.answers = [200, 500]
    first = admin.post(f"/api/webhooks/{webhook['id']}/test").json()
    second = admin.post(f"/api/webhooks/{webhook['id']}/test").json()
    assert (first["state"], first["status"], first["event"]) == (DELIVERED, 200, "webhook.test")
    assert (second["state"], second["problem"]) == (FAILED, "it answered 500")
    assert [d["id"] for d in deliveries(admin, webhook)] == [second["id"], first["id"]]
    assert len(receiver.calls) == 2


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://localhost/x", "http://[::1]/x", "http://10.0.0.5/x",
                                 "http://169.254.169.254/latest", "http://[::ffff:192.168.0.10]/x", "http://0.0.0.0/x",
                                 "http://[::127.0.0.1]/x", "http://[64:ff9b::7f00:1]/x", "http://[fec0::1]/x"])
def test_a_private_address_is_refused_unless_the_admin_allows_it(admin, url):
    body = {"name": "Home", "url": url, "events": ALL_EVENTS}
    refused = admin.post("/api/webhooks", json=body)
    assert (refused.status_code, refused.json()["detail"]) == (400, webhook_sender.PRIVATE_ADDRESS)
    assert admin.post("/api/webhooks", json={**body, "allow_private_address": True}).status_code == 200


def test_a_public_name_that_turns_private_later_is_not_contacted(admin, receiver, monkeypatch):
    resolving_to(monkeypatch, "93.184.216.34")
    port = receiver.server.server_port
    webhook = add_webhook(admin, f"http://hooks.example.com:{port}/", allow_private_address=False)
    resolving_to(monkeypatch, "127.0.0.1")
    admin.post("/api/chat/sessions", json={})
    last = settled(admin, webhook)[0]
    assert (last["state"], last["attempts"], last["problem"]) == (FAILED, 1, webhook_sender.PRIVATE_ADDRESS)
    assert receiver.calls == []


@pytest.mark.parametrize("address", ["::127.0.0.1", "64:ff9b::7f00:1", "fec0::1"])
def test_a_public_name_that_turns_into_a_disguised_private_address_is_not_contacted(admin, monkeypatch, address):
    resolving_to(monkeypatch, "2606:4700::1111")
    webhook = add_webhook(admin, PUBLIC_URL, allow_private_address=False)
    resolving_to(monkeypatch, address)
    assert admin.post(f"/api/webhooks/{webhook['id']}/test").json()["problem"] == webhook_sender.PRIVATE_ADDRESS


def test_a_name_without_an_address_is_tried_again(admin, monkeypatch, pauses):
    resolving_to(monkeypatch)
    webhook = add_webhook(admin, PUBLIC_URL, allow_private_address=False)
    admin.post("/api/chat/sessions", json={})
    last = settled(admin, webhook)[0]
    assert (last["attempts"], last["problem"]) == (5, webhook_sender.ADDRESS_NOT_FOUND)


def test_changing_the_address_or_the_permission_checks_the_address_again(admin, monkeypatch):
    webhook = add_webhook(admin, "http://127.0.0.1:9/x")
    path = f"/api/webhooks/{webhook['id']}"
    assert admin.patch(path, json={"allow_private_address": False}).status_code == 400
    resolving_to(monkeypatch, "93.184.216.34")
    changed = admin.patch(path, json={"url": PUBLIC_URL, "allow_private_address": False, "name": "Out"})
    assert (changed.status_code, changed.json()["url"], changed.json()["name"]) == (200, PUBLIC_URL, "Out")
    resolving_to(monkeypatch, "192.168.0.10")
    assert admin.patch(path, json={"url": "https://inside.example.com/"}).status_code == 400
    assert admin.patch(path, json={"enabled": False}).json()["enabled"] is False


@pytest.mark.parametrize("change", [
    {"url": "ftp://example.com/x"}, {"url": "nonsense"}, {"url": "https://me:pass@example.com/"}, {"url": ""},
    {"url": "https://example.com/" + "x" * 2000}, {"events": []}, {"events": ["chat.deleted"]}, {"name": " "},
])
def test_a_webhook_that_makes_no_sense_is_refused(admin, change):
    body = {"name": "Home", "url": "http://127.0.0.1:9/x", "events": ALL_EVENTS, "allow_private_address": True, **change}
    assert admin.post("/api/webhooks", json=body).status_code == 400
    assert admin.get("/api/webhooks").json()["webhooks"] == []


def test_deleting_a_webhook_deletes_its_log(admin, receiver):
    webhook, other = add_webhook(admin, receiver.url), add_webhook(admin, receiver.url)
    for made in (webhook, other):
        admin.post(f"/api/webhooks/{made['id']}/test")
    assert admin.delete(f"/api/webhooks/{webhook['id']}").status_code == 200
    assert admin.delete(f"/api/webhooks/{webhook['id']}").status_code == 404
    assert [d.webhook_id for d in DeliveryLog(config.data_dir)._load()] == [other["id"]]


def test_the_log_keeps_the_newest_deliveries_of_each_webhook(tmp_path):
    log = DeliveryLog(str(tmp_path))
    quiet = log.add("quiet", "chat.created")
    busy = [log.add("busy", "chat.created").id for _ in range(webhook_store.MAX_DELIVERIES_PER_WEBHOOK + 2)]
    assert [d.id for d in log.of("quiet")] == [quiet.id]
    assert [d.id for d in log.of("busy")] == busy[:1:-1]


def test_a_delivery_cut_off_by_a_restart_is_shown_as_failed(tmp_path):
    log = DeliveryLog(str(tmp_path))
    log.add("a", "chat.created")
    log.settle_lost()
    assert [(d.state, d.problem) for d in log.of("a")] == [(FAILED, webhook_store.LOST_IN_A_RESTART)]


def test_a_flood_of_events_is_capped_and_said_in_the_log(monkeypatch):
    monkeypatch.setattr(webhook_sender, "MAX_WAITING_PER_WEBHOOK", 2)
    store = WebhookStore(config.data_dir)
    webhook, _ = store.add("Home", "http://127.0.0.1:9/x", ["chat.created"], allow_private_address=True)

    async def flood():
        sender = webhook_sender.WebhookSender()
        sender.start()
        for _ in range(3):
            sender.take(server_events.Event("chat.created", {}, dict, ""))
        await asyncio.sleep(0)
        problems = [d.problem for d in DeliveryLog(config.data_dir).of(webhook.id)]
        await sender.stop()
        return problems

    assert asyncio.run(flood()) == [webhook_sender.TOO_MANY_WAITING, "", ""]


def test_a_slow_receiver_does_not_hold_up_the_others(monkeypatch):
    store = WebhookStore(config.data_dir)
    slow, _ = store.add("Slow", "http://127.0.0.1:9/x", ["chat.created"], allow_private_address=True)
    quick, _ = store.add("Quick", "http://127.0.0.1:9/x", ["user.created"], allow_private_address=True)
    begun = []

    async def run():
        may_answer, quick_done = asyncio.Event(), asyncio.Event()

        async def send(webhook, delivery, notice):
            begun.append(webhook.id)
            if webhook.id == slow.id:
                await may_answer.wait()
            else:
                quick_done.set()
            return webhook_sender.Outcome(True, 200)

        monkeypatch.setattr(webhook_sender, "_send_once", send)
        sender = webhook_sender.WebhookSender()
        sender.start()
        for _ in range(webhook_sender.MAX_SENDING_AT_ONCE):
            sender.take(server_events.Event("chat.created", {}, dict, ""))
        sender.take(server_events.Event("user.created", {}, dict, ""))
        try:
            await asyncio.wait_for(quick_done.wait(), rejoin.WAIT_SECONDS)
            assert begun.count(slow.id) == 2
            may_answer.set()
            await asyncio.gather(*sender._sending)
        finally:
            await sender.stop()

    asyncio.run(run())
    assert (begun.count(slow.id), begun.count(quick.id)) == (webhook_sender.MAX_SENDING_AT_ONCE, 1)


def test_a_webhook_whose_secret_cannot_be_read_sends_nothing(admin, receiver, tmp_path):
    webhook = add_webhook(admin, receiver.url)
    os.remove(tmp_path / ".key")
    tested = admin.post(f"/api/webhooks/{webhook['id']}/test").json()
    assert (tested["state"], tested["problem"]) == (FAILED, webhook_sender.UNREADABLE)
    assert receiver.calls == []


@pytest.mark.parametrize("damaged", ["encrypted_secret", "encrypted_url"])
def test_one_unreadable_value_is_enough_to_send_nothing(admin, receiver, damaged):
    webhook = add_webhook(admin, receiver.url)
    WebhookStore(config.data_dir)._changed(webhook["id"], {damaged: "not encrypted"})
    tested = admin.post(f"/api/webhooks/{webhook['id']}/test").json()
    assert (tested["state"], tested["problem"]) == (FAILED, webhook_sender.UNREADABLE)
    assert receiver.calls == []


def test_an_answer_that_keeps_dripping_is_cut_off_after_the_whole_time(admin, monkeypatch):
    assert webhook_sender.SEND_SECONDS == 10
    monkeypatch.setattr(webhook_sender, "SEND_SECONDS", 1)
    drips, pause_seconds = 40, 0.1

    class DrippingHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for number in range(drips):
                    self.wfile.write(f"X-Drip-{number}: 1\r\n".encode())
                    time.sleep(pause_seconds)
                self.wfile.write(b"Content-Length: 0\r\n\r\n")
            except OSError:
                self.close_connection = True

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), DrippingHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        webhook = add_webhook(admin, f"http://127.0.0.1:{server.server_port}/")
        tested = admin.post(f"/api/webhooks/{webhook['id']}/test").json()
    finally:
        server.shutdown()
        server.server_close()
    assert (tested["state"], tested["problem"]) == (FAILED, webhook_sender.TOO_SLOW)


def test_a_backup_leaves_webhooks_out(admin, tmp_path):
    add_webhook(admin, "http://127.0.0.1:9/x")
    with zipfile.ZipFile(io.BytesIO(), "w") as backup:
        for name in ("users.json", webhook_store.WEBHOOKS_FILE):
            routes._add_to_backup(backup, str(tmp_path / name), name)
        assert backup.namelist() == ["users.json"]


def test_a_listener_that_breaks_never_breaks_what_it_listens_to(monkeypatch):
    heard = []

    def broken(event):
        raise RuntimeError("no")

    monkeypatch.setattr(server_events, "_listeners", [broken, heard.append])
    server_events.publish("chat.created", {"chat_id": "a"})
    assert [event.facts for event in heard] == [{"chat_id": "a"}]


@pytest.fixture
def heard(monkeypatch):
    events = []
    monkeypatch.setattr(server_events, "_listeners", [events.append])
    return events


def model_answers(monkeypatch, handle):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(chat_stream.httpx, "AsyncClient",
                        lambda *args, **kwargs: real_client(transport=httpx.MockTransport(handle)))


def raising(error):
    def handle(request):
        raise error
    return handle


@pytest.mark.parametrize("handle, facts", [
    (lambda request: httpx.Response(500, text="secret words"), {"kind": "refused", "status": 500}),
    (raising(httpx.ConnectError("no")), {"kind": "unreachable"}),
    (raising(httpx.ConnectTimeout("no")), {"kind": "timed_out"}),
    (raising(httpx.ReadTimeout("no")), {"kind": "timed_out"}),
    (raising(httpx.ReadError("no")), {"kind": "broke_off"}),
    (lambda request: httpx.Response(200, text='data: {"error": "odd"}\n\n'), {"kind": "failed"}),
])
def test_a_failed_model_call_is_announced_once_without_its_text(monkeypatch, heard, handle, facts):
    model_answers(monkeypatch, handle)

    async def collect():
        return [item async for item in chat_stream.stream_chat_once(
            "https://models.example.com/v1", None, "m", [{"role": "user", "content": "x"}], None, None)]

    assert [kind for kind, _ in asyncio.run(collect())] == ["error"]
    assert [(event.name, event.facts) for event in heard] == [
        ("model.error", {"account_id": None, "provider": "openai", "model": "m", **facts})]


def test_a_very_long_model_name_is_cut_before_it_is_announced(heard):
    chat_stream.announce_model_error("a", "openai", "m" * 5000, {"kind": "offline"}, "")
    assert heard[0].facts["model"] == "m" * 200


def test_a_server_that_repeats_the_key_does_not_get_it_into_the_event(monkeypatch, heard):
    APIKeyManager(config.data_dir).save("some-connection", MADE_UP_KEY)
    model_answers(monkeypatch, lambda request: httpx.Response(
        401, text=f"refused {request.headers['Authorization']}, key {MADE_UP_KEY} is unknown"))

    async def collect():
        return [item async for item in chat_stream.stream_chat_once(
            "https://models.example.com/v1", MADE_UP_KEY, "m", [], None, None)]

    asyncio.run(collect())
    assert [event.private_text() for event in heard] == [
        {"error": "401: refused Bearer __secret_removed__, key __secret_removed__ is unknown"}]


def test_a_refused_owner_only_model_is_not_a_model_error(monkeypatch, heard):
    monkeypatch.setattr(chat_stream.arty_account, "is_refused", lambda base_url, model: True)

    async def collect():
        return [item async for item in chat_stream.stream_chat_once("https://a.example.com/v1", None, "m", [], None, None)]

    assert asyncio.run(collect()) and heard == []


def test_a_chat_with_an_offline_connection_is_a_model_error(admin, monkeypatch):
    heard = []
    monkeypatch.setattr(server_events, "_listeners", [heard.append])

    async def offline(endpoint):
        raise routes.HTTPException(routes.CONNECTION_OFFLINE, "it is offline")

    monkeypatch.setattr(routes, "_require_connection_up", offline)
    session_id, question = chat_with_question(admin)
    assert ask(admin, session_id, question).status_code == 503
    assert [event.facts for event in heard if event.name == "model.error"] == [
        {"account_id": admin.user_id, "provider": "openai", "model": MODEL, "kind": "offline"}]


def test_a_failure_behind_an_app_key_is_a_model_error(heard):
    key = app_key_api.AppKey(id="k", name="k", user_id="owner", digest="", grants=[])
    app_key_api.unreachable_upstream(httpx.ConnectError("no"), key, "m")
    app_key_api.refused_upstream(httpx.Response(502), key, "m", 0.0)
    common = {"account_id": "owner", "provider": "openai", "model": "m"}
    assert [event.facts for event in heard] == [{**common, "kind": "unreachable"},
                                                {**common, "kind": "refused", "status": 502}]
