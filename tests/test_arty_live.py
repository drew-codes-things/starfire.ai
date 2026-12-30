import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_live
import auth
import test_arty_devices
import user_data
from test_arty_devices import ARTY_KEY, client_for

setup = test_arty_devices.setup
brain = test_arty_devices.brain

HELD = {"held": [
    {"id": "a1b2c3d4e5f6", "tool": "email_send", "kind": "send", "summary": "Email to Robin: lunch", "state": "counting",
     "created": 1.0, "runs_at": 11.0, "seconds_left": 7.5},
    {"id": "bad id!", "tool": "x", "kind": "send", "summary": "dropped", "state": "counting"},
    {"id": 5, "tool": "x"},
    "nonsense",
]}
LATER = {"items": [
    {"id": 3, "message": "Summarise the week", "status": "done", "answer": "It was quiet.", "tools_used": ["x"],
     "client": "starfire", "created": 5, "finished": 9},
    {"id": 4, "message": "What is new in Nova", "status": "waiting", "answer": None, "created": 6, "finished": None},
    {"id": "x", "message": "dropped", "status": "waiting"},
], "waiting": 1}
WAIT = {"busy": True, "reason": "training", "message": "the GPU is training my own model", "free_at": 1796310000,
        "ahead": 1, "delayed": True, "estimate_seconds": 150, "estimate": "about 3 minutes", "samples": 4,
        "secret_extra": "left out"}
RATING = {"id": 12, "rating": "up", "note": "", "client": "starfire", "created": 1, "updated": 1,
          "turn": {"time": 1, "message": "hi", "reply": "hello", "model": "Arty"}}
FACTS = {"facts": [
    {"entity": "Robin", "type": "person", "fact": "Likes tea", "learned": 1796300000, "source": "chat"},
    {"entity": "Atlas", "type": "topic", "fact": None, "learned": None, "source": None},
    {"entity": "Nova", "type": "topic", "fact": "Has a pond", "learned": "soon", "source": "elsewhere"},
    {"entity": 7, "fact": "dropped"},
], "total": 3, "offset": 0, "limit": 20, "next_offset": 20}


@pytest.fixture
def live_app(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(user_data, "registry", user_data.UserDataRegistry(str(tmp_path)))
    setup["app"].include_router(arty_live.router)
    setup["app"].include_router(arty_live.wait_router)
    arty_live.wait_cache.update(at=None, answer=arty_live.NOT_BUSY)
    import arty_memory
    setup["app"].include_router(arty_memory.router)
    return setup


def admin(live_app):
    return client_for(live_app, "admin")


def test_any_signed_in_account_sees_the_wait_with_only_the_known_fields(live_app, brain):
    brain.answer("GET", "/v1/wait", 200, WAIT)
    for who in ("admin", "member"):
        answer = client_for(live_app, who).get("/api/arty-wait")
        assert answer.status_code == 200
        assert answer.json() == {"busy": True, "delayed": True, "reason": "training",
                                 "estimate": "about 3 minutes", "estimate_seconds": 150, "free_at": 1796310000}
        arty_live.wait_cache.update(at=None)
    assert brain.calls[-1]["auth"] == f"Bearer {ARTY_KEY}" and brain.calls[-1]["url"].endswith("/v1/wait")


def test_a_signed_out_visitor_gets_no_wait_and_the_brain_is_never_asked(live_app, brain):
    assert client_for(live_app, None).get("/api/arty-wait").status_code == 401
    assert brain.calls == []


def test_a_wait_the_brain_garbles_is_shown_as_not_busy(live_app, brain):
    brain.answer("GET", "/v1/wait", 200, {"busy": "yes", "delayed": 1, "estimate": 5, "estimate_seconds": "soon"})
    assert admin(live_app).get("/api/arty-wait").json() == {
        "busy": False, "delayed": False, "reason": "", "estimate": "", "estimate_seconds": None, "free_at": None}


@pytest.mark.parametrize("status, body", [(500, {"error": {"message": "secret brain internals"}}), (401, {}), (403, {}), (404, {})])
def test_a_brain_that_fails_the_wait_reads_as_not_busy_and_never_shows_its_text(live_app, brain, status, body):
    brain.answer("GET", "/v1/wait", status, body)
    answer = client_for(live_app, "member").get("/api/arty-wait")
    assert answer.status_code == 200 and answer.json()["busy"] is False and answer.json()["delayed"] is False
    assert "secret" not in answer.text


def test_a_brain_that_is_down_reads_as_not_busy(live_app, brain):
    brain.down = True
    assert client_for(live_app, "member").get("/api/arty-wait").json()["delayed"] is False


def test_the_wait_is_asked_of_the_brain_once_every_few_seconds(live_app, brain):
    brain.answer("GET", "/v1/wait", 200, WAIT)
    for _ in range(4):
        assert client_for(live_app, "member").get("/api/arty-wait").json()["busy"] is True
    assert len(brain.calls) == 1
    arty_live.wait_cache.update(at=arty_live.wait_cache["at"] - arty_live.WAIT_CACHE_SECONDS - 1)
    client_for(live_app, "member").get("/api/arty-wait")
    assert len(brain.calls) == 2


def test_the_held_list_keeps_only_well_formed_items_and_no_timestamps(live_app, brain):
    brain.answer("GET", "/v1/held", 200, HELD)
    answer = admin(live_app).get("/api/arty-live/held")
    assert answer.status_code == 200
    assert answer.json() == {"held": [{"id": "a1b2c3d4e5f6", "tool": "email_send", "kind": "send",
                                       "summary": "Email to Robin: lunch", "state": "counting", "seconds_left": 7.5}]}


def test_undoing_one_held_item_goes_to_the_brain_by_its_id(live_app, brain):
    brain.answer("POST", "/v1/held/a1b2c3d4e5f6/undo", 200, {"undone": HELD["held"][:1]})
    answer = admin(live_app).post("/api/arty-live/held/a1b2c3d4e5f6/undo")
    assert answer.status_code == 200 and answer.json()["undone"][0]["id"] == "a1b2c3d4e5f6"
    assert brain.calls[-1]["method"] == "POST" and brain.calls[-1]["url"].endswith("/v1/held/a1b2c3d4e5f6/undo")


@pytest.mark.parametrize("status, message", [(409, "Too late to undo: it already ran or is running."), (404, "not found")])
def test_a_late_undo_is_shown_in_the_brain_s_words_and_an_unknown_one_as_already_gone(live_app, brain, status, message):
    brain.answer("POST", "/v1/held/a1b2c3d4e5f6/undo", status, {"error": {"message": message}})
    answer = admin(live_app).post("/api/arty-live/held/a1b2c3d4e5f6/undo")
    assert answer.status_code == status
    assert answer.json()["detail"] == (message if status == 409 else arty_live.HELD_GONE)


@pytest.mark.parametrize("held_id", ["..%2Fmemory", "a%20b", "x" * 65, "a.b"])
def test_an_id_that_could_walk_to_another_brain_route_never_reaches_the_brain(live_app, brain, held_id):
    answer = admin(live_app).post(f"/api/arty-live/held/{held_id}/undo")
    assert answer.status_code in (404, 422) and brain.calls == []


def test_the_later_list_shows_the_questions_and_answers(live_app, brain):
    brain.answer("GET", "/v1/later", 200, LATER)
    answer = admin(live_app).get("/api/arty-live/later")
    assert answer.json() == {"waiting": 1, "items": [
        {"id": 3, "message": "Summarise the week", "status": "done", "answer": "It was quiet.", "created": 5, "finished": 9},
        {"id": 4, "message": "What is new in Nova", "status": "waiting", "answer": None, "created": 6, "finished": None},
    ]}


@pytest.mark.parametrize("status", [403, 409])
def test_cancelling_a_later_item_passes_the_brain_s_refusal_on(live_app, brain, status):
    brain.answer("DELETE", "/v1/later/4", status, {"error": {"message": "refused for a reason"}})
    answer = admin(live_app).delete("/api/arty-live/later/4")
    assert answer.status_code == status and answer.json()["detail"] == "refused for a reason"


def test_cancelling_a_question_that_is_gone_says_so_whatever_the_brain_called_it(live_app, brain):
    brain.answer("DELETE", "/v1/later/4", 404, {"error": {"message": "not found"}})
    answer = admin(live_app).delete("/api/arty-live/later/4")
    assert answer.status_code == 404 and answer.json()["detail"] == "That question is already gone."


def test_removing_a_rating_that_is_gone_has_its_own_words_not_the_rate_one(live_app, brain):
    brain.answer("DELETE", "/v1/ratings/4", 404, {"error": {"message": "not found"}})
    answer = admin(live_app).delete("/api/arty-live/ratings/4")
    assert answer.status_code == 404 and answer.json()["detail"] == "That rating is already gone."


@pytest.mark.parametrize("path, brain_path", [("/api/arty-live/later", "/v1/later"), ("/api/arty-live/held", "/v1/held")])
@pytest.mark.parametrize("body", [{"error": {"message": "not found"}}, {}])
def test_a_list_that_cannot_be_read_never_says_not_found_or_names_an_item(live_app, brain, path, brain_path, body):
    brain.answer("GET", brain_path, 404, body)
    answer = admin(live_app).get(path)
    assert answer.status_code == 404 and answer.json()["detail"] == "Arty has nothing to show right now."


def test_cancelling_a_waiting_item_goes_to_the_brain(live_app, brain):
    brain.answer("DELETE", "/v1/later/4", 200, {"id": 4, "status": "cancelled"})
    assert admin(live_app).delete("/api/arty-live/later/4").json() == {"ok": True}
    assert brain.calls[-1]["method"] == "DELETE" and brain.calls[-1]["url"].endswith("/v1/later/4")


def test_a_rating_is_sent_as_starfire_with_the_reply_and_the_question(live_app, brain):
    brain.answer("POST", "/v1/ratings", 201, RATING)
    answer = admin(live_app).post("/api/arty-live/ratings", json={"reply": "hello", "rating": "up", "message": "hi"})
    assert answer.status_code == 200 and answer.json() == {"id": 12, "rating": "up"}
    assert brain.calls[-1]["body"] == {"reply": "hello", "rating": "up", "client": "starfire", "message": "hi"}
    assert "private" not in brain.calls[-1]["body"]


def test_a_rating_from_a_private_chat_is_refused_before_the_brain_is_asked(live_app, brain):
    answer = admin(live_app).post("/api/arty-live/ratings", json={"reply": "hello", "rating": "up", "private": True})
    assert answer.status_code == 403 and "private" in answer.json()["detail"]
    assert brain.calls == []


@pytest.mark.parametrize("body", [{}, {"reply": "", "rating": "up"}, {"reply": "x", "rating": "meh"}, {"reply": "x", "rating": 1},
                                  {"reply": "x", "rating": "up", "note": "n" * 501}, {"reply": "x", "rating": "up", "private": "no"}])
def test_a_malformed_rating_never_reaches_the_brain(live_app, brain, body):
    answer = admin(live_app).post("/api/arty-live/ratings", json=body)
    assert answer.status_code == 422 and brain.calls == []


@pytest.mark.parametrize("status, message", [(404, "that reply isn't in my history"), (403, "ratings are switched off")])
def test_the_brain_declining_a_rating_is_shown_in_its_own_words(live_app, brain, status, message):
    brain.answer("POST", "/v1/ratings", status, {"error": {"message": message}})
    answer = admin(live_app).post("/api/arty-live/ratings", json={"reply": "hello", "rating": "down"})
    assert answer.status_code == status and answer.json()["detail"] == message


def test_a_rating_reply_without_an_id_is_reported_not_trusted(live_app, brain):
    brain.answer("POST", "/v1/ratings", 201, {"rating": "up"})
    assert admin(live_app).post("/api/arty-live/ratings", json={"reply": "hello", "rating": "up"}).status_code == 502


def test_taking_a_rating_back_deletes_it_on_the_brain(live_app, brain):
    brain.answer("DELETE", "/v1/ratings/12", 200, {"ok": True})
    assert admin(live_app).delete("/api/arty-live/ratings/12").json() == {"ok": True}
    assert brain.calls[-1]["method"] == "DELETE" and brain.calls[-1]["url"].endswith("/v1/ratings/12")


def test_the_recent_facts_keep_only_what_the_page_shows(live_app, brain):
    brain.answer("GET", "/v1/memory/facts", 200, FACTS)
    answer = admin(live_app).get("/api/arty-memory/recent", params={"offset": 20, "limit": 20, "q": "tea"})
    assert answer.status_code == 200
    assert answer.json() == {"total": 3, "next_offset": 20, "facts": [
        {"entity": "Robin", "type": "person", "fact": "Likes tea", "learned": 1796300000, "source": "chat"},
        {"entity": "Atlas", "type": "topic", "fact": None, "learned": None, "source": None},
        {"entity": "Nova", "type": "topic", "fact": "Has a pond", "learned": None, "source": None},
    ]}
    assert brain.calls[-1]["url"].endswith("/v1/memory/facts?offset=20&limit=20&q=tea")


@pytest.mark.parametrize("params", [{"offset": -1}, {"limit": 0}, {"limit": 201}, {"q": "x" * 201}])
def test_a_bad_page_request_never_reaches_the_brain(live_app, brain, params):
    assert admin(live_app).get("/api/arty-memory/recent", params=params).status_code == 422
    assert brain.calls == []


def test_forgetting_the_last_minutes_asks_the_brain_and_lists_what_went(live_app, brain):
    brain.answer("POST", "/v1/memory/forget-recent", 200, {"minutes": 30, "removed": 2, "entities_removed": ["Pond"],
                                                            "facts": [{"entity": "Pond", "fact": "Is deep"}, {"entity": "Robin", "fact": "Likes tea"}]})
    answer = admin(live_app).post("/api/arty-memory/forget-recent", json={"minutes": 30})
    assert answer.json() == {"removed": 2, "entities_removed": ["Pond"],
                             "facts": [{"entity": "Pond", "fact": "Is deep"}, {"entity": "Robin", "fact": "Likes tea"}]}
    assert brain.calls[-1]["body"] == {"minutes": 30}


@pytest.mark.parametrize("minutes", [0, -5, 1441, "10", 10.5, True])
def test_forgetting_needs_a_whole_number_of_minutes_in_range_and_the_brain_is_not_asked(live_app, brain, minutes):
    assert admin(live_app).post("/api/arty-memory/forget-recent", json={"minutes": minutes}).status_code == 422
    assert brain.calls == []


@pytest.mark.parametrize("body", [{}, {"minutes": None}])
def test_forgetting_without_minutes_is_refused_and_forgets_nothing(live_app, brain, body):
    answer = admin(live_app).post("/api/arty-memory/forget-recent", json=body)
    assert answer.status_code == 400 and "how many minutes" in answer.json()["detail"]
    assert brain.calls == []


def test_forgetting_with_the_memory_store_down_says_so(live_app, brain):
    brain.answer("POST", "/v1/memory/forget-recent", 503, {"error": {"message": "the memory store is down"}})
    answer = admin(live_app).post("/api/arty-memory/forget-recent", json={"minutes": 10})
    assert answer.status_code == 503 and answer.json()["detail"] == "the memory store is down"


ADMIN_ROUTES = [
    ("GET", "/api/arty-live/held"), ("POST", "/api/arty-live/held/abc/undo"), ("GET", "/api/arty-live/later"),
    ("DELETE", "/api/arty-live/later/4"), ("POST", "/api/arty-live/ratings"), ("DELETE", "/api/arty-live/ratings/4"),
    ("GET", "/api/arty-memory/recent"), ("POST", "/api/arty-memory/forget-recent"),
]


@pytest.mark.parametrize("method, path", ADMIN_ROUTES)
def test_every_new_personal_route_refuses_members_and_visitors_and_never_asks_the_brain(live_app, brain, method, path):
    body = {"reply": "hello", "rating": "up", "minutes": 10}
    assert client_for(live_app, "member").request(method, path, json=body).status_code == 403
    assert client_for(live_app, None).request(method, path, json=body).status_code == 401
    assert brain.calls == []


@pytest.mark.parametrize("method, path", ADMIN_ROUTES)
def test_the_whole_app_refuses_ordinary_accounts_before_the_new_route(method, path):
    assert auth.is_admin_only(method, path)


def test_the_wait_is_the_only_new_route_open_to_every_signed_in_account():
    assert not auth.is_admin_only("GET", "/api/arty-wait")


def test_a_brain_that_refuses_starfire_s_key_is_still_reported_as_a_key_problem(live_app, brain):
    brain.answer("GET", "/v1/held", 403, {"error": {"message": "no"}})
    answer = admin(live_app).get("/api/arty-live/held")
    assert answer.status_code == 502 and "refused starfire's key" in answer.json()["detail"]
    brain.answer("GET", "/v1/later", 401, {"error": {"message": "no"}})
    assert admin(live_app).get("/api/arty-live/later").status_code == 502


def test_a_brain_that_is_down_is_reported(live_app, brain):
    brain.down = True
    answer = admin(live_app).get("/api/arty-live/held")
    assert answer.status_code == 502 and "isn't answering" in answer.json()["detail"]


@pytest.mark.parametrize("session_id, expected", [("abc-123_X", "abc-123_X"), ("", ""), ("a b", ""), ("x" * 101, ""), ("é", ""),
                                                    ("a\nb", "")])
def test_only_a_plain_session_id_becomes_a_chat_id(session_id, expected):
    assert arty_live.chat_id_for(session_id) == expected


def static_text(name: str) -> str:
    with open(os.path.join(ROOT, "static", name), encoding="utf-8") as handle:
        return handle.read()


@pytest.mark.parametrize("name", ["artyLive.js", "artyLiveLogic.js", "settingsArtyLater.js", "settingsArtyMemory.js"])
def test_the_new_pages_set_text_only_as_text(name):
    script = static_text(name)
    for html_sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert html_sink not in script, html_sink


def test_the_later_tab_and_panel_are_only_shown_to_admins_and_load_their_scripts_in_order():
    page = static_text("index.html")
    assert '<button class="settings-tab admin-only" type="button" data-tab="artylater">' in page
    assert '<div class="settings-panel admin-only" data-panel="artylater" hidden>' in page
    order = [page.index(f'<script src="{name}"></script>') for name in
             ("appState.js", "artyLiveLogic.js", "artyLive.js", "chatMessages.js", "settingsArtyMemory.js", "settingsArtyLater.js")]
    assert order == sorted(order)


def test_the_live_scripts_never_hold_a_brain_key_or_address():
    for name in ("artyLive.js", "settingsArtyLater.js", "settingsArtyMemory.js"):
        script = static_text(name)
        assert "/v1/" not in script and "Authorization" not in script and "brain" not in script.lower(), name


@pytest.mark.parametrize("method, path", [("GET", "/api/arty-live/later"), ("DELETE", "/api/arty-live/later/4"),
                                           ("POST", "/api/arty-live/ratings"), ("DELETE", "/api/arty-live/ratings/4"),
                                           ("GET", "/api/arty-live/held")])
def test_a_bare_403_from_the_brain_is_still_a_refused_key_not_a_made_up_reason(live_app, brain, method, path):
    brain.answer(method, path.replace("/api/arty-live", "/v1").replace("ratings", "ratings"), 403, {})
    answer = admin(live_app).request(method, path, json={"reply": "hello", "rating": "up"})
    assert answer.status_code == 502 and "refused starfire's key" in answer.json()["detail"]


@pytest.mark.parametrize("method, path, brain_path, words", [
    ("DELETE", "/api/arty-live/later/4", "/v1/later/4", "That question is already gone."),
    ("POST", "/api/arty-live/held/abc/undo", "/v1/held/abc/undo", arty_live.HELD_GONE),
    ("DELETE", "/api/arty-live/ratings/4", "/v1/ratings/4", "That rating is already gone."),
    ("POST", "/api/arty-live/ratings", "/v1/ratings", arty_live.RATING_GONE),
])
def test_a_bare_404_gets_the_route_s_own_words_not_the_device_code_sentence(live_app, brain, method, path, brain_path, words):
    brain.answer(method, brain_path, 404, {})
    answer = admin(live_app).request(method, path, json={"reply": "hello", "rating": "up"})
    assert answer.status_code == 404 and answer.json()["detail"] == words
