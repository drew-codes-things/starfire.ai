import asyncio
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import auth_routes
import builtin_tools
import routes
import shell_tool
import test_reply_rejoin as rejoin
from test_reply_rejoin import (HEADERS, MODEL, WAIT_SECONDS, ask_in_thread, chat_with_question, events,
                               saved_messages, signed_in, wait_for)

app = rejoin.app
held_replies = rejoin.held_replies
pytestmark = pytest.mark.usefixtures("unreadable_model_lists")


def client_for(app):
    return TestClient(app, base_url="https://testserver", headers=HEADERS)


def connection():
    return routes.endpoints.add("https://models.example.com/v1", kind="api-key")


def account_id(email="sam@example.com"):
    return auth_routes.users.find_by_email(email).id


def running_reply(client, session_id):
    return client.get(f"/api/chat/sessions/{session_id}").json().get("running_reply")


def marks():
    return routes.reply_keeping.ReplyMarks(routes.registry.dir_for(account_id()))


def test_signing_out_stops_a_reply_that_is_writing_nothing(app, held_replies, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    endpoint = connection()
    with client_for(app) as sam, client_for(app) as other:
        signed_in(sam, "sam@example.com")
        signed_in(other, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        running = wait_for(lambda: running_reply(other, session_id))
        sam.post("/api/auth/logout")
        stopped = wait_for(lambda: running_reply(other, session_id) is None)
        held_replies.set()
        asking.join(WAIT_SECONDS)
        replay = events(other.get(f"/api/chat/replies/{running['id']}/events").text)
    assert stopped
    assert routes.reply_keeping.SIGNED_OUT_STOPPED_REPLY in [event.get("error") for event in replay]
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user"]


def test_signing_out_somewhere_else_leaves_the_reply_running(app, held_replies, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    endpoint = connection()
    with client_for(app) as sam, client_for(app) as other:
        signed_in(sam, "sam@example.com")
        signed_in(other, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        assert wait_for(lambda: running_reply(sam, session_id))
        other.post("/api/auth/logout")
        assert not wait_for_briefly(lambda: running_reply(sam, session_id) is None)
        held_replies.set()
        asking.join(WAIT_SECONDS)
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user", "assistant"]


def wait_for_briefly(check):
    done = threading.Event()
    for _ in range(20):
        if check():
            return True
        done.wait(0.02)
    return False


@pytest.mark.parametrize("delete_path", ["/api/chat/sessions/{id}", "/api/chat/sessions?confirm=delete-all"])
def test_deleting_the_chat_stops_its_reply(app, held_replies, delete_path):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        running = wait_for(lambda: running_reply(sam, session_id))
        run = routes.reply_runs.get(account_id(), running["id"])
        assert sam.delete(delete_path.format(id=session_id)).status_code == 200
        ended = wait_for(lambda: run.finished)
        held_replies.set()
        asking.join(WAIT_SECONDS)
        replay = sam.get(f"/api/chat/replies/{running['id']}/events")
    assert ended
    assert replay.status_code == 404


@pytest.mark.parametrize("delete_path", ["/api/chat/sessions/{id}", "/api/chat/sessions?confirm=delete-all"])
def test_a_finished_reply_cannot_be_replayed_once_its_chat_is_deleted(app, held_replies, delete_path):
    held_replies.set()
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer).join(WAIT_SECONDS)
        reply_url = f"/api/chat/replies/{events(answer['response'].text)[0]['reply']['id']}/events"
        before = sam.get(reply_url).status_code
        sam.delete(delete_path.format(id=session_id))
        after = sam.get(reply_url).status_code
    assert (before, after) == (200, 404)


def test_a_chat_deleted_during_the_checks_gets_no_reply(app, held_replies, monkeypatch):
    in_checks, leave_checks = hold_the_checks(monkeypatch)
    held_replies.set()
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        assert in_checks.wait(WAIT_SECONDS)
        sam.delete(f"/api/chat/sessions/{session_id}")
        leave_checks.set()
        asking.join(WAIT_SECONDS)
    assert answer["response"].status_code == 404
    assert not routes.reply_runs._runs


def hold_the_checks(monkeypatch):
    in_checks, leave_checks = threading.Event(), threading.Event()

    async def slow_checks(*args, **kwargs):
        in_checks.set()
        while not leave_checks.is_set():
            await asyncio.sleep(0.02)

    monkeypatch.setattr(routes.screen_checks, "declined_request", slow_checks)
    return in_checks, leave_checks


def test_a_reopened_chat_says_a_reply_is_on_its_way_while_the_checks_run(app, held_replies, monkeypatch):
    in_checks, leave_checks = hold_the_checks(monkeypatch)
    endpoint = connection()
    with client_for(app) as sam, client_for(app) as kim:
        signed_in(sam, "sam@example.com")
        signed_in(kim, "kim@example.com")
        session_id, question = chat_with_question(sam)
        other_chat, _ = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        assert in_checks.wait(WAIT_SECONDS)
        during = sam.get(f"/api/chat/sessions/{session_id}").json()
        elsewhere = sam.get(f"/api/chat/sessions/{other_chat}").json()
        hidden = kim.get(f"/api/chat/sessions/{session_id}").status_code
        leave_checks.set()
        assert wait_for(lambda: running_reply(sam, session_id))
        held_replies.set()
        asking.join(WAIT_SECONDS)
        after = sam.get(f"/api/chat/sessions/{session_id}").json()
    assert (during["running_reply"], during["reply_expected"]) == (None, True)
    assert (elsewhere["reply_expected"], after["reply_expected"], hidden) == (False, False, 404)


def test_a_refused_request_leaves_no_reply_expected(app, held_replies):
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        refused = sam.post("/api/chat_stream", json={"endpoint_id": "gone", "model": MODEL, "messages": question,
                                                     "session_id": session_id, "reply_index": 1})
        assert refused.status_code == 404
        assert sam.get(f"/api/chat/sessions/{session_id}").json()["reply_expected"] is False


NEW_PASSWORD = "a different long password"
QUICK_RECHECK_SECONDS = 0.2


PASSWORD_STOPPED_REPLY = "the password of this account was changed, so the reply was stopped"


def change_password(client):
    changed = client.post("/api/auth/password", json={"current": rejoin.PASSWORD, "password": NEW_PASSWORD,
                                                      "confirm": NEW_PASSWORD})
    assert changed.status_code == 200


def test_changing_the_password_stops_your_own_reply_and_those_of_every_other_sign_in(app, held_replies, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", QUICK_RECHECK_SECONDS)
    endpoint = connection()
    with client_for(app) as sam, client_for(app) as other:
        signed_in(sam, "sam@example.com")
        signed_in(other, "sam@example.com")
        mine, question = chat_with_question(sam)
        theirs, _ = chat_with_question(other)
        answers = {}, {}
        asking = [ask_in_thread(sam, endpoint, mine, question, "turn-a", answers[0]),
                  ask_in_thread(other, endpoint, theirs, question, "turn-b", answers[1])]
        assert wait_for(lambda: running_reply(sam, mine) and running_reply(sam, theirs))
        change_password(sam)
        assert wait_for(lambda: running_reply(sam, mine) is None and running_reply(sam, theirs) is None)
        held_replies.set()
        for each in asking:
            each.join(WAIT_SECONDS)
        assert other.get("/api/auth/me").status_code == 401 and sam.get("/api/auth/me").status_code == 200
    for chat, answer in zip((mine, theirs), answers):
        streamed = events(answer["response"].text)
        assert "error" in streamed[-1] and {"delta": ", second part"} not in streamed
        assert [message["role"] for message in saved_messages(account_id(), chat)] == ["user"]


def client_with_a_copied_cookie(app, owner):
    thief = client_for(app)
    thief.portal = owner.portal
    thief.cookies.update(owner.cookies)
    return thief


@pytest.mark.parametrize("way_in", ["asked", "followed"])
def test_a_copied_cookie_stops_reading_when_the_password_is_changed(app, held_replies, monkeypatch, way_in):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", QUICK_RECHECK_SECONDS)
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        thief = client_with_a_copied_cookie(app, sam)
        session_id, question = chat_with_question(sam)
        asked, followed = {}, {}
        reading = [ask_in_thread(thief if way_in == "asked" else sam, endpoint, session_id, question, "turn-a", asked)]
        running = wait_for(lambda: running_reply(sam, session_id))
        reply_url = f"/api/chat/replies/{running['id']}/events"
        if way_in == "followed":
            reading.append(threading.Thread(target=lambda: followed.update(response=thief.get(reply_url))))
            reading[-1].start()
            threading.Event().wait(QUICK_RECHECK_SECONDS)
        change_password(sam)
        threading.Event().wait(QUICK_RECHECK_SECONDS)
        held_replies.set()
        for each in reading:
            each.join(WAIT_SECONDS)
        refused = thief.get(reply_url).status_code
        rejoined = events(sam.get(reply_url).text)
    stolen = events((asked if way_in == "asked" else followed)["response"].text)
    assert {"delta": "first part"} in stolen and {"delta": ", second part"} not in stolen
    assert "error" in stolen[-1] and {"done": True} not in stolen
    assert refused == 401
    assert "error" in rejoined[-1] and {"delta": ", second part"} not in rejoined
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user"]


@pytest.mark.parametrize("ending", ["password", "sign out"])
def test_a_reply_outside_a_saved_chat_ends_with_its_sign_in(app, held_replies, monkeypatch, ending):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", QUICK_RECHECK_SECONDS)
    started = threading.Event()
    held_stream = routes.stream_chat

    async def noting_stream(*args, **kwargs):
        async for chunk in held_stream(*args, **kwargs):
            yield chunk
            started.set()

    monkeypatch.setattr(routes, "stream_chat", noting_stream)
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        thief = client_with_a_copied_cookie(app, sam)
        answer = {}
        body = {"endpoint_id": endpoint.id, "model": MODEL, "messages": [{"role": "user", "content": "tell me a story"}]}
        asking = threading.Thread(target=lambda: answer.update(response=thief.post("/api/chat_stream", json=body)))
        asking.start()
        assert started.wait(WAIT_SECONDS)
        change_password(sam) if ending == "password" else sam.post("/api/auth/logout")
        threading.Event().wait(QUICK_RECHECK_SECONDS)
        held_replies.set()
        asking.join(WAIT_SECONDS)
    streamed = events(answer["response"].text)
    assert {"delta": ", second part"} not in streamed
    assert streamed[-1] == {"error": PASSWORD_STOPPED_REPLY if ending == "password"
                            else routes.reply_keeping.SIGNED_OUT_STOPPED_REPLY}


@pytest.mark.parametrize("held_check", ["_require_connection_up", "_what_may_leave"])
@pytest.mark.parametrize("saved_chat", [True, False])
def test_a_sign_in_that_ends_during_the_checks_gets_no_reply(app, held_replies, monkeypatch, held_check, saved_chat):
    in_checks, leave_checks = threading.Event(), threading.Event()
    real_check = getattr(routes, held_check)

    async def slow_check(*args):
        in_checks.set()
        while not leave_checks.is_set():
            await asyncio.sleep(0.02)
        return await real_check(*args)

    monkeypatch.setattr(routes, held_check, slow_check)
    held_replies.set()
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id if saved_chat else "", question, "turn-a", answer)
        assert in_checks.wait(WAIT_SECONDS)
        sam.post("/api/auth/logout")
        leave_checks.set()
        asking.join(WAIT_SECONDS)
    assert answer["response"].status_code == 401
    assert "first part" not in answer["response"].text
    assert not routes.reply_runs._runs


def test_a_follower_is_told_the_reply_was_stopped_from_another_tab(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        running = wait_for(lambda: running_reply(sam, session_id))
        assert sam.post(f"/api/chat/replies/{running['id']}/stop").json() == {"stopped": True}
        assert sam.post(f"/api/chat/replies/{running['id']}/stop").json() == {"stopped": False}
        asking.join(WAIT_SECONDS)
    assert {"stopped": True} in events(answer["response"].text)
    assert {"done": True} not in events(answer["response"].text)
    assert marks().get(session_id) is None


def test_a_restarted_server_marks_the_reply_cut_short_and_never_finished(app, held_replies, monkeypatch):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        assert wait_for(lambda: running_reply(sam, session_id))
        before_restart = routes.reply_runs
        monkeypatch.setattr(routes, "reply_runs", routes.ReplyRuns())
        first = sam.get(f"/api/chat/sessions/{session_id}").json()
        second = sam.get(f"/api/chat/sessions/{session_id}").json()
        monkeypatch.setattr(routes, "reply_runs", before_restart)
        sam.post("/api/chat/turns/turn-a/stop")
        asking.join(WAIT_SECONDS)
    assert first["running_reply"] is None
    assert [message["role"] for message in first["messages"]] == ["user", "assistant"]
    assert first["messages"][1]["cutShort"] is True
    assert first["messages"][1]["content"] == routes.reply_keeping.CUT_SHORT_NOTE
    assert second["messages"] == first["messages"]


def test_a_reply_cancelled_by_shutdown_keeps_its_mark_and_saves_nothing(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        answer = {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", answer)
        running = wait_for(lambda: running_reply(sam, session_id))
        run = routes.reply_runs.get(account_id(), running["id"])
        run.task.get_loop().call_soon_threadsafe(run.task.cancel)
        asking.join(WAIT_SECONDS)
    streamed = events(answer["response"].text)
    assert {"done": True} not in streamed and {"stopped": True} not in streamed
    assert marks().get(session_id)["run_id"] == running["id"]
    assert [message["role"] for message in saved_messages(account_id(), session_id)] == ["user"]


def test_a_stale_tab_cannot_rewrite_the_chat_while_a_reply_is_being_written(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        assert wait_for(lambda: running_reply(sam, session_id))
        other_tab = [{"role": "user", "content": "something else"}]
        refused = sam.put(f"/api/chat/sessions/{session_id}", json={"messages": other_tab})
        renamed = sam.put(f"/api/chat/sessions/{session_id}", json={"title": "still mine"})
        with_partial = question + [{"role": "assistant", "content": "first part"}]
        stopping_tab = sam.put(f"/api/chat/sessions/{session_id}", json={"messages": with_partial})
        held_replies.set()
        asking.join(WAIT_SECONDS)
    assert (refused.status_code, renamed.status_code, stopping_tab.status_code) == (409, 200, 200)
    assert saved_messages(account_id(), session_id) == with_partial


def test_the_chat_can_be_changed_as_soon_as_its_reply_is_told_to_stop(app, held_replies):
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        stopping = SimpleNamespace(stopped=True, closed_because="", reply_index=1)
        original = routes.reply_runs.running_for_session
        routes.reply_runs.running_for_session = lambda user_id, chat: stopping
        try:
            moved_on = question + [{"role": "assistant", "content": "part"}, {"role": "user", "content": "next"}]
            saved = sam.put(f"/api/chat/sessions/{session_id}", json={"messages": moved_on})
        finally:
            routes.reply_runs.running_for_session = original
    assert saved.status_code == 200


def test_a_second_request_during_the_checks_of_the_first_starts_no_reply(app, held_replies, monkeypatch):
    in_checks, leave_checks = hold_the_checks(monkeypatch)
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        first, second = {}, {}
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", first)
        assert in_checks.wait(WAIT_SECONDS)
        ask_in_thread(sam, endpoint, session_id, question, "turn-b", second).join(WAIT_SECONDS)
        leave_checks.set()
        held_replies.set()
        asking.join(WAIT_SECONDS)
    assert (first["response"].status_code, second["response"].status_code) == (200, 409)
    assert len(saved_messages(account_id(), session_id)) == 2


@pytest.mark.parametrize("saved_chat", [True, False])
def test_a_tab_closed_during_slow_checks_only_cancels_a_chat_that_cannot_keep_it(saved_chat):
    async def scenario():
        finished = asyncio.Event()

        async def answering():
            await asyncio.sleep(0.05)
            finished.set()

        task = asyncio.ensure_future(answering())
        beats = routes._heartbeats_until(task, keeps_going=saved_chat)
        assert await beats.__anext__() == routes.HEARTBEAT_LINE
        await beats.aclose()
        await asyncio.wait({task}, timeout=WAIT_SECONDS)
        return finished.is_set()

    assert asyncio.run(scenario()) is saved_chat


OTHER_PROCESS = """
import sys
sys.path.insert(0, sys.argv[1])
import reply_keeping
print(reply_keeping.this_process(sys.argv[2]), flush=True)
sys.stdin.readline()
"""


@pytest.fixture
def other_process(tmp_path):
    started = subprocess.Popen([sys.executable, "-c", OTHER_PROCESS, os.path.dirname(routes.__file__), str(tmp_path)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    yield SimpleNamespace(id=started.stdout.readline().strip(), popen=started)
    started.kill()
    started.communicate()


def test_a_second_server_process_never_cuts_short_a_reply_the_first_is_writing(app, held_replies, other_process):
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        marks().open(session_id, "run-1", 1, other_process.id)
        while_alive = sam.get(f"/api/chat/sessions/{session_id}").json()
        other_process.popen.kill()
        other_process.popen.wait()
        assert wait_for(lambda: len(sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]) == 2)
        cut_short = sam.get(f"/api/chat/sessions/{session_id}").json()
    assert (while_alive["messages"], while_alive["reply_expected"]) == (question, True)
    assert cut_short["messages"][1]["cutShort"] is True and cut_short["reply_expected"] is False
    assert marks().get(session_id) is None


def test_a_reply_that_finishes_after_all_replaces_the_cut_short_note(app, held_replies, monkeypatch):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        assert wait_for(lambda: running_reply(sam, session_id))
        writing = routes.reply_runs
        monkeypatch.setattr(routes, "reply_runs", routes.ReplyRuns())
        assert sam.get(f"/api/chat/sessions/{session_id}").json()["messages"][1]["cutShort"] is True
        monkeypatch.setattr(routes, "reply_runs", writing)
        held_replies.set()
        asking.join(WAIT_SECONDS)
    saved = saved_messages(account_id(), session_id)
    assert [message["content"] for message in saved] == ["tell me a story", "first part, second part"]
    assert "cutShort" not in saved[1]


def test_closing_a_mark_leaves_the_mark_of_a_later_reply(tmp_path):
    kept = routes.reply_keeping.ReplyMarks(str(tmp_path))
    kept.open("chat-1", "run-2", 3, "process-1")
    kept.close("chat-1", "run-1")
    assert kept.get("chat-1")["run_id"] == "run-2"
    kept.close("chat-1", "run-2")
    assert kept.get("chat-1") is None


def test_a_mark_can_be_read_while_marks_are_being_written(tmp_path):
    kept = routes.reply_keeping.ReplyMarks(str(tmp_path))
    kept.open("chat-1", "run-1", 1, "process-1")
    writing = threading.Thread(target=lambda: [kept.open("chat-2", f"run-{n}", 1, "process-1") for n in range(40)])
    writing.start()
    seen = set()
    while writing.is_alive():
        seen.add(kept.get("chat-1")["run_id"])
    writing.join(WAIT_SECONDS)
    assert seen == {"run-1"}
    assert kept.get("chat-2")["run_id"] == "run-39"


def test_settling_does_nothing_without_a_real_account(app):
    with rejoin.user_data.run_as(None):
        assert routes._settle_cut_short_reply("chat-1") is None


def test_a_longer_rewrite_is_refused_while_a_reply_is_being_written(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        assert wait_for(lambda: running_reply(sam, session_id))
        longer = question + [{"role": "assistant", "content": "mine"}, {"role": "user", "content": "next"}]
        refused = sam.put(f"/api/chat/sessions/{session_id}", json={"messages": longer})
        held_replies.set()
        asking.join(WAIT_SECONDS)
    assert refused.status_code == 409
    assert [message["content"] for message in saved_messages(account_id(), session_id)] == [
        "tell me a story", "first part, second part"]


def test_the_chat_can_be_changed_as_soon_as_its_reply_is_being_closed(app, held_replies, monkeypatch):
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        closing = SimpleNamespace(stopped=False, closed_because="signed out", reply_index=1)
        monkeypatch.setattr(routes.reply_runs, "running_for_session", lambda user_id, chat: closing)
        saved = sam.put(f"/api/chat/sessions/{session_id}", json={"messages": [{"role": "user", "content": "new"}]})
    assert saved.status_code == 200


def approval_context(**values):
    return builtin_tools.ToolContext(memory=None, documents=None, tasks=None, task_runs=None, email_accounts=None,
                                     api_keys=None, notes=None, events=asyncio.Queue(), **values)


def test_no_approval_is_asked_for_once_the_reply_is_stopped():
    async def scenario():
        ctx = approval_context(reply_stopped=True)
        return await asyncio.wait_for(builtin_tools.wait_for_approval(ctx, "run_shell", "echo hi", "this command"), 1), ctx

    result, ctx = asyncio.run(scenario())
    assert result == "error: the reply was stopped, so this command was not run"
    assert ctx.events.empty()


def test_an_approval_that_arrives_together_with_the_stop_runs_nothing():
    async def scenario():
        ctx = approval_context()
        waiting = asyncio.ensure_future(builtin_tools.wait_for_approval(ctx, "run_shell", "echo hi", "this command"))
        event = await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS)
        await asyncio.sleep(0)
        assert shell_tool.resolve(event["shell_pending"]["pending_id"], True, None) is True
        ctx.reply_stopped = True
        return await waiting

    assert asyncio.run(scenario()) == "error: the reply was stopped, so this command was not run"


@pytest.mark.parametrize("tool, is_cancelled", [("deep_research", True), ("search_web", False)])
def test_stopping_the_reply_stops_its_deep_research(monkeypatch, tool, is_cancelled):
    ended = []
    started, may_finish, has_ended = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def long_tool(call, ctx, servers):
        started.set()
        try:
            await may_finish.wait()
            ended.append("finished")
        except asyncio.CancelledError:
            ended.append("cancelled")
            raise
        finally:
            has_ended.set()

    monkeypatch.setattr(agent_loop, "_call_tool", long_tool)

    async def scenario():
        running = agent_loop._execute_tool({"name": tool, "arguments": {}}, approval_context())
        waiting = asyncio.ensure_future(running.__anext__())
        await asyncio.wait_for(started.wait(), WAIT_SECONDS)
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        for _ in range(3):
            await asyncio.sleep(0)
        may_finish.set()
        await asyncio.wait_for(has_ended.wait(), WAIT_SECONDS)

    asyncio.run(scenario())
    assert ended == ["cancelled" if is_cancelled else "finished"]


def test_an_approval_given_after_stop_runs_nothing(monkeypatch):
    ran = []

    async def approved_command(call, ctx, servers):
        refusal = await builtin_tools.wait_for_approval(ctx, "run_shell", "echo hi", "this command")
        if not refusal:
            ran.append(True)
        return refusal or "ran"

    monkeypatch.setattr(agent_loop, "_call_tool", approved_command)

    async def scenario():
        ctx = builtin_tools.ToolContext(memory=None, documents=None, tasks=None, task_runs=None, email_accounts=None,
                                        api_keys=None, notes=None, events=asyncio.Queue())
        running = agent_loop._execute_tool({"name": "run_shell", "arguments": {}}, ctx)
        _, asked = await running.__anext__()
        waiting = asyncio.ensure_future(running.__anext__())
        await asyncio.sleep(0.02)
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        late = shell_tool.resolve(asked["shell_pending"]["pending_id"], True, None)
        await asyncio.sleep(0.05)
        return late

    assert asyncio.run(scenario()) is False
    assert ran == []

def test_one_account_cannot_follow_or_stop_another_accounts_reply(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam, client_for(app) as kim:
        signed_in(sam, "sam@example.com")
        signed_in(kim, "kim@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        running = wait_for(lambda: running_reply(sam, session_id))
        assert kim.get(f"/api/chat/replies/{running['id']}/events").status_code == 404
        assert kim.post(f"/api/chat/replies/{running['id']}/stop").status_code == 404
        assert kim.delete(f"/api/chat/sessions/{session_id}").status_code == 404
        assert kim.delete("/api/chat/sessions?confirm=delete-all").status_code == 200
        assert running_reply(sam, session_id)["id"] == running["id"]
        held_replies.set()
        asking.join(WAIT_SECONDS)


def test_disabling_the_account_stops_a_reply_that_is_writing_nothing(app, held_replies, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking = ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        running = wait_for(lambda: running_reply(sam, session_id))
        sam_id = account_id()
        auth_routes.users.upsert("boss@example.com", "Boss", "admin",
                                 auth_routes.users.find_by_id(sam_id).password_hash)
        auth_routes.users.update(sam_id, disabled=True)
        ended = wait_for(lambda: routes.reply_runs.get(sam_id, running["id"]).finished)
        held_replies.set()
        asking.join(WAIT_SECONDS)
    assert ended
    assert [message["role"] for message in saved_messages(sam_id, session_id)] == ["user"]


def test_an_account_has_a_limit_on_replies_running_at_once(app, held_replies):
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        asking = []
        for number in range(routes.reply_runs.max_running):
            session_id, question = chat_with_question(sam)
            asking.append(ask_in_thread(sam, endpoint, session_id, question, f"turn-{number}", {}))
            assert wait_for(lambda: running_reply(sam, session_id))
        session_id, question = chat_with_question(sam)
        over = sam.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": MODEL, "messages": question,
                                                  "session_id": session_id, "reply_index": 1})
        with client_for(app) as kim:
            signed_in(kim, "kim@example.com")
            theirs, their_question = chat_with_question(kim)
            asking.append(ask_in_thread(kim, endpoint, theirs, their_question, "turn-kim", {}))
            assert wait_for(lambda: running_reply(kim, theirs))
            held_replies.set()
            for each in asking:
                each.join(WAIT_SECONDS)
    assert over.status_code == 429
    assert marks().get(session_id) is None
