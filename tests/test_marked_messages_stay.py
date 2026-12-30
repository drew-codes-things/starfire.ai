import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_live
import chat_stream
import routes
import test_roles_and_scoped_keys as roles_and_keys
import test_withheld_messages as withheld_tests
from plugin_turn import Refusal
from test_plugins import ask, line, said
from test_withheld_messages import (REFUSED, SECRET, is_switched_off, marks_of, reply, saved_chat, user)
from test_reply_rejoin import MODEL

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = withheld_tests.plain_app
app = withheld_tests.app
admin = withheld_tests.admin
sam = withheld_tests.sam
told = withheld_tests.told
cards = withheld_tests.cards
app_with_keys = roles_and_keys.app
KEPT = [user("good morning"), reply("hello")]
CARRY_ON = user("carry on")


def at(second, message):
    return {**message, "created": f"2026-01-01T00:00:{second:02}.000Z"}


HELD = [*KEPT, at(1, user(SECRET)), reply(REFUSED, plugins={"blocked": "Cards"})]


def chat_with_a_mark(client):
    chat = saved_chat(client, HELD)
    sent = {**user(SECRET), "time": 1767225601}
    assert said(ask(client, messages=[*KEPT, sent], session_id=chat, reply_index=3)) == REFUSED
    return chat


@pytest.fixture
def held_chat(admin, sam, told, cards):
    chat = chat_with_a_mark(sam)
    is_switched_off(admin, cards)
    return chat, HELD


def branch(client, parent, messages, **fields):
    made = client.post("/api/chat/sessions", json={"messages": messages, "parent_session_id": parent,
                                                   "branch_point": len(messages), **fields})
    assert made.status_code == 200, made.text
    return made.json()


def test_editing_or_regenerating_in_a_chat_does_not_free_a_blocked_message(sam, told, held_chat):
    chat, messages = held_chat
    copied = branch(sam, chat, messages)
    assert copied["messages"] == KEPT
    ask(sam, messages=[*copied["messages"], CARRY_ON], session_id=copied["id"], reply_index=3)
    assert "4111" not in told[0] and "good morning" in told[0]


def test_a_page_that_writes_the_blocked_message_into_the_branch_does_not_free_it(sam, told, held_chat):
    chat, messages = held_chat
    second = branch(sam, branch(sam, chat, messages)["id"], messages)["id"]
    assert sam.put(f"/api/chat/sessions/{second}", json={"messages": [*messages, CARRY_ON]}).status_code == 200
    ask(sam, messages=[*KEPT, {**user(SECRET), "time": 1767225601}, reply(REFUSED), CARRY_ON], session_id=second, reply_index=5)
    assert "4111" not in told[0] and "good morning" in told[0]
    assert set(marks_of(sam)[second].values()) == set(marks_of(sam)[chat].values())


@pytest.mark.parametrize("shown", [{}, {"display": "see my card"}], ids=["typed", "with a file"])
def test_the_title_of_a_branch_is_not_made_of_a_blocked_message(admin, sam, told, cards, shown):
    chat = saved_chat(sam, [user(SECRET)])
    ask(sam, SECRET, session_id=chat, reply_index=1)
    is_switched_off(admin, cards)
    title = shown.get("display", SECRET)
    copied = branch(sam, chat, [{**user(SECRET), **shown}, reply(REFUSED)], title=title)
    assert (copied["title"], copied["messages"]) == ("New chat", [])
    assert branch(sam, chat, KEPT, title="good morning")["title"] == "good morning"


def test_a_blocked_answer_stays_out_when_an_older_one_with_the_same_words_is_gone(admin, sam, told, cards):
    is_switched_off(admin, cards)
    earlier = [user(SECRET), reply("fine")]
    chat = saved_chat(sam, earlier)
    assert admin.patch(f"/api/plugins/{cards}", json={"enabled": True}).status_code == 200
    assert said(ask(sam, messages=[*earlier, user(SECRET)], session_id=chat, reply_index=3)) == REFUSED
    is_switched_off(admin, cards)
    ask(sam, messages=[user(SECRET), reply(REFUSED), CARRY_ON], session_id=chat, reply_index=3)
    assert "4111" not in told[0]
    assert said(ask(sam, SECRET, session_id=chat, reply_index=1)) == "fine"
    assert SECRET in told[1] and marks_of(sam) == {}


def clone(client, chat):
    return client.get(f"/api/chat/sessions/{client.post(f'/api/chat/sessions/{chat}/clone').json()['id']}")


def compact_all_but_the_newest(client, chat, messages):
    with routes.user_data.run_as(client.user_id):
        assert routes.chat_sessions.compact(chat, messages, reply("a summary"))


COPIES = {
    "a clone": clone,
    "all chats": lambda client, chat: client.get("/api/chat/sessions/export"),
    "one chat": lambda client, chat: client.get(f"/api/chat/sessions/{chat}/export"),
}


@pytest.mark.parametrize("compacted", [False, True], ids=["whole", "summarised"])
@pytest.mark.parametrize("copy", COPIES.values(), ids=COPIES)
def test_a_copy_of_a_chat_has_no_blocked_message(sam, held_chat, copy, compacted):
    chat, messages = held_chat
    if compacted:
        compact_all_but_the_newest(sam, chat, messages)
    copied = copy(sam, chat)
    assert copied.status_code == 200 and "4111" not in copied.text
    assert ("a summary" if compacted else "good morning") in copied.text
    assert compacted or SECRET in sam.get(f"/api/chat/sessions/{chat}").text


def test_an_app_that_reads_a_chat_gets_no_blocked_message_and_cannot_drop_it(app_with_keys):
    owner = roles_and_keys.signed_in(app_with_keys, "admin@example.com")
    chat = owner.post("/api/chat/sessions", json={"messages": HELD}).json()["id"]
    with routes.user_data.run_as(owner.user_id):
        routes._marked_chat(chat).withhold(HELD, 2, Refusal("Cards", REFUSED, "cards"))
    path = f"/api/chat/sessions/{chat}"
    key = roles_and_keys.key_client(app_with_keys, owner, ["chats.read", "chats.write"])
    assert key.get(path).json()["messages"] == KEPT
    refused = key.put(path, json={"messages": KEPT})
    assert (refused.status_code, refused.json()["detail"]) == (409, routes.HOLDS_A_BLOCKED_MESSAGE)
    assert key.put(path, json={"title": "Bills"}).status_code == 200
    assert owner.get(path).json()["messages"] == HELD
    compact_all_but_the_newest(owner, chat, HELD)
    undone = key.post(f"{path}/compact/undo")
    assert (undone.status_code, undone.json()["messages"]) == (200, KEPT)


def test_a_webhook_is_not_told_a_blocked_message(sam, held_chat, monkeypatch):
    chat, _messages = held_chat
    told_outside = []
    monkeypatch.setattr(routes.server_events, "publish", lambda name, facts, private: told_outside.append(private()["question"]))
    finish = routes._announcing_the_reply(lambda run, completed: None, "openai", MODEL, "e1")
    for index in (1, 3):
        finish(SimpleNamespace(user_id=sam.user_id, session_id=chat, reply_index=index, elapsed_ms=lambda: 1,
                               chunks=[line({"delta": "fine"}), line({"done": True})]), True)
    assert told_outside == ["good morning", ""]


@pytest.fixture
def rated(app, monkeypatch):
    bodies = []

    async def brain(method, path, **settings):
        bodies.append(settings["json_body"])
        return {"id": 1, "rating": "up"}

    app.include_router(arty_live.router)
    monkeypatch.setattr(arty_live, "ask_brain", brain)
    return bodies


def rate(client, **fields):
    return client.post("/api/arty-live/ratings", json={"rating": "up", **fields})


def test_a_rating_does_not_tell_arty_a_marked_message(admin, told, cards, rated):
    chat = chat_with_a_mark(admin)
    is_switched_off(admin, cards)
    for place in ({"session_id": chat}, {}, {"session_id": "gone"}):
        for text in ({"reply": REFUSED, "message": SECRET}, {"reply": "x", "message": f" {SECRET}\n"}, {"reply": REFUSED},
                     {"reply": "x", "note": SECRET}):
            refused = rate(admin, **place, **text)
            assert (refused.status_code, refused.json()["detail"]) == (403, arty_live.WITHHELD_REFUSAL), (place, text)
        assert rate(admin, **place, reply="hello", message="good morning").status_code == 200
    assert rated == [{"reply": "hello", "rating": "up", "client": "starfire", "message": "good morning"}] * 3


def test_a_rating_of_a_reply_after_a_blocked_answer_is_not_sent(admin, told, cards, rated):
    answered = reply("Which card?" + chat_stream.CUT_OFF_NOTE, question={"status": "answered", "question": "Which?", "answer": SECRET})
    chat = saved_chat(admin, [user("pay"), answered])
    with routes.user_data.run_as(admin.user_id):
        routes._marked_chat(chat).withhold([user("pay"), answered], 1, Refusal("Cards", REFUSED, cards))
    is_switched_off(admin, cards)
    assert rate(admin, session_id=chat, reply="Which card?", message="pay").status_code == 403
    assert rated == []


def test_a_rating_of_the_same_words_that_went_out_later_is_sent(admin, told, cards, rated):
    chat = chat_with_a_mark(admin)
    is_switched_off(admin, cards)
    again = [*HELD, at(2, user(SECRET)), reply("fine")]
    admin.put(f"/api/chat/sessions/{chat}", json={"messages": again})
    assert rate(admin, session_id=chat, reply="fine", message=SECRET).status_code == 200
    assert rated[0]["message"] == SECRET
