import asyncio
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import account_work
import auth_routes
import passkey_routes
import routes
import task_scheduler
import test_passkeys
import test_ask_user as asking
import test_reply_keeps_going as keeping
import test_reply_rejoin as rejoin
from config import config
from measured_time import allowed_seconds, slowness
from test_reply_keeps_going import account_id, client_for, client_with_a_copied_cookie, connection, running_reply
from test_reply_rejoin import HEADERS, MODEL, PASSWORD, WAIT_SECONDS, chat_with_question, events, saved_messages, signed_in, wait_for

held_replies = rejoin.held_replies
scripted_model = asking.scripted_model
plain_app = rejoin.app
pytestmark = pytest.mark.usefixtures("unreadable_model_lists", "nothing_is_rechecked_in_time")

NEVER_IN_THIS_TEST = 600
AT_ONCE_SECONDS = 2
SECONDS_TO_END_ANYTHING = account_work.SECONDS_TO_END_CLEANLY + account_work.SECONDS_TO_END_AT_ONCE
NEW_PASSWORD = "a different long password"
PASSWORD_CHANGED = "the password of this account was changed, so the reply was stopped"
SIGNED_OUT = "this account was signed out everywhere, so the reply was stopped"
CLOSED = "this account was disabled or removed, so the reply was stopped"


@pytest.fixture
def nothing_is_rechecked_in_time(monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", NEVER_IN_THIS_TEST)


@pytest.fixture
def app(plain_app):
    plain_app.include_router(passkey_routes.router)
    hashed = auth_routes.users.find_by_email("sam@example.com").password_hash
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", hashed)
    return plain_app


@pytest.fixture
def boss(app):
    with client_for(app) as client:
        yield signed_in(client, "boss@example.com")


@pytest.fixture
def sam(app):
    with client_for(app) as client:
        yield signed_in(client, "sam@example.com")


def change_own_password(sam, boss):
    return sam.post("/api/auth/password", json={"current": PASSWORD, "password": NEW_PASSWORD, "confirm": NEW_PASSWORD})


def sign_out_everywhere(sam, boss):
    assert sam.post("/api/auth/passkeys/confirm", json={"password": PASSWORD}).status_code == 200
    return sam.delete("/api/auth/passkeys")


def reset_password(sam, boss):
    return boss.post(f"/api/auth/users/{account_id()}/password", json={"password": NEW_PASSWORD})


def disable(sam, boss):
    return boss.patch(f"/api/auth/users/{account_id()}", json={"disabled": True})


def delete(sam, boss):
    return boss.delete(f"/api/auth/users/{account_id()}")


every_change = pytest.mark.parametrize("change, reason", [
    (change_own_password, PASSWORD_CHANGED), (sign_out_everywhere, SIGNED_OUT), (reset_password, PASSWORD_CHANGED),
    (disable, CLOSED), (delete, CLOSED)])


def in_thread(work):
    result = {}
    thread = threading.Thread(target=lambda: result.update(response=work()), daemon=True)
    thread.start()
    return thread, result


def request_body(endpoint, session_id="", question=None, turn_id="turn-a"):
    chat = {"session_id": session_id, "reply_index": 1} if session_id else {}
    return {"endpoint_id": endpoint.id, "model": MODEL, "turn_id": turn_id,
            "messages": question or [{"role": "user", "content": "tell me a story"}], **chat}


def ask(client, endpoint, session_id="", question=None, turn_id="turn-a"):
    body = request_body(endpoint, session_id, question, turn_id)
    return in_thread(lambda: client.post("/api/chat_stream", json=body))


def open_work():
    user_id = account_id()
    return lambda: [work for work in account_work._open if work.user_id == user_id]


def ended_at_once(thread, result):
    thread.join(allowed_seconds(AT_ONCE_SECONDS, slowness()))
    assert not thread.is_alive()
    return result["response"]


@every_change
def test_a_change_ends_the_replies_of_every_browser_before_it_is_answered(app, sam, boss, held_replies, change, reason):
    endpoint = connection()
    thief = client_with_a_copied_cookie(app, sam)
    mine, question = chat_with_question(sam)
    stolen, _ = chat_with_question(sam)
    reading = [ask(sam, endpoint, mine, question), ask(thief, endpoint, stolen, question, "turn-b")]
    first, second = wait_for(lambda: running_reply(sam, mine)), wait_for(lambda: running_reply(sam, stolen))
    runs = [routes.reply_runs.get(account_id(), reply["id"]) for reply in (first, second)]
    reading.append(in_thread(lambda: thief.get(f"/api/chat/replies/{first['id']}/events")))
    still_open = open_work()
    assert wait_for(lambda: len(still_open()) == 5)
    assert change(sam, boss).status_code == 200
    assert [run.finished for run in runs] == [True, True] and still_open() == []
    for each in reading:
        streamed = events(ended_at_once(*each).text)
        assert streamed[-1] == {"error": reason} and {"delta": "first part"} in streamed


@every_change
def test_a_change_ends_a_reply_outside_a_saved_chat(app, sam, boss, held_replies, change, reason):
    reading = ask(client_with_a_copied_cookie(app, sam), connection())
    still_open = open_work()
    assert wait_for(lambda: [work for work in still_open() if work.user_id])
    time.sleep(0.2)
    assert change(sam, boss).status_code == 200
    assert still_open() == []
    streamed = events(ended_at_once(*reading).text)
    assert streamed == [{"delta": "first part"}, {"error": reason}]


@every_change
@pytest.mark.parametrize("saved_chat", [True, False])
@pytest.mark.parametrize("grace_seconds", [0, NEVER_IN_THIS_TEST])
def test_a_change_ends_a_reply_that_still_waits_for_its_checks(app, sam, boss, held_replies, monkeypatch, change, reason,
                                                               saved_chat, grace_seconds):
    monkeypatch.setattr(routes, "CHECKS_GRACE_SECONDS", grace_seconds)
    in_checks, leave_checks = keeping.hold_the_checks(monkeypatch)
    session_id, question = chat_with_question(sam) if saved_chat else ("", None)
    reading = ask(sam, connection(), session_id, question)
    assert in_checks.wait(WAIT_SECONDS)
    time.sleep(0.1)
    still_open = open_work()
    assert change(sam, boss).status_code == 200
    assert still_open() == [] and not routes.reply_runs._runs
    response = ended_at_once(*reading)
    if response.status_code == 200:
        assert events(response.text) == [{"error": reason}]
    else:
        assert (response.status_code, response.json()["detail"]) == (409, reason)


@every_change
def test_a_change_ends_a_reply_that_waits_for_an_answer(app, sam, boss, scripted_model, change, reason):
    session_id, question = chat_with_question(sam)
    reading = asking.start_asking(sam, connection(), session_id, question)
    waiting = asking.open_question(session_id)
    assert waiting
    assert change(sam, boss).status_code == 200
    assert waiting.id not in asking.ask_user._waiting
    assert events(ended_at_once(*reading).text)[-1] == {"error": reason}
    assert len(scripted_model.rounds) == 1


def test_a_change_leaves_the_replies_of_other_accounts_alone(app, sam, boss, held_replies):
    session_id, question = chat_with_question(boss)
    reading = ask(boss, connection(), session_id, question)
    assert wait_for(lambda: running_reply(boss, session_id))
    assert change_own_password(sam, boss).status_code == 200
    assert running_reply(boss, session_id)
    held_replies.set()
    assert events(ended_at_once(*reading).text)[-1] == {"done": True}


@pytest.mark.parametrize("refused", [
    {"current": "wrong", "password": NEW_PASSWORD, "confirm": NEW_PASSWORD},
    {"current": PASSWORD, "password": NEW_PASSWORD, "confirm": "something else"}])
def test_a_refused_password_change_ends_nothing(sam, held_replies, refused):
    session_id, question = chat_with_question(sam)
    reading = ask(sam, connection(), session_id, question)
    assert wait_for(lambda: running_reply(sam, session_id))
    assert sam.post("/api/auth/password", json=refused).status_code == 400
    assert running_reply(sam, session_id)
    held_replies.set()
    assert events(ended_at_once(*reading).text)[-1] == {"done": True}


def test_deleting_an_account_does_not_make_its_folder_again(app, sam, boss, held_replies, tmp_path):
    session_id, question = chat_with_question(sam)
    reading = ask(sam, connection(), session_id, question)
    assert wait_for(lambda: running_reply(sam, session_id))
    folder = tmp_path / "users" / account_id()
    assert folder.exists()
    assert delete(sam, boss).status_code == 200
    assert not folder.exists()
    held_replies.set()
    ended_at_once(*reading)
    time.sleep(0.2)
    assert not folder.exists()


def test_a_reply_that_outlives_its_deleted_account_does_not_make_the_folder_again(app, sam, held_replies, monkeypatch,
                                                                                         tmp_path):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0.2)
    session_id, question = chat_with_question(sam)
    reading = ask(sam, connection(), session_id, question)
    running = wait_for(lambda: running_reply(sam, session_id))
    folder, user_id = tmp_path / "users" / account_id(), account_id()
    run = routes.reply_runs.get(user_id, running["id"])
    auth_routes.users.delete(user_id)
    routes.registry.delete_user_data(user_id)
    assert wait_for(lambda: run.finished)
    assert events(ended_at_once(*reading).text)[-1] == {"error": CLOSED}
    assert not folder.exists()


@pytest.mark.parametrize("change, broken", [(change_own_password, "revoke_all_after"), (reset_password, "revoke_all_for"),
                                            (sign_out_everywhere, "revoke_all_for"), (disable, "revoke_all_for")])
def test_replies_end_even_when_the_sign_ins_cannot_be_written(app, sam, boss, held_replies, monkeypatch, change, broken):
    session_id, question = chat_with_question(sam)
    reading = ask(sam, connection(), session_id, question)
    assert wait_for(lambda: running_reply(sam, session_id))

    def busy(*args, **kwargs):
        raise auth_routes.StoreBusy("held")

    monkeypatch.setattr(auth_routes.sessions, broken, busy)
    assert change(sam, boss).status_code == 503
    assert "error" in events(ended_at_once(*reading).text)[-1]


def test_a_reply_can_be_asked_for_after_the_change(app, sam, boss, held_replies):
    session_id, question = chat_with_question(sam)
    assert change_own_password(sam, boss).status_code == 200
    held_replies.set()
    assert events(ended_at_once(*ask(sam, connection(), session_id, question)).text)[-1] == {"done": True}
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user", "assistant"]


def test_a_change_ends_a_model_download(app, sam, boss, monkeypatch):
    started = threading.Event()

    async def endless_download(*args):
        yield 1, 100
        started.set()
        await asyncio.sleep(NEVER_IN_THIS_TEST)

    monkeypatch.setattr(routes.comfyui_client, "pull_checkpoint", endless_download)
    monkeypatch.setattr(routes.comfyui_config, "get", lambda: SimpleNamespace(checkpoints_dir="models"))
    thief = client_with_a_copied_cookie(app, boss)
    loading = in_thread(lambda: thief.post("/api/comfyui/pull-checkpoint", json={"url": "u", "filename": "f"}))
    assert started.wait(WAIT_SECONDS)
    assert change_own_password(boss, boss).status_code == 200
    assert events(ended_at_once(*loading).text) == [
        {"downloaded": 1, "total": 100},
        {"error": "the password of this account was changed, so the download was stopped"}]


def test_a_stream_nobody_read_before_the_change_says_only_why_it_ended():
    closed = []

    async def chunks():
        try:
            yield b"secret"
        finally:
            closed.append(True)

    async def read():
        before = account_work.ended_with_the_account(chunks(), "sam", str.encode)
        await asyncio.to_thread(account_work.end_everything_of, "sam", account_work.PASSWORD_CHANGED)
        after = account_work.ended_with_the_account(chunks(), "sam", str.encode)
        return [part async for part in before], [part async for part in after]

    assert asyncio.run(read()) == ([account_work.PASSWORD_CHANGED.encode()], [b"secret"])


@pytest.mark.parametrize("follows_a_run", [False, True])
def test_a_reader_that_stopped_reading_holds_nothing_up_and_its_source_is_closed(follows_a_run):
    closed = []

    async def chunks():
        try:
            yield b"one"
            yield b"two"
        finally:
            closed.append(True)

    async def scenario():
        source = chunks()
        stream = account_work.awaited_by_the_account(source, "sam") if follows_a_run else \
            account_work.ended_with_the_account(source, "sam", str.encode)
        read, started = [await anext(stream)], time.monotonic()
        await asyncio.to_thread(account_work.end_everything_of, "sam", account_work.PASSWORD_CHANGED)
        took, closed_in_time = time.monotonic() - started, bool(closed)
        return took, closed_in_time, read + [part async for part in stream]

    before = slowness()
    took, *outcome = asyncio.run(scenario())
    assert took < allowed_seconds(1, max(before, slowness()), instead_of=SECONDS_TO_END_ANYTHING)
    assert outcome == ([False, [b"one", b"two"]] if follows_a_run else [True, [b"one", account_work.PASSWORD_CHANGED.encode()]])


def test_a_stream_cancelled_by_its_reader_is_not_taken_for_a_change():
    async def silent():
        await asyncio.sleep(NEVER_IN_THIS_TEST)
        yield b"never"

    async def cancelled():
        stream = account_work.ended_with_the_account(silent(), "sam", str.encode)
        reading = asyncio.ensure_future(anext(stream))
        await asyncio.sleep(0)
        reading.cancel()
        await asyncio.wait({reading})
        return reading.cancelled(), [work for work in account_work._open if work.user_id == "sam"]

    assert asyncio.run(cancelled()) == (True, [])


def test_a_late_order_to_end_does_not_cut_off_the_answer_that_is_being_sent():
    async def answered():
        with account_work.ending_this_task("sam"):
            [work] = [work for work in account_work._open if work.user_id == "sam"]
            account_work._tell_to_end(work, account_work.PASSWORD_CHANGED)
        await asyncio.sleep(0.01)
        return "sent"

    assert asyncio.run(answered()) == "sent"


def test_work_that_does_not_end_holds_up_the_change_only_for_a_while(monkeypatch, caplog):
    monkeypatch.setattr(account_work, "SECONDS_TO_END_CLEANLY", 0.05)
    monkeypatch.setattr(account_work, "SECONDS_TO_END_AT_ONCE", 0.05)

    async def stubborn():
        work = account_work.begin("sam", lambda _: None)
        await asyncio.to_thread(account_work.end_everything_of, "sam", account_work.PASSWORD_CHANGED)
        account_work.finish(work)

    asyncio.run(stubborn())
    assert "did not in time" in caplog.text


@pytest.mark.parametrize("change, ends", [(change_own_password, False), (sign_out_everywhere, False), (disable, True),
                                          (delete, True)])
def test_a_scheduled_task_ends_only_with_its_account(app, sam, boss, monkeypatch, tmp_path, change, ends):
    happened, release = [], threading.Event()

    async def slow_task(*args, **kwargs):
        happened.append("started")
        try:
            while not release.is_set():
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            happened.append("cancelled")
            raise
        happened.append("finished")
        return "done"

    monkeypatch.setattr(task_scheduler, "live_runs", {})
    monkeypatch.setattr(routes.scheduler, "chat_fn", slow_task)
    user_id, endpoint = account_id(), connection()
    task = sam.post("/api/tasks", json={"name": "t", "prompt": "p", "endpoint_id": endpoint.id, "model": MODEL,
                                        "schedule": "daily", "scheduled_time": "09:00"})
    assert task.status_code == 200, task.text
    running = in_thread(lambda: sam.post(f"/api/tasks/{task.json()['id']}/run"))
    assert wait_for(lambda: happened)
    assert change(sam, boss).status_code == 200
    assert happened == (["started", "cancelled"] if ends else ["started"])
    release.set()
    running[0].join(WAIT_SECONDS)
    time.sleep(0.1)
    assert (tmp_path / "users" / user_id).exists() == (change is not delete)


def test_a_passkey_sign_in_in_the_same_browser_leaves_its_running_reply_alone(app, held_replies, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    monkeypatch.setattr(config, "public_base_url", test_passkeys.SITE)
    with TestClient(app, base_url=test_passkeys.SITE, headers=HEADERS) as sam:
        signed_in(sam, "sam@example.com")
        assert sam.post("/api/auth/passkeys/confirm", json={"password": PASSWORD}).status_code == 200
        key, made = test_passkeys.added(sam)
        session_id, question = chat_with_question(sam)
        reading = ask(sam, connection(), session_id, question)
        run = routes.reply_runs.get(account_id(), wait_for(lambda: running_reply(sam, session_id))["id"])
        cookies = dict(sam.cookies)
        assert (made.status_code, test_passkeys.tried(sam, key).status_code) == (200, 200)
        assert dict(sam.cookies) != cookies
        time.sleep(0.3)
        assert not run.finished
        held_replies.set()
        streamed = events(ended_at_once(*reading).text)
    assert streamed[-1] == {"done": True}
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user", "assistant"]
