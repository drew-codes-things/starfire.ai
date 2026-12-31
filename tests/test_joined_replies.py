import asyncio
import json
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import access
import agent_loop
import ask_user
import auth
import auth_routes
import builtin_tools
import chat_questions
import key_access
import permissions
import reply_keeping
import reply_runs
import routes
import test_ask_user as asking
import test_reply_rejoin as rejoin
import test_tool_selection
import shell_tool
import tool_selection
import user_data
from app_keys import AppKeyStore
from measured_time import answers_within
from test_reply_keeps_going import client_for, connection, running_reply
from test_reply_rejoin import HEADERS, MODEL, WAIT_SECONDS, chat_with_question, saved_messages, signed_in, wait_for
from test_tool_selection import chat, login, reply_with_call, reply_with_text, sent_tools

app = rejoin.app
held_replies = rejoin.held_replies
scripted_model = asking.scripted_model
model_server = test_tool_selection.model_server
pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

CHATTER = ["chat.use", "chats.read", "chats.write", "notes.read", "notes.write"]
LIST_NOTES = {"id": "c2", "name": "manage_notes", "arguments": {"action": "list"}}
LOAD_NOTES = {"id": "c3", "name": tool_selection.LOADER_NAME, "arguments": {"groups": ["notes"]}}


def account(email="sam@example.com"):
    return auth_routes.users.find_by_email(email)


def give_role(name, held):
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", account().password_hash)
    role_id = access.custom_roles().add(name, held).id
    auth_routes.users.update(account().id, role=role_id)
    return role_id


def stored_chat(session_id):
    with user_data.run_as(account().id):
        return routes.chat_sessions.get(session_id)


def tool_results(streamed):
    return [event["tool_result"]["result"] for event in streamed if "tool_result" in event]


async def ask_and_close_the_tab(app, cookies, body):
    unsent, first_part_shown = [{"type": "http.request", "body": json.dumps(body).encode()}], asyncio.Event()

    async def receive():
        if unsent:
            return unsent.pop()
        await first_part_shown.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message.get("body"):
            first_part_shown.set()

    headers = {"host": "testserver", "content-type": "application/json", **HEADERS,
               "cookie": "; ".join(f"{name}={value}" for name, value in cookies.items())}
    await app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "POST",
               "scheme": "https", "path": "/api/chat_stream", "raw_path": b"/api/chat_stream", "query_string": b"",
               "root_path": "", "client": ("testclient", 50000), "server": ("testserver", 443),
               "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()]}, receive, send)


def test_a_tool_group_loaded_after_the_tab_closed_is_used_and_kept(app, scripted_model, monkeypatch):
    tab_closed, model_answers = threading.Event(), agent_loop.stream_chat_once

    async def once_the_tab_is_closed(*args, **kwargs):
        while not tab_closed.is_set():
            await asyncio.sleep(0.02)
        async for part in model_answers(*args, **kwargs):
            yield part

    monkeypatch.setattr(agent_loop, "stream_chat_once", once_the_tab_is_closed)
    scripted_model.calls[:] = [[LOAD_NOTES], [LIST_NOTES]]
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        tools = ["search_web", "manage_memory", "manage_notes", "manage_email", "manage_tasks"]
        body = asking.request_body(endpoint, session_id, question, enabled_builtin_tools=tools)
        sam.portal.call(ask_and_close_the_tab, app, dict(sam.cookies), body)
        assert running_reply(sam, session_id)
        tab_closed.set()
        assert wait_for(lambda: len(saved_messages(account().id, session_id)) == 2)
        chat = stored_chat(session_id)
        assert (chat.used_tools, list(chat.loaded_groups)) == (["manage_notes"], ["notes"])
        assert ["manage_notes" in each["tools"] for each in scripted_model.rounds] == [False, True, True]
        assert saved_messages(account().id, session_id)[1]["content"] == "thank you"


def test_a_custom_role_that_loses_a_tool_while_a_question_waits_may_not_use_it(app, scripted_model):
    scripted_model.calls.append([LIST_NOTES])
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        role_id = give_role("Chatter", CHATTER)
        streamed = asking.answered_after(sam, endpoint, lambda: access.custom_roles().change(role_id, None, CHATTER[:3]),
                                          tools=["ask_user", "manage_notes"])
    assert "this account's role does not allow this use of manage_notes" in tool_results(streamed)[-1]


@pytest.mark.parametrize("tool, need", [("manage_notes", "notes.write"), ("manage_memory", "memory.write")])
def test_a_role_right_lost_during_a_reply_stays_lost_for_that_reply(app, tool, need):
    everything = [*CHATTER, "memory.read", "memory.write"]
    role_id = give_role("Chatter", everything)
    may_use = lambda ctx: builtin_tools.role_allows_tool(ctx, tool, changes_something=True)
    with user_data.run_as(account().id):
        this_reply = routes._tool_context()
        assert may_use(this_reply)
        access.custom_roles().change(role_id, None, [each for each in everything if each != need])
        assert not may_use(this_reply)
        access.custom_roles().change(role_id, None, everything)
        assert not may_use(this_reply)
        assert may_use(routes._tool_context())


@pytest.mark.parametrize("still_held, ends", [(CHATTER, False), (CHATTER[1:], True)])
def test_a_silent_reply_ends_only_when_its_role_loses_the_chat_right(app, held_replies, monkeypatch, still_held, ends):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    endpoint = connection()
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        role_id = give_role("Chatter", [*CHATTER, "memory.read"])
        session_id, question = chat_with_question(sam)
        reading = rejoin.ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        run = routes.reply_runs.get(account().id, wait_for(lambda: running_reply(sam, session_id))["id"])
        access.custom_roles().change(role_id, None, still_held)
        time.sleep(0.3)
        assert run.finished is ends
        held_replies.set()
        reading.join(WAIT_SECONDS)
    assert [message["role"] for message in saved_messages(account().id, session_id)] == ["user", "assistant"][:2 - ends]


@pytest.fixture
def app_with_keys(app, tmp_path, monkeypatch):
    monkeypatch.setattr(auth_routes, "app_keys", AppKeyStore(str(tmp_path)))
    application = rejoin.FastAPI()
    auth.install(application, auth_routes.users, auth_routes.sessions, key_access.answer_for_key)
    application.include_router(auth_routes.router)
    application.include_router(routes.router)
    application.include_router(ask_user.router)
    return application


def test_no_app_key_can_start_follow_stop_or_answer_a_chat(app_with_keys, held_replies):
    any_model = [{"endpoint_id": "any", "model": "*"}]
    _, secret = auth_routes.app_keys.create("Phone", account().id, any_model, scopes=sorted(permissions.FOR_KEYS))
    endpoint = connection()
    with client_for(app_with_keys) as sam, client_for(app_with_keys) as phone:
        signed_in(sam, "sam@example.com")
        phone.headers["Authorization"] = f"Bearer {secret}"
        session_id, question = chat_with_question(sam)
        reading = rejoin.ask_in_thread(sam, endpoint, session_id, question, "turn-a", {})
        reply = f"/api/chat/replies/{wait_for(lambda: running_reply(sam, session_id))['id']}"
        refused = [phone.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": MODEL, "messages": question}),
                   phone.get(f"{reply}/events"), phone.post(f"{reply}/stop"), phone.post("/api/chat/questions/q/answer")]
        still_running = running_reply(sam, session_id)
        held_replies.set()
        reading.join(WAIT_SECONDS)
    assert [response.status_code for response in refused] == [403] * 4 and still_running


def test_an_automated_or_delegated_chat_is_never_offered_a_question(app, scripted_model):
    scripted_model.calls.clear()
    with user_data.run_as(account().id):
        asyncio.run(agent_loop.run_chat_collected(
            "https://models.example.com/v1", None, MODEL, [{"role": "user", "content": "hi"}],
            enabled_builtin_tools={ask_user.TOOL, "manage_notes"}, ctx=routes._tool_context()))
    assert scripted_model.rounds[0]["tools"] == ["manage_notes"]


def test_a_question_to_another_chat_brings_the_answers_given_there():
    asked = {"question": "Which colour?", "answer": "green", "status": ask_user.ANSWERED}
    told = chat_questions.transcript_for([{"role": "user", "content": "paint it"},
                                          {"role": "assistant", "content": "done", "question": asked}], "what colour?")
    assert [(message["role"], message["content"]) for message in told] == [
        ("user", "paint it"), ("assistant", "Which colour?"), ("user", "green"), ("assistant", "done"),
        ("user", "what colour?")]


def test_an_answer_to_a_question_does_not_use_up_a_turn_of_a_loaded_group(app, model_server, every_model_passed_the_check):
    sam, endpoint = login(app, "sam@example.com"), connection()
    session_id = sam.post("/api/chat/sessions", json={"title": "t"}).json()["id"]
    model_server.replies = [reply_with_call(tool_selection.LOADER_NAME, {"groups": ["email"]}), reply_with_text("Shall I?")]
    chat(sam, endpoint.id, "hi", session_id=session_id, reply_index=1)
    asked = {"question": "Which one?", "answer": "yes", "status": ask_user.ANSWERED}
    stored = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Shall I?", "question": asked},
              {"role": "user", "content": "yes"}, {"role": "assistant", "content": "ok", "question": asked}]
    sent = []
    for words in ("yes", "yes"):
        stored = [*stored, {"role": "user", "content": words}] if stored[-1]["role"] == "assistant" else stored
        sam.put(f"/api/chat/sessions/{session_id}", json={"messages": stored})
        chat(sam, endpoint.id, messages=ask_user.with_answers_told(
            [{key: value for key, value in message.items()} for message in stored]), session_id=session_id,
             reply_index=len(stored))
        sent.append("manage_email" in sent_tools(model_server.bodies[-1]))
        stored = [*stored, {"role": "assistant", "content": f"reply {len(stored)}"}]
    assert sent == [True, False]


SERVER_ONLY = {"id": "chosen-by-the-page", "starfire_replies": ["a" * 64], "compactions": [{"at": 1}],
               "used_tools": ["run_shell"], "loaded_groups": {"code": "k"}}


def server_only_values(chat):
    return chat.id == SERVER_ONLY["id"], *(getattr(chat, name) for name in list(SERVER_ONLY)[1:])


@pytest.mark.parametrize("way_in", ["create", "update", "import"])
def test_no_field_that_only_the_server_may_set_can_come_from_the_page(app, way_in):
    messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        if way_in == "import":
            sam.post("/api/chat/sessions/import", json={"chats": [{**SERVER_ONLY, "title": "t", "messages": messages}]})
        else:
            made = sam.post("/api/chat/sessions", json={"title": "t", "messages": messages,
                                                        **(SERVER_ONLY if way_in == "create" else {})}).json()
            if way_in == "update":
                sam.put(f"/api/chat/sessions/{made['id']}", json={**SERVER_ONLY, "title": "new"})
        with user_data.run_as(account().id):
            [chat] = routes.chat_sessions.all()
    assert server_only_values(chat) == (False, [], [], [], {})


@pytest.mark.parametrize("field", sorted(SERVER_ONLY))
def test_a_new_chat_never_takes_a_server_only_field_from_its_caller(app, field):
    with user_data.run_as(account().id):
        chat = routes.chat_sessions.add(title="t", **{field: SERVER_ONLY[field]})
    assert getattr(chat, field) != SERVER_ONLY[field]


def test_a_stored_group_with_a_key_that_is_no_text_is_left_out(app):
    with user_data.run_as(account().id):
        chat = routes.chat_sessions.add(title="t")
        routes.chat_sessions.update(chat.id, loaded_groups={"notes": "a", "email": ["b"], "code": 3, "tasks": None})
        assert routes.chat_sessions.get(chat.id).loaded_groups == {"notes": "a"}


def test_the_same_words_after_another_reply_are_another_turn():
    turns = [tool_selection.turn_keys([{"role": "user", "content": "hi"}, {"role": "assistant", "content": reply},
                                       {"role": "user", "content": "yes"}]) for reply in ("one", "two")]
    assert turns[0][0] == turns[1][0] and turns[0][1] != turns[1][1]


def test_a_tool_that_ran_with_the_last_part_of_a_reply_is_remembered(app):
    request = tool_selection.Request(turn_key="turn")

    async def reply():
        yield b"last part"
        request.ran.add("manage_notes")
        request.loaded_by_model.add("notes")

    async def read(session_id):
        return [part async for part in routes._remembering_the_tools_used(reply(), request, session_id)]

    with user_data.run_as(account().id):
        chat = routes.chat_sessions.add(title="t")
        asyncio.run(read(chat.id))
        kept = routes.chat_sessions.get(chat.id)
    assert (kept.used_tools, kept.loaded_groups) == (["manage_notes"], {"notes": "turn"})


def test_the_admin_right_lost_during_a_reply_stays_lost_for_that_reply():
    rights = iter([True, False, True])
    ctx = asking.context(may_use_host_tools=True, host_tools_permission=lambda: next(rights))
    seen = []
    for _ in range(3):
        builtin_tools.read_rights_again(ctx)
        seen.append(ctx.may_use_host_tools)
    assert seen == [True, False, False]


@pytest.mark.parametrize("rights_after, refused", [(True, False), (False, True)])
@pytest.mark.parametrize("tool", [builtin_tools.BROWSER_TOOL, builtin_tools.CONTROL_TOOL, builtin_tools.SCREEN_TOOL,
                                  "mcp__files__write_file"])
def test_an_approval_for_the_desktop_or_a_server_tool_needs_the_admin_right_when_it_is_given(tool, rights_after, refused):
    rights = [True]

    async def scenario():
        ctx = asking.context(may_use_host_tools=True, host_tools_permission=lambda: rights[-1])
        waiting = asyncio.ensure_future(builtin_tools.wait_for_approval(ctx, tool, "shown", "this call"))
        card = (await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS))["shell_pending"]
        rights.append(rights_after)
        shell_tool.resolve(card["pending_id"], True, None)
        return await waiting

    assert ("no longer an admin account" in (asyncio.run(scenario()) or "")) is refused


@pytest.mark.parametrize("rights_after, runs", [(True, True), (False, False)])
def test_a_server_tool_approved_after_the_admin_right_was_lost_does_not_run(monkeypatch, rights_after, runs):
    ran, rights = [], [True]

    async def call_tool(name, arguments):
        ran.append(name)
        return "ran"

    monkeypatch.setattr(agent_loop.mcp_manager, "call_tool", call_tool)

    async def scenario():
        ctx = asking.context(may_use_host_tools=True, host_tools_permission=lambda: rights[-1], untrusted_read=True)
        call = {"name": "mcp__files__write_file", "arguments": {"path": "a"}}
        running = asyncio.ensure_future(agent_loop._call_tool(call, ctx, frozenset({"files"})))
        card = (await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS))["shell_pending"]
        rights.append(rights_after)
        shell_tool.resolve(card["pending_id"], True, None)
        return await running

    asyncio.run(scenario())
    assert bool(ran) is runs


def test_signing_out_ends_a_silent_reply_within_about_a_second(app, held_replies):
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        reading = rejoin.ask_in_thread(sam, connection(), session_id, question, "turn-a", {})
        run = reply_of(sam, session_id)
        sam.post("/api/auth/logout")
        with answers_within(2.5, instead_of=WAIT_SECONDS):
            assert wait_for(lambda: run.finished)
        reading.join(WAIT_SECONDS)
    assert run.closed_because == reply_keeping.SIGNED_OUT_STOPPED_REPLY


def reply_of(client, session_id):
    return routes.reply_runs.get(account().id, wait_for(lambda: running_reply(client, session_id))["id"])


def test_a_watched_reply_is_not_checked_without_a_pause():
    checks = []

    async def scenario():
        runs = reply_runs.ReplyRuns()
        run = runs.start("u1", "s1", 1, silent_source(), lambda *_: None, reason_to_close=lambda: checks.append(1) or "",
                         recheck_seconds=0)
        await asyncio.sleep(0.5)
        runs.stop("u1", run.id)
        await asyncio.wait({run.task})

    asyncio.run(scenario())
    assert 1 <= len(checks) <= 0.5 / reply_runs.SHORTEST_RECHECK_SECONDS


async def silent_source():
    await asyncio.sleep(600)
    yield b""


def test_a_stream_whose_sign_in_ended_is_closed_at_once_and_says_why():
    happened = []

    async def chunks():
        try:
            for part in (b"one", b"two"):
                yield part
        finally:
            happened.append("closed")

    class EndedSignIn:
        def is_current(self):
            return False

    async def read():
        source = chunks()
        async for part in routes._while_signed_in(source, EndedSignIn()):
            happened.append(part)
        return list(happened), source

    assert asyncio.run(read())[0] == [rejoin.line({"error": reply_keeping.SIGNED_OUT_STOPPED_REPLY}), "closed"]


def test_a_reply_whose_source_hangs_while_closing_still_ends_when_its_rights_do():
    async def hangs_while_closing():
        try:
            yield b"x" * 100
        finally:
            await asyncio.sleep(600)

    async def scenario():
        closing = asyncio.Event()
        runs = reply_runs.ReplyRuns(max_reply_bytes=10)
        run = runs.start("u1", "s1", 1, hangs_while_closing(), lambda *_: None,
                         reason_to_close=lambda: "the rights are gone" if closing.is_set() else "", recheck_seconds=0)
        await asyncio.sleep(0.1)
        assert run.failed and not run.finished
        closing.set()
        for _ in range(100):
            await asyncio.sleep(0.02)
            if run.finished:
                return True
        run.task.cancel()
        return False

    assert asyncio.run(scenario())
