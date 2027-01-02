import asyncio
import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import arty_live
import routes
import screen_checks
import test_ask_user
import test_plugins
import thread_routes
import withheld_messages
import withheld_store
from chat_questions import QuestionLimit
from test_plugins import ask, line, plugin, said, signed_in, switched_on
from test_reply_rejoin import MODEL, WAIT_SECONDS

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = test_plugins.plain_app
app = test_plugins.app
admin = test_plugins.admin
sam = test_plugins.sam
SECRET = "my card is 4111 2222"
BLOCK = {"do": "block", "pattern": "4111", "reason": "No card numbers."}
REFUSED = "Not sent. The plugin Cards stopped it: No card numbers."
HELPERS = {"follow-ups": "Suggest 3 short follow-up questions", "title": "Give this conversation a short title",
           "tags": "Give 1 to 3 short, lowercase topic tags"}


def user(text):
    return {"role": "user", "content": text}


def reply(text, **fields):
    return {"role": "assistant", "content": text, **fields}


STOPPED_TURN = [user(SECRET), reply(REFUSED)]


@pytest.fixture
def told(monkeypatch):
    texts = []

    async def streamed(base_url, api_key, model, messages, system, options, **extra):
        texts.append(json.dumps([system, messages]))
        yield line({"delta": "fine"})
        yield line({"done": True})

    async def streamed_once(base_url, api_key, model, messages, system, options, *tools, **extra):
        texts.append(json.dumps([system, messages]))
        yield "delta", "fine"

    monkeypatch.setattr(routes, "stream_chat", streamed)
    monkeypatch.setattr(agent_loop, "stream_chat_once", streamed_once)
    return texts


@pytest.fixture
def cards(admin):
    return switched_on(admin, plugin("Cards", request=[BLOCK]))


def is_switched_off(admin, plugin_id):
    assert admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": False}).status_code == 200


def saved_chat(client, messages, title="q"):
    session_id = client.post("/api/chat/sessions", json={"title": title}).json()["id"]
    assert client.put(f"/api/chat/sessions/{session_id}", json={
        "messages": messages, "endpoint_id": routes.endpoints.list()[0].id, "model": MODEL}).status_code == 200
    return session_id


def chat_with_a_blocked_message(client):
    session_id = saved_chat(client, [user(SECRET)])
    assert said(ask(client, SECRET, session_id=session_id, reply_index=1)) == REFUSED
    return session_id


def quick(client, prompt, **fields):
    return client.post("/api/quick-complete", json={
        "endpoint_id": routes.endpoints.list()[0].id, "model": MODEL, "prompt": prompt, "helper": True, **fields})


def test_the_next_turn_leaves_a_blocked_message_and_its_notice_out(admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    before = [user("good morning"), reply("hello")]
    assert said(ask(sam, messages=[*before, *STOPPED_TURN, user("carry on")], session_id=chat, reply_index=5)) == "fine"
    (sent,) = told
    assert "4111" not in sent and "No card numbers" not in sent
    assert all(kept in sent for kept in ("good morning", "hello", "carry on"))


def test_a_side_chat_leaves_no_mark_in_the_chat_it_was_opened_from(admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    with routes.user_data.run_as(sam.user_id):
        marks = dict(routes.withheld.marks(chat))
        other = "4111 in the side chat"
        side = {"source_session_id": chat, "temporary_chat": "a" * 32}
        assert said(ask(sam, messages=[*STOPPED_TURN, user(other)], **side)) == REFUSED
        assert said(ask(sam, messages=[*STOPPED_TURN, user(other), user("carry on")], **side)) == "fine"
        assert routes.withheld.marks(chat) == marks and len(marks) == 1
    is_switched_off(admin, cards)
    assert said(ask(sam, messages=[*STOPPED_TURN, user("go on")], **side)) == "fine"
    assert "4111" not in told[-1]


@pytest.mark.parametrize("instruction", HELPERS.values(), ids=HELPERS)
def test_a_helper_request_about_a_blocked_message_leaves_it_out(admin, sam, told, cards, instruction):
    chat = {"source_session_id": chat_with_a_blocked_message(sam)}
    is_switched_off(admin, cards)
    assert quick(sam, instruction, messages=STOPPED_TURN, **chat).json() == {"text": ""}
    assert told == []
    assert quick(sam, instruction, messages=[user("good morning"), reply("hello"), *STOPPED_TURN], **chat).json() == {
        "text": "fine"}
    assert json.loads(told[0])[1] == [user(f"{instruction}\n\nuser: good morning\nassistant: hello")]


def test_a_page_that_puts_the_text_into_a_helper_request_itself_is_refused(sam, told, cards):
    refused = quick(sam, f"Give this conversation a short title:\n\nuser: {SECRET}")
    assert (refused.status_code, refused.json()["detail"], told) == (400, REFUSED, [])


def test_a_summary_of_the_chat_leaves_a_blocked_message_out(admin, sam, told, cards):
    later = [message for n in range(3) for message in (user(f"question {n}"), reply(f"answer {n}"))]
    session_id = saved_chat(sam, [*STOPPED_TURN, *later])
    ask(sam, SECRET, session_id=session_id, reply_index=1)
    is_switched_off(admin, cards)
    assert sam.post(f"/api/chat/sessions/{session_id}/compact", json={}).status_code == 200
    assert "4111" not in told[0] and "question 0" in told[0]


def test_a_chat_of_blocked_messages_only_is_not_summarised(sam, told, cards):
    ask(sam, SECRET)
    session_id = saved_chat(sam, [*STOPPED_TURN, *STOPPED_TURN, *STOPPED_TURN])
    assert sam.post(f"/api/chat/sessions/{session_id}/compact", json={}).status_code == 400
    assert told == []


def test_a_blocked_message_is_not_remembered(sam, told, cards):
    command = f"remember: {SECRET}"
    assert said(ask(sam, command, memory_commands=True)) == REFUSED
    assert sam.get("/api/memory").json()["memories"] == []
    assert "Saved to memory" in said(ask(sam, "remember: I like tea", memory_commands=True))


def test_the_words_that_choose_tools_and_the_request_check_leave_a_blocked_message_out(
        admin, sam, told, cards, monkeypatch, every_model_passed_the_check):
    words, checked = [], []
    chosen_by, declined_by = routes.tool_selection.user_words, screen_checks.declined_request

    def noted_words(messages):
        words.append(json.dumps(messages))
        return chosen_by(messages)

    async def noted_check(model, messages, **settings):
        checked.append(json.dumps(messages))
        return await declined_by(model, messages, **settings)

    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    monkeypatch.setattr(routes.tool_selection, "user_words", noted_words)
    monkeypatch.setattr(screen_checks, "declined_request", noted_check)
    ask(sam, messages=[*STOPPED_TURN, user("search my notes")], enabled_builtin_tools=["manage_notes"], session_id=chat,
        reply_index=3)
    assert len(words) == len(checked) == len(told) == 1
    assert "4111" not in "".join([*words, *checked, *told])


def test_a_retry_is_checked_again_and_an_edit_starts_without_the_blocked_text(admin, sam, told, cards):
    for _ in range(2):
        assert said(ask(sam, SECRET)) == REFUSED
    assert said(ask(sam, SECRET + "!")) == REFUSED
    assert told == []
    assert said(ask(sam, "my card is lost")) == "fine"
    assert "4111" not in told[0]


def test_a_blocked_message_goes_out_once_the_rules_let_it_through_again(admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    assert said(ask(sam, SECRET, session_id=chat, reply_index=1)) == "fine"
    ask(sam, messages=[user(SECRET), reply("fine"), user("and now?")], session_id=chat, reply_index=3)
    assert [SECRET in sent for sent in told] == [True, True]


def test_another_tab_leaves_it_out_too_and_another_account_is_not_affected(app, admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    copied = [*STOPPED_TURN, user("carry on")]
    with signed_in(app, "sam@example.com") as other_tab, signed_in(app, "kim@example.com") as kim:
        ask(other_tab, messages=copied, session_id=chat, reply_index=3)
        ask(kim, messages=copied)
    assert ["4111" in sent for sent in told] == [False, True]


def test_a_message_that_was_stopped_before_its_check_is_checked_with_the_next_one(sam, told, cards):
    assert said(ask(sam, messages=[user("good morning"), user(SECRET), user("carry on")])) == "fine"
    assert "4111" not in told[0] and "good morning" in told[0]


def test_a_blocked_answer_to_a_question_ends_the_reply_and_stays_out(admin, sam, cards, monkeypatch, every_model_passed_the_check):
    rounds = []

    async def asking(base_url, api_key, model, messages, system, options, *tools, **extra):
        rounds.append(json.dumps(messages))
        yield "tool_calls", [{"id": "c1", "name": "ask_user", "arguments": {"question": "Which card?"}}]

    async def streamed(base_url, api_key, model, messages, system, options, **extra):
        rounds.append(json.dumps(messages))
        yield line({"done": True})

    monkeypatch.setattr(agent_loop, "stream_chat_once", asking)
    monkeypatch.setattr(routes, "stream_chat", streamed)
    question = [user("pay the bill")]
    session_id = saved_chat(sam, question)
    thread, answered = test_ask_user.start_asking(sam, routes.endpoints.list()[0], session_id, question)
    asked = test_ask_user.open_question(session_id)
    sam.post(test_ask_user.answer_url(asked), json={"session_id": session_id, "answer": SECRET})
    thread.join(WAIT_SECONDS)
    assert said(answered["response"]).endswith(REFUSED) and len(rounds) == 1
    is_switched_off(admin, cards)
    kept = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]
    assert kept[1]["question"]["answer"] == SECRET and kept[1]["plugins"]["blocked"] == "Cards"
    ask(sam, messages=[*question, reply("Which card?"), user(SECRET), reply(kept[1]["content"]), user("carry on")],
        session_id=session_id, reply_index=5)
    assert "4111" not in rounds[1] and "pay the bill" in rounds[1]
    later = [message for n in range(2) for message in (user(f"question {n}"), reply(f"answer {n}"))]
    with routes.user_data.run_as(sam.user_id):
        assert asyncio.run(withheld_messages.what_may_leave(
            [*kept, *later], routes._plugins_of_this_account(), routes._marked_chat(session_id))) == [*question, *later]


@pytest.fixture
def two_chats(app, sam, monkeypatch):
    app.include_router(thread_routes.router)
    monkeypatch.setattr(thread_routes, "question_limit", QuestionLimit())
    return lambda messages: (saved_chat(sam, [user("hi"), reply("hello")]), saved_chat(sam, messages))


def asked_between(client, asking, asked, question):
    return client.post("/api/threads/questions", json={"from_chat": asking, "to_chat": asked, "question": question})


def test_a_question_to_another_chat_is_checked_and_that_chat_leaves_a_blocked_message_out(admin, sam, told, cards, two_chats):
    asking, asked = two_chats([user("good morning"), reply("hello"), *STOPPED_TURN])
    ask(sam, SECRET, session_id=asked, reply_index=3)
    refused = asked_between(sam, asking, asked, SECRET)
    assert (refused.status_code, refused.json()["detail"], told) == (400, REFUSED, [])
    is_switched_off(admin, cards)
    assert asked_between(sam, asking, asked, "what did I say?").status_code == 200
    assert test_ask_user.wait_for(lambda: told)
    assert "4111" not in told[0] and "good morning" in told[0]


def test_a_title_made_of_a_blocked_message_is_not_kept(sam, told, cards):
    long_secret = SECRET + " " + "and more " * 20
    named, own = saved_chat(sam, [user(long_secret)], long_secret[:60]), saved_chat(sam, [user(SECRET)], "Bills")
    ask(sam, long_secret, session_id=named, reply_index=1)
    ask(sam, SECRET, session_id=own, reply_index=1)
    assert [sam.get(f"/api/chat/sessions/{chat}").json()["title"] for chat in (named, own)] == ["New chat", "Bills"]


def test_a_rating_does_not_tell_arty_a_blocked_message(app, admin, told, cards, monkeypatch):
    sent = []

    async def brain(method, path, **settings):
        sent.append(settings["json_body"])
        return {"id": 1, "rating": "up"}

    app.include_router(arty_live.router)
    monkeypatch.setattr(arty_live, "ask_brain", brain)
    ask(admin, SECRET)
    rated = [admin.post("/api/arty-live/ratings", json={"reply": "x", "rating": "up", "message": text}).status_code
             for text in (SECRET, "good morning")]
    assert (rated, [body["message"] for body in sent]) == ([403, 200], ["good morning"])


def test_a_copy_brought_in_from_a_file_is_left_out_too(admin, sam, told, cards):
    ask(sam, SECRET)
    sam.post("/api/chat/sessions/import", json={"chats": [{"title": "old", "messages": STOPPED_TURN}]})
    (session,) = sam.get("/api/chat/sessions").json()["sessions"]
    copied = sam.get(f"/api/chat/sessions/{session['id']}").json()["messages"]
    ask(sam, messages=[*copied, user("carry on")], session_id=session["id"], reply_index=3)
    assert "4111" not in told[0]


def marks_of(client):
    path = os.path.join(routes.registry.dir_for(client.user_id), withheld_store.WITHHELD_FILE)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as kept:
        return json.load(kept)


def test_a_blocked_message_is_kept_only_as_a_salted_mark_of_its_chat(sam, told, cards, monkeypatch, tmp_path_factory):
    chat = chat_with_a_blocked_message(sam)
    ((mark, plugin_id),) = marks_of(sam)[chat].items()
    assert plugin_id == cards and SECRET not in json.dumps(marks_of(sam))
    assert mark != hashlib.sha256(SECRET.encode()).hexdigest()
    here = withheld_messages.salt_of_this_installation()
    assert mark == withheld_messages.message_mark(here, chat, "#1", SECRET)
    monkeypatch.setattr(routes.config, "data_dir", str(tmp_path_factory.mktemp("elsewhere")))
    elsewhere = withheld_messages.salt_of_this_installation()
    assert mark != withheld_messages.message_mark(elsewhere, chat, "#1", SECRET)
