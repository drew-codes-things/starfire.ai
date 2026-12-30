import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_live
import artybox_link
import plugin_store
import routes
import test_rules_before_sending as rules_tests
import test_withheld_messages as withheld_tests
import thread_routes
from chat_questions import QuestionLimit
from test_plugins import ask, plugin, said, signed_in, switched_on
from test_reply_rejoin import MODEL
from test_rules_before_sending import CARRY_ON, KEPT, damage_the_marks
from test_withheld_messages import (BLOCK, REFUSED, SECRET, STOPPED_TURN, chat_with_a_blocked_message, is_switched_off,
                                    marks_of, reply, saved_chat, user)
from withheld_store import MARKS_UNREADABLE

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = withheld_tests.plain_app
app = withheld_tests.app
admin = withheld_tests.admin
sam = withheld_tests.sam
told = withheld_tests.told
cards = withheld_tests.cards
UNREADABLE = {"no json": "{", "a list": "[]", "null": "null", "nothing": ""}
LATER = [message for n in range(3) for message in (user(f"question {n}"), reply(f"answer {n}"))]


def streamed(client, chat):
    return client.post("/api/chat_stream", json={
        "endpoint_id": routes.endpoints.list()[0].id, "model": MODEL, "messages": [*STOPPED_TURN, *LATER, CARRY_ON],
        "session_id": chat, "reply_index": 9})


ROADS = {
    "the next message": streamed,
    "a branch": lambda client, chat: client.post("/api/chat/sessions", json={"messages": KEPT, "parent_session_id": chat}),
    "a clone": lambda client, chat: client.post(f"/api/chat/sessions/{chat}/clone"),
    "one chat exported": lambda client, chat: client.get(f"/api/chat/sessions/{chat}/export"),
    "all chats exported": lambda client, chat: client.get("/api/chat/sessions/export"),
    "a summary": lambda client, chat: client.post(f"/api/chat/sessions/{chat}/compact", json={}),
    "a helper request": lambda client, chat: withheld_tests.quick(client, "Name it", messages=KEPT, source_session_id=chat),
    "ArtyBox": lambda client, chat: client.post("/api/artybox/chat", json={"messages": KEPT, "session_id": chat}),
    "a rating": lambda client, chat: client.post("/api/arty-live/ratings", json={"reply": "x", "rating": "up", "session_id": chat}),
    "a question of another chat": lambda client, chat: withheld_tests.asked_between(client, saved_chat(client, KEPT), chat, "what?"),
}


@pytest.fixture
def held_chat(app, admin, told, cards, monkeypatch):
    async def brain(*_request, **_settings):
        raise AssertionError("Arty was told")

    for router in (artybox_link.router, arty_live.router, thread_routes.router):
        app.include_router(router)
    monkeypatch.setattr(arty_live, "ask_brain", brain)
    monkeypatch.setattr(thread_routes, "question_limit", QuestionLimit())
    chat = saved_chat(admin, [*STOPPED_TURN, *LATER])
    assert said(ask(admin, SECRET, session_id=chat, reply_index=1)) == REFUSED
    is_switched_off(admin, cards)
    return chat


@pytest.mark.parametrize("of_one_chat", [False, True], ids=["the file", "the marks of one chat"])
@pytest.mark.parametrize("road", ROADS.values(), ids=ROADS)
def test_nothing_of_a_chat_leaves_while_its_marks_cannot_be_read(admin, told, held_chat, road, of_one_chat):
    damage_the_marks(admin, json.dumps({held_chat: 5}) if of_one_chat else "{")
    refused = road(admin, held_chat)
    assert (refused.status_code, refused.json()["detail"], told) == (503, MARKS_UNREADABLE, [])
    assert SECRET in admin.get(f"/api/chat/sessions/{held_chat}").text


def listed_marks(admin):
    return admin.get("/api/plugins").json()["unreadable_marks"]


@pytest.mark.parametrize("damage", UNREADABLE.values(), ids=UNREADABLE)
def test_an_admin_is_told_and_decides_before_the_chats_go_on(admin, sam, told, cards, damage):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    assert listed_marks(admin) == []
    path = damage_the_marks(sam, damage)
    ((line_id, account, problem),) = [line.values() for line in listed_marks(admin)]
    assert account == "Sam" and withheld_tests.withheld_store.WITHHELD_FILE in problem
    assert withheld_tests.withheld_store.WITHHELD_FILE in admin.get("/api/admin/data-problems").text
    assert streamed(sam, chat).status_code == 503
    assert sam.delete(f"/api/plugins/{line_id}").status_code == 403
    assert streamed(sam, chat).status_code == 503 and told == []
    with open(path, encoding="utf-8") as kept:
        assert kept.read() == damage
    assert admin.delete(f"/api/plugins/{line_id}").status_code == 200
    assert listed_marks(admin) == [] and admin.delete(f"/api/plugins/{line_id}").status_code == 404
    (aside,) = [name for name in os.listdir(os.path.dirname(path)) if ".unreadable-" in name]
    with open(os.path.join(os.path.dirname(path), aside), encoding="utf-8") as kept:
        assert kept.read() == damage
    assert said(streamed(sam, chat)) == "fine"


def test_a_damaged_entry_holds_only_its_own_chat_and_the_decision_keeps_the_other_marks(admin, sam, told, cards):
    damaged, whole, unmarked = chat_with_a_blocked_message(sam), chat_with_a_blocked_message(sam), saved_chat(sam, KEPT)
    is_switched_off(admin, cards)
    marks = marks_of(sam)
    damage_the_marks(sam, json.dumps({**marks, damaged: ["x"]}))
    assert [streamed(sam, chat).status_code for chat in (damaged, whole, unmarked)] == [503, 200, 200]
    assert sam.delete(f"/api/chat/sessions/{unmarked}").status_code == 200
    assert marks_of(sam)[damaged] == ["x"]
    (shown,) = listed_marks(admin)
    assert admin.delete(f"/api/plugins/{shown['id']}").status_code == 200
    assert marks_of(sam) == {whole: marks[whole]}


def test_chats_that_have_no_marks_go_on_and_deleting_still_works(app, admin, sam, told, cards):
    chat = chat_with_a_blocked_message(sam)
    is_switched_off(admin, cards)
    path = damage_the_marks(sam, "{")
    assert said(ask(sam, messages=[CARRY_ON])) == "fine"
    with signed_in(app, "kim@example.com") as kim:
        assert said(ask(kim, "hello", session_id=saved_chat(kim, [user("hello")]), reply_index=1)) == "fine"
    assert sam.delete(f"/api/chat/sessions/{chat}").status_code == 200
    assert admin.delete(f"/api/plugins/{cards}").status_code == 200
    with open(path, encoding="utf-8") as kept:
        assert kept.read() == "{"


def test_removing_the_line_of_an_unreadable_list_keeps_every_mark(admin, sam, told, cards, tmp_path):
    chat = chat_with_a_blocked_message(sam)
    for name in (plugin_store.PLUGINS_FILE, plugin_store.GOOD_COPY_FILE):
        (tmp_path / name).write_text("{", encoding="utf-8")
    ask(sam, "hello", session_id=(unchecked := saved_chat(sam, [user("hello")])), reply_index=1)
    before = marks_of(sam)
    assert set(before) == {chat, unchecked}
    assert admin.delete(f"/api/plugins/{plugin_store.UNREADABLE_LIST_ID}").status_code == 200
    assert marks_of(sam) == before and admin.get("/api/plugins").json()["plugins"] == []
    ask(sam, messages=[*STOPPED_TURN, CARRY_ON], session_id=chat, reply_index=3)
    assert "4111" not in rules_tests.sent_to_the_model(told)


def test_removing_a_plugin_keeps_the_marks_of_one_that_a_broken_list_lost(admin, sam, told, cards, tmp_path):
    chat_with_a_blocked_message(sam)
    before = marks_of(sam)
    (tmp_path / plugin_store.PLUGINS_FILE).write_text("[]", encoding="utf-8")
    phones = switched_on(admin, plugin("Phones", request=[{**BLOCK, "pattern": "555"}]))
    assert admin.delete(f"/api/plugins/{phones}").status_code == 200
    assert marks_of(sam) == before
