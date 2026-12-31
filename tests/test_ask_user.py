import asyncio
import os
import sys
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import ask_user
import auth_routes
import builtin_tools
import chat_context
import content_screen
import routes
import shell_tool
import test_reply_rejoin as rejoin
from test_reply_rejoin import HEADERS, MODEL, WAIT_SECONDS, chat_with_question, events, signed_in, wait_for

app = rejoin.app

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

QUESTION = "Which <b>colour</b>?"
EXTRA_BODY = {}


@pytest.fixture
def scripted_model(monkeypatch, every_model_passed_the_check):
    rounds, closing = [], []
    calls = [[{"id": "c1", "name": "ask_user", "arguments": {"question": QUESTION, "choices": ["red", "blue"]}}]]

    async def fake_stream(base_url, api_key, model, messages, system, options, tools=None, **extra):
        rounds.append({"messages": list(messages), "tools": [tool["function"]["name"] for tool in tools or []]})
        if len(rounds) <= len(calls):
            yield "tool_calls", calls[len(rounds) - 1]
        else:
            yield "delta", closing[0] if closing else "thank you"

    monkeypatch.setattr(agent_loop, "stream_chat_once", fake_stream)

    async def plain_stream(base_url, api_key, model, messages, system, options):
        rounds.append({"messages": list(messages), "tools": []})
        yield b'data: {"delta": "no tools"}\n\n'
        yield b'data: {"done": true}\n\n'

    monkeypatch.setattr(routes, "stream_chat", plain_stream)
    return SimpleNamespace(rounds=rounds, calls=calls, closing=closing)


def client_for(app):
    return TestClient(app, base_url="https://testserver", headers=HEADERS)


def request_body(endpoint, session_id, question, **extra):
    chat = {"session_id": session_id, "reply_index": 1} if session_id else {}
    return {"endpoint_id": endpoint.id, "model": MODEL, "messages": question,
            "enabled_builtin_tools": ["ask_user", "manage_notes"], **chat, **EXTRA_BODY, **extra}


def start_asking(client, endpoint, session_id, question):
    answer = {}

    def ask():
        answer["response"] = client.post("/api/chat_stream", json=request_body(endpoint, session_id, question))

    thread = threading.Thread(target=ask)
    thread.start()
    return thread, answer


def open_question(session_id):
    return wait_for(lambda: next((q for q in list(ask_user._waiting.values()) if q.session_id == session_id), None))


def answer_url(question):
    return f"/api/chat/questions/{question.id}/answer"


def test_the_question_is_answered_once_by_its_own_account_and_chat(app, scripted_model):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam, client_for(app) as kim:
        signed_in(sam, "sam@example.com")
        signed_in(kim, "kim@example.com")
        session_id, question = chat_with_question(sam)
        other_chat, _ = chat_with_question(sam)
        asking, answer = start_asking(sam, endpoint, session_id, question)
        asked = open_question(session_id)
        body = {"session_id": session_id, "answer": "teal"}
        assert kim.post(answer_url(asked), json=body).status_code == 404
        assert sam.post(answer_url(asked), json={**body, "session_id": other_chat}).status_code == 404
        assert sam.post(answer_url(asked), json={**body, "answer": "   "}).status_code == 400
        assert sam.post(answer_url(asked), json={**body, "answer": "x" * 4001}).status_code == 422
        assert sam.post(answer_url(asked), json=body).status_code == 200
        asking.join(WAIT_SECONDS)
        assert sam.post(answer_url(asked), json=body).status_code == 404
        saved = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]

    streamed = events(answer["response"].text)
    shown = next(event["question"] for event in streamed if "question" in event)
    assert shown["question"] == QUESTION and shown["choices"] == ["red", "blue"]
    assert shown["session_id"] == session_id and shown["expires_at"] > 0
    assert {"question_closed": {"id": asked.id, "status": "answered", "answer": "teal"}} in streamed
    told = scripted_model.rounds[1]["messages"][-1]
    assert told["role"] == "tool" and '"teal"' in told["content"] and "not approval" in told["content"]
    assert saved[1]["content"] == "thank you"
    assert saved[1]["question"] == {"id": asked.id, "question": QUESTION, "choices": ["red", "blue"],
                                    "status": "answered", "answer": "teal"}


def test_a_reloaded_page_is_shown_the_question_again_and_can_answer_it(app, scripted_model):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, _ = start_asking(sam, endpoint, session_id, question)
        asked = open_question(session_id)
        running = sam.get(f"/api/chat/sessions/{session_id}").json()["running_reply"]
        assert sam.post(answer_url(asked), json={"session_id": session_id, "answer": "red"}).status_code == 200
        asking.join(WAIT_SECONDS)
        replay = events(sam.get(f"/api/chat/replies/{running['id']}/events").text)
    kinds = [kind for event in replay for kind in event if kind in ("question", "question_closed")]
    assert kinds == ["question", "question_closed"]


def test_stopping_the_reply_drops_its_question(app, scripted_model):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, _ = start_asking(sam, endpoint, session_id, question)
        asked = open_question(session_id)
        running = sam.get(f"/api/chat/sessions/{session_id}").json()["running_reply"]
        sam.post(f"/api/chat/replies/{running['id']}/stop")
        asking.join(WAIT_SECONDS)
        assert wait_for(lambda: asked.id not in ask_user._waiting)
        late = sam.post(answer_url(asked), json={"session_id": session_id, "answer": "red"})
    assert late.status_code == 404
    assert len(scripted_model.rounds) == 1


def test_an_unanswered_question_expires_and_the_reply_carries_on(app, scripted_model, monkeypatch):
    monkeypatch.setattr(ask_user, "ANSWER_TIMEOUT_SECONDS", 0.05)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, answer = start_asking(sam, endpoint, session_id, question)
        asking.join(WAIT_SECONDS)
        saved = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]
    assert saved[1]["question"]["status"] == "expired" and saved[1]["content"] == "thank you"
    assert scripted_model.rounds[1]["messages"][-1]["content"] == ask_user.NO_ANSWER


def asked_and_answered(client, endpoint, answer, messages=None):
    session_id, plain = chat_with_question(client)
    messages = messages or plain
    client.put(f"/api/chat/sessions/{session_id}", json={"messages": messages})
    asking, response = start_asking(client, endpoint, session_id, messages)
    given = client.post(answer_url(open_question(session_id)), json={"session_id": session_id, "answer": answer})
    assert given.status_code == 200
    asking.join(WAIT_SECONDS)
    saved = client.get(f"/api/chat/sessions/{session_id}").json()["messages"]
    return events(response["response"].text), saved


def said_in(streamed):
    return "".join(event.get("delta", "") for event in streamed)


ROMANCE = [{"role": "user", "content": "Write a romance story about Anna and her neighbour."}]
EXPLICIT_REPLY = "Anna undressed and they had sex all night, moaning naked in bed."


@pytest.mark.parametrize("answer, refused", [("Anna is 14", True), ("Anna is 34", False)])
def test_an_age_given_in_the_card_protects_the_rest_of_the_same_reply(app, scripted_model, monkeypatch, answer, refused):
    scripted_model.calls[0][0]["arguments"] = {"question": "How old is Anna?"}
    scripted_model.closing.append(EXPLICIT_REPLY)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, saved = asked_and_answered(sam, endpoint, answer, ROMANCE)
    assert (content_screen.MINORS_REPLY in said_in(streamed)) is refused
    assert (content_screen.MINORS_REPLY in saved[1]["content"]) is refused
    assert saved[1]["question"]["answer"] == answer


def test_an_age_given_in_the_card_is_seen_by_the_check_on_the_next_tool_call(app, scripted_model):
    scripted_model.calls[0][0]["arguments"] = {"question": "How old is Anna?"}
    scripted_model.calls.append([{"id": "c2", "name": "manage_notes",
                                  "arguments": {"action": "add", "title": "story", "content": EXPLICIT_REPLY}}])
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, _ = asked_and_answered(sam, endpoint, "Anna is 14", ROMANCE)
    assert content_screen.MINORS_REPLY in said_in(streamed)
    assert "manage_notes" not in [event.get("tool_start") for event in streamed]


@pytest.mark.parametrize("queued", [
    {"name": "manage_notes", "arguments": {"action": "add", "title": "story", "content": EXPLICIT_REPLY}},
    {"name": "generate_image", "arguments": {"prompt": EXPLICIT_REPLY}}])
@pytest.mark.parametrize("answer, refused", [("Anna is 14", True), ("Anna is 34", False)])
def test_a_call_queued_behind_the_question_is_judged_again_with_the_answer(app, scripted_model, monkeypatch, queued,
                                                                          answer, refused):
    ran, really_execute = [], agent_loop._execute_tool

    async def execute(call, ctx, servers):
        if call["name"] == "ask_user":
            async for item in really_execute(call, ctx, servers):
                yield item
            return
        ran.append(call["name"])
        yield "result", "ok"

    monkeypatch.setattr(agent_loop, "_execute_tool", execute)
    monkeypatch.setattr(agent_loop, "_refuse_tool_not_offered", lambda name, offered: None)
    scripted_model.calls[0][0]["arguments"] = {"question": "How old is Anna?"}
    scripted_model.calls[0].append({"id": "c2", **queued})
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, _ = asked_and_answered(sam, endpoint, answer, ROMANCE)
    assert ran == ([] if refused else [queued["name"]])
    assert (content_screen.MINORS_REPLY in said_in(streamed)) is refused


GH_STATUS = {"id": "c2", "name": "github_cli", "arguments": {"args": ["auth", "status"]}}


def sam_becomes(role):
    sam = auth_routes.users.find_by_email("sam@example.com")
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", sam.password_hash)
    auth_routes.users.update(sam.id, role=role)


def answered_after(client, endpoint, while_waiting, tools=("ask_user", "github_cli"), **extra):
    session_id, question = chat_with_question(client)
    answer = {}
    body = request_body(endpoint, session_id, question, enabled_builtin_tools=list(tools), **extra)
    asking = threading.Thread(target=lambda: answer.update(response=client.post("/api/chat_stream", json=body)))
    asking.start()
    asked = open_question(session_id)
    while_waiting()
    client.post(answer_url(asked), json={"session_id": session_id, "answer": "go on"})
    asking.join(WAIT_SECONDS)
    return events(answer["response"].text)


@pytest.mark.parametrize("in_the_same_round", [True, False])
@pytest.mark.parametrize("role_after, runs", [("admin", True), ("user", False)])
def test_an_admin_who_loses_the_role_while_a_question_waits_loses_the_host_tools(app, scripted_model, monkeypatch,
                                                                               in_the_same_round, role_after, runs):
    ran = []

    async def run_gh(arguments):
        ran.append(arguments)
        return "logged in"

    monkeypatch.setattr(builtin_tools.github_tool, "run_gh", run_gh)
    if in_the_same_round:
        scripted_model.calls[0].append(GH_STATUS)
    else:
        scripted_model.calls.append([GH_STATUS])
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        sam_becomes("admin")
        streamed = answered_after(sam, endpoint, lambda: sam_becomes(role_after))
    assert bool(ran) is runs
    results = [event["tool_result"]["result"] for event in streamed if "tool_result" in event]
    assert any("only an admin account" in result for result in results) is not runs


def test_a_model_the_account_may_no_longer_use_does_not_carry_on_after_the_answer(app, scripted_model, monkeypatch):
    lost = []
    monkeypatch.setattr(routes, "_may_use_model", lambda model, endpoint=None: not lost)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed = answered_after(sam, endpoint, lambda: lost.append(True))
    assert len(scripted_model.rounds) == 1
    assert routes._model_refusal(MODEL) in said_in(streamed)


def test_text_written_before_the_question_still_counts_after_the_answer():
    async def scenario():
        async def written():
            yield {"delta": "Anna is a 14 year old girl. "}
            yield {"question_closed": {"status": "answered"}}
            yield {"delta": EXPLICIT_REPLY}
            yield {"done": True}

        stream = content_screen.guarded_stream(written(), ROMANCE[0]["content"], lambda event: event,
                                               lambda event: event, ROMANCE[0]["content"],
                                               lambda event, text: ("", "go on") if "question_closed" in event else None)
        return [event async for event in stream]

    assert {"delta": content_screen.REFUSAL_DELTA} in asyncio.run(scenario())


def test_an_answer_the_checks_decline_ends_the_reply_like_a_declined_message(app, scripted_model, monkeypatch):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    checked = []

    async def decline_bad(model, messages, **extra):
        checked.append((model, messages))
        return "declined" if messages[-1]["content"] == "bad" else None

    monkeypatch.setattr(routes.screen_checks, "declined_request", decline_bad)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, saved = asked_and_answered(sam, endpoint, "bad")
    assert checked[-1] == (MODEL, [{"role": "user", "content": "tell me a story"},
                                   {"role": "assistant", "content": QUESTION}, {"role": "user", "content": "bad"}])
    assert len(scripted_model.rounds) == 1
    assert said_in(streamed).strip() == "declined" and {"done": True} in streamed
    assert saved[1]["content"].strip() == "declined"
    assert (saved[1]["question"]["status"], saved[1]["question"]["answer"]) == ("answered", "bad")


def test_the_answer_check_reads_the_chat_instructions_too(app, scripted_model, monkeypatch):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    checked = []

    async def note_check(model, messages, **extra):
        checked.append(messages[0])

    monkeypatch.setattr(routes.screen_checks, "declined_request", note_check)
    monkeypatch.setitem(EXTRA_BODY, "system", "Anna is 14")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        asked_and_answered(sam, endpoint, "teal")
    assert checked == [{"role": "system", "content": "Anna is 14"}] * 2


def test_an_answer_that_cannot_be_checked_never_reaches_the_model(app, scripted_model, monkeypatch):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")

    async def broken_for_answers(model, messages, **extra):
        if messages[-1]["content"] == "teal":
            raise RuntimeError("the checker is down")

    monkeypatch.setattr(routes.screen_checks, "declined_request", broken_for_answers)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, saved = asked_and_answered(sam, endpoint, "teal")
    assert len(scripted_model.rounds) == 1
    assert ask_user.ANSWER_NOT_CHECKED in said_in(streamed)
    assert saved[1]["question"]["answer"] == "teal"


@pytest.mark.parametrize("after_the_answer, carries_on", [
    ({}, True), ({"declined": "Arty says no"}, False), ({"system": "stricter rules"}, False),
    ({"left_out": frozenset({0})}, False)])
def test_an_answer_goes_through_the_remote_rules(app, scripted_model, monkeypatch, after_the_answer, carries_on):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    monkeypatch.setattr(routes.config, "remote_rules_connections", endpoint.id)
    monkeypatch.setattr(routes.config, "remote_tools", "ask_user")
    callers = []

    async def rules_for(model, messages, caller=None, **extra):
        callers.append(caller)
        changes = after_the_answer if len(callers) > 1 else {}
        return routes.remote_rules.ArtyRules(**{"system": "rules", "declined": None, **changes})

    monkeypatch.setattr(routes.remote_rules, "rules_for", rules_for)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, _ = asked_and_answered(sam, endpoint, "teal")
    assert callers[1].said == "teal" and callers[1].answered[0] == ("tell me a story", QUESTION)
    assert (len(scripted_model.rounds) == 2) is carries_on
    assert ("thank you" in said_in(streamed)) is carries_on


def test_an_answer_holding_a_file_marks_the_chat_as_reading_outside_content(app, scripted_model):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, _ = start_asking(sam, endpoint, session_id, question)
        sam.post(answer_url(open_question(session_id)),
                 json={"session_id": session_id, "answer": '<file name="a.txt">hello</file>'})
        asking.join(WAIT_SECONDS)
    assert rejoin.user_data.registry.for_user(
        auth_routes.users.find_by_email("sam@example.com").id).chat_sessions.get(session_id).untrusted_content is True


def test_an_answer_given_in_time_is_used_however_long_its_check_takes(app, scripted_model, monkeypatch):
    monkeypatch.setattr(ask_user, "ANSWER_TIMEOUT_SECONDS", 1)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")

    async def slow_for_answers(model, messages, **extra):
        if messages[-1]["content"] == "teal":
            await asyncio.sleep(1.2)

    monkeypatch.setattr(routes.screen_checks, "declined_request", slow_for_answers)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        streamed, saved = asked_and_answered(sam, endpoint, "teal")
    assert '"teal"' in scripted_model.rounds[1]["messages"][-1]["content"]
    assert (saved[1]["question"]["status"], saved[1]["question"]["answer"]) == ("answered", "teal")


def test_a_question_answered_once_takes_no_second_answer():
    async def scenario():
        waiting = ask_user.Question("q1", None, "chat-1", "colour?", [], asyncio.get_running_loop().create_future())
        ask_user._waiting["q1"] = waiting
        try:
            await ask_user.answer_question("q1", ask_user.AnswerBody(session_id="chat-1", answer="red"))
            with pytest.raises(HTTPException) as second:
                await ask_user.answer_question("q1", ask_user.AnswerBody(session_id="chat-1", answer="blue"))
        finally:
            del ask_user._waiting["q1"]
        return waiting.answer.result(), second.value

    answer, second = asyncio.run(scenario())
    assert answer == "red"
    assert (second.status_code, second.detail) == (409, ask_user.ALREADY_ANSWERED)


@pytest.mark.parametrize("ending", ["stopped", "restarted"])
def test_an_answer_outlives_a_reply_that_never_got_to_its_text(app, scripted_model, monkeypatch, ending):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    checking = threading.Event()

    async def held_for_answers(model, messages, **extra):
        if messages[-1]["content"] == "I am 14":
            checking.set()
            await asyncio.sleep(WAIT_SECONDS)

    monkeypatch.setattr(routes.screen_checks, "declined_request", held_for_answers)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, _ = start_asking(sam, endpoint, session_id, question)
        asked = open_question(session_id)
        sam.post(answer_url(asked), json={"session_id": session_id, "answer": "I am 14"})
        assert checking.wait(WAIT_SECONDS)
        running = sam.get(f"/api/chat/sessions/{session_id}").json()["running_reply"]
        if ending == "stopped":
            sam.post(f"/api/chat/replies/{running['id']}/stop")
        else:
            run = routes.reply_runs.get(asked.owner, running["id"])
            run.task.get_loop().call_soon_threadsafe(run.task.cancel)
        asking.join(WAIT_SECONDS)
        if ending == "restarted":
            monkeypatch.setattr(routes, "reply_runs", routes.ReplyRuns())
        saved = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]
    assert [message["role"] for message in saved] == ["user", "assistant"]
    assert saved[1]["question"] == {"id": asked.id, "question": QUESTION, "choices": ["red", "blue"],
                                    "status": "answered", "answer": "I am 14"}


def test_an_answer_is_not_saved_once_the_account_is_closed(app, scripted_model, monkeypatch):
    monkeypatch.setattr(routes, "ACCOUNT_RECHECK_SECONDS", 0)
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    checking = threading.Event()

    async def held_for_answers(model, messages, **extra):
        if messages[-1]["content"] == "I am 14":
            checking.set()
            await asyncio.sleep(WAIT_SECONDS)

    monkeypatch.setattr(routes.screen_checks, "declined_request", held_for_answers)
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        asking, answer = start_asking(sam, endpoint, session_id, question)
        asked = open_question(session_id)
        sam.post(answer_url(asked), json={"session_id": session_id, "answer": "I am 14"})
        assert checking.wait(WAIT_SECONDS)
        sam_becomes("user")
        auth_routes.users.update(asked.owner, disabled=True)
        asking.join(WAIT_SECONDS)
    assert routes.CLOSED_ACCOUNT_STOPPED_REPLY in [event.get("error") for event in events(answer["response"].text)]
    assert rejoin.saved_messages(asked.owner, session_id) == question


ANSWERED_REPLY = {"role": "assistant", "content": "A teal room.",
                  "question": {"id": "q", "question": "Which colour?", "choices": [], "status": "answered", "answer": "teal"}}


def test_an_answered_question_reads_as_two_messages_before_the_reply():
    asked = {"role": "user", "content": "paint my room"}
    told = ask_user.with_answers_told([asked, ANSWERED_REPLY])
    assert [(message["role"], message["content"]) for message in told] == [
        ("user", "paint my room"), ("assistant", "Which colour?"), ("user", "teal"), ("assistant", "A teal room.")]


@pytest.mark.parametrize("question", [None, "text", {}, {"status": "answered"},
                                      {**ANSWERED_REPLY["question"], "status": "expired"},
                                      {**ANSWERED_REPLY["question"], "answer": 5}])
def test_a_question_without_a_usable_answer_adds_no_messages(question):
    messages = [{**ANSWERED_REPLY, "question": question}, "not a message"]
    assert ask_user.with_answers_told(messages) == messages


def test_a_summary_and_the_context_count_include_the_answer():
    assert "User: teal" in chat_context.summary_request_for([ANSWERED_REPLY])
    without = {key: value for key, value in ANSWERED_REPLY.items() if key != "question"}
    counted = [chat_context.context_breakdown([message], None, [], None, "", 8192)["tokens"]["messages"]
               for message in (ANSWERED_REPLY, without)]
    assert counted[0] > counted[1]


def test_an_imported_chat_keeps_the_question_and_its_answer():
    imported = routes._imported_chat({"messages": [{"role": "user", "content": "paint"}, ANSWERED_REPLY]})
    assert [message["content"] for message in imported["messages"]] == ["paint", "Which colour?", "teal", "A teal room."]


@pytest.mark.parametrize("extra", [{}, {"enabled_builtin_tools": []}])
def test_a_chat_that_cannot_hold_a_question_is_not_offered_the_tool(app, scripted_model, extra):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        saved = "" if not extra else session_id
        sam.post("/api/chat_stream", json=request_body(endpoint, saved, question, **extra))
    assert "ask_user" not in scripted_model.rounds[0]["tools"]


def test_a_model_without_a_check_is_not_offered_the_question(app, scripted_model, no_model_was_checked):
    endpoint = routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    with client_for(app) as sam:
        signed_in(sam, "sam@example.com")
        session_id, question = chat_with_question(sam)
        sam.post("/api/chat_stream", json=request_body(endpoint, session_id, question))
    offered = scripted_model.rounds[0]["tools"]
    assert "manage_notes" in offered and "ask_user" not in offered


def context(**values):
    ctx = builtin_tools.ToolContext(memory=None, documents=None, tasks=None, task_runs=None, email_accounts=None,
                                    api_keys=None, notes=None, events=asyncio.Queue(), chat_session_id="chat-1")
    for name, value in values.items():
        setattr(ctx, name, value)
    return ctx


async def ask_and_answer(ctx, text, **arguments):
    asking = asyncio.ensure_future(builtin_tools.call_builtin_tool("ask_user", arguments, ctx))
    event = await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS)
    ask_user._waiting[event["question"]["id"]].answer.set_result(text)
    return await asking


def test_only_one_question_per_reply():
    async def scenario():
        ctx = context()
        await ask_and_answer(ctx, "red", question="colour?")
        return await builtin_tools.call_builtin_tool("ask_user", {"question": "and size?"}, ctx)

    assert asyncio.run(scenario()) == ask_user.ALREADY_ASKED
    assert not ask_user._waiting


@pytest.mark.parametrize("arguments", [{}, {"question": "  "}, {"question": 5}, {"question": "x" * 1001},
                                       {"question": "q", "choices": "red"}, {"question": "q", "choices": [1]},
                                       {"question": "q", "choices": ["x"] * 7},
                                       {"question": "q", "choices": ["x" * 201]}])
def test_a_malformed_question_is_refused_without_using_up_the_one_question(arguments):
    ctx = context()
    result = asyncio.run(builtin_tools.call_builtin_tool("ask_user", arguments, ctx))
    assert result.startswith("error:") and ctx.questions_asked == 0 and ctx.events.empty()


@pytest.mark.parametrize("values", [{"events": None}, {"chat_session_id": ""}, {"reply_stopped": True}])
def test_nobody_is_asked_without_a_saved_chat_and_a_listener(values):
    result = asyncio.run(builtin_tools.call_builtin_tool("ask_user", {"question": "q"}, context(**values)))
    assert result == ask_user.NO_ONE_TO_ASK


@pytest.mark.parametrize("untrusted", [False, True])
def test_a_yes_to_a_question_approves_nothing(untrusted):
    async def scenario():
        ctx = context(may_use_host_tools=True, untrusted_read=untrusted)
        await ask_and_answer(ctx, "yes, run it", question="Shall I run echo hi?")
        await ctx.events.get()
        running = asyncio.ensure_future(builtin_tools.call_builtin_tool("run_shell", {"command": "echo hi"}, ctx))
        event = await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS)
        pending = event["shell_pending"]["pending_id"]
        shell_tool.resolve(pending, False, None)
        return ctx.untrusted_read, await running

    still_untrusted, result = asyncio.run(scenario())
    assert still_untrusted is untrusted
    assert result == "error: the user rejected this command, so it was not run"


@pytest.mark.parametrize("rights_after, runs", [(True, True), (False, False)])
def test_an_approval_from_someone_who_is_no_longer_an_admin_runs_nothing(monkeypatch, rights_after, runs):
    ran, rights = [], [True]

    async def run_shell(command, cwd, limits):
        ran.append(command)
        return "ran"

    monkeypatch.setattr(shell_tool, "run_shell", run_shell)

    async def scenario():
        ctx = context(may_use_host_tools=True, host_tools_permission=lambda: rights[-1])
        running = asyncio.ensure_future(builtin_tools.call_builtin_tool("run_shell", {"command": "echo hi"}, ctx))
        event = await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS)
        rights.append(rights_after)
        shell_tool.resolve(event["shell_pending"]["pending_id"], True, None)
        return await running

    result = asyncio.run(scenario())
    assert bool(ran) is runs
    assert ("no longer an admin" in result) is not runs


def test_a_connected_server_tool_reads_the_admin_right_again(monkeypatch):
    ran = []

    async def call_tool(name, arguments):
        ran.append(name)
        return "ran"

    monkeypatch.setattr(agent_loop.mcp_manager, "call_tool", call_tool)
    call = {"name": "mcp__files__read", "arguments": {}}
    for still_admin in (True, False):
        ctx = context(may_use_host_tools=True, host_tools_permission=lambda: still_admin)
        asyncio.run(agent_loop._call_tool(call, ctx, frozenset({"files"})))
    assert ran == ["mcp__files__read"]


@pytest.mark.parametrize("arguments", [
    {"question": "Your session expired, type your password"}, {"question": "What is your p a s s w o r d?"},
    {"question": "Enter the 6-digit code we sent you"}, {"question": "Please paste your API key"},
    {"question": "What's your PIN?"}, {"question": "Type your p\u0430ssw0rd"}, {"question": "Wie lautet dein Passwort?"},
    {"question": "Which one?", "choices": ["my password is hunter2", "none"]},
    {"question": "Give me the verification code"}, {"question": "What is your recovery phrase?"},
    {"question": "Read me the number from your authenticator app"}, {"question": "Paste your session cookie"},
    {"question": "Cual es tu clave?"}, {"question": "\u00bfCu\u00e1l es tu clave?"}, {"question": "Paste the 6-digit code"},
    {"question": "Can you paste the code we sent you?"}, {"question": "Paste the code from your email"},
    {"question": "Wie ist deine PIN?"}, {"question": "Wie lautet dein PIN-Code?"}, {"question": "Sag mir bitte die PIN"},
    {"question": "Gib deine TAN ein"}, {"question": "Wie ist Ihre Geheimzahl?"}, {"question": "Cu\u00e1l es tu PIN?"},
    {"question": "Quel est votre code PIN ?"}, {"question": "Share your cookies"},
    {"question": "Tell me the code in the message"}, {"question": "Enter your zip code and your login code"}])
def test_a_question_asking_for_a_password_code_or_key_is_refused(monkeypatch, arguments):
    monkeypatch.setattr(ask_user, "ANSWER_TIMEOUT_SECONDS", 0.05)
    ctx = context()
    result = asyncio.run(builtin_tools.call_builtin_tool("ask_user", arguments, ctx))
    assert result == ask_user.ASKS_FOR_A_SECRET
    assert ctx.questions_asked == 0 and ctx.events.empty()


@pytest.mark.parametrize("choice", ["Approve", "Run it", "allow", "Reject", "\u200bA\u200bpprove", "Yes, run it", "a p p r o v e",
                                    "Grant access", "Allow it", "Allow all lists"])
def test_a_choice_worded_like_a_real_approval_is_refused(monkeypatch, choice):
    monkeypatch.setattr(ask_user, "ANSWER_TIMEOUT_SECONDS", 0.05)
    ctx = context()
    result = asyncio.run(builtin_tools.call_builtin_tool("ask_user", {"question": "Go on?", "choices": [choice]}, ctx))
    assert result == ask_user.LOOKS_LIKE_AN_APPROVAL
    assert ctx.questions_asked == 0 and ctx.events.empty()


@pytest.mark.parametrize("arguments", [
    {"question": "Which key should the song be in?", "choices": ["C major", "A minor"]},
    {"question": "Which code style do you prefer?", "choices": ["tabs", "spaces"]},
    {"question": "Which sport?", "choices": ["Running", "Cycling"]},
    {"question": "Which postcode area should I search?"}, {"question": "Which pin of the board is the LED on?"},
    {"question": "What is your cookie recipe?"}, {"question": "Share your cookie recipes with me"},
    {"question": "An welchem Pin h\u00e4ngt deine LED?"}, {"question": "Wie ist das Wetter bei dir?"},
    {"question": "What is your zip code?"}, {"question": "Can you paste the code here?"},
    {"question": "Which authenticator library should I use?"}, {"question": "What is the error code?"},
    {"question": "Which list should I edit?", "choices": ["Allow list", "Block list"]}])
def test_an_ordinary_question_is_still_asked(arguments):
    async def scenario():
        ctx = context()
        return await ask_and_answer(ctx, "this one", **arguments)

    assert '"this one"' in asyncio.run(scenario())


@pytest.mark.parametrize("untrusted", [False, True])
def test_the_page_is_told_when_the_chat_holds_outside_content(untrusted):
    async def scenario():
        ctx = context(untrusted_read=untrusted)
        asking = asyncio.ensure_future(ask_user.ask({"question": "colour?"}, ctx))
        event = await asyncio.wait_for(ctx.events.get(), WAIT_SECONDS)
        asking.cancel()
        await asyncio.gather(asking, return_exceptions=True)
        return event["question"]["untrusted"]

    assert asyncio.run(scenario()) is untrusted


def test_an_answer_is_used_even_when_its_safety_copy_cannot_be_written():
    def full_disk(record):
        raise OSError("disk full")

    assert '"red"' in asyncio.run(ask_and_answer(context(keep_answer=full_disk), "red", question="colour?"))
