import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time

import bcrypt
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_loop
import auth
import auth_routes
import chat_stream
import content_screen
import permissions
import plugin_file
import plugin_pattern_worker
import plugin_patterns
import plugin_routes
import plugin_store
import plugin_turn
import private_text
import remote_rules
import routes
import screen_checks
import test_reply_rejoin as rejoin
from plugin_file import HIDDEN_MARK, PluginError, read_plugin
from plugin_patterns import PatternProblem, PatternRunner
from plugin_store import MAX_PLUGINS, PluginProblems, PluginStore
from test_reply_rejoin import HEADERS, MODEL, PASSWORD, chat_with_question, events, line

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")
plain_app = rejoin.app
OTHER_MODEL = "other:7b"
FOREVER = {"do": "replace", "pattern": "(a+)+$", "text": "x"}
FOREVER_LINE = "a" * 40 + "!"
HANGS_WITHOUT_TEXT = "(?:|){26}(?!)"
SECONDS_A_STUCK_PATTERN_MAY_COST = 8
SECONDS_FOR_A_LONG_REPLY = 3
FOOTER = {"do": "add_footer", "text": "Checked by the house rules."}


def plugin(name="Tidy", request=(), reply=(), **fields):
    steps = [*request, *reply]
    touches = sorted({area for kind, area in plugin_file.AREAS.items() for step in steps
                      if step["do"] in kind.model_fields["do"].annotation.__args__})
    return {"starfire_plugin": 1, "name": name, "version": "1.0", "touches": touches, "request": list(request),
            "reply": list(reply), **fields}


def replacing(name, pattern, text):
    return plugin(name, reply=[{"do": "replace", "pattern": pattern, "text": text}])


@pytest.fixture
def app(plain_app):
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    auth_routes.users.upsert("admin@example.com", "Admin", "admin", hashed)
    plain_app.include_router(plugin_routes.router)
    routes.endpoints.add("https://models.example.com/v1", kind="api-key")
    return plain_app


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    client.user_id = auth_routes.users.find_by_email(email).id
    client.cookies.set(auth.SESSION_COOKIE, auth_routes.sessions.create(client.user_id, "testserver"))
    return client


@pytest.fixture
def admin(app):
    with signed_in(app, "admin@example.com") as client:
        yield client


@pytest.fixture
def sam(app):
    with signed_in(app, "sam@example.com") as client:
        yield client


@pytest.fixture
def asked(monkeypatch):
    calls = []
    replying(monkeypatch, "fine", calls=calls)
    return calls


def replying(monkeypatch, *pieces, calls=None, then=({"done": True},)):
    async def fake_stream(base_url, api_key, model, messages, system, options):
        if calls is not None:
            calls.append({"model": model, "messages": messages, "system": system, "options": options})
        for piece in pieces:
            yield line(piece if isinstance(piece, dict) else {"delta": piece})
        for event in then:
            yield line(event)

    monkeypatch.setattr(routes, "stream_chat", fake_stream)


def check(admin, content):
    return admin.post("/api/plugins/check", json={"file": json.dumps(content)})


def install(admin, content, **changes):
    seen = check(admin, content)
    assert seen.status_code == 200, seen.text
    made = admin.post("/api/plugins", json={"file": json.dumps(content), "seen": seen.json()["seen"]})
    assert made.status_code == 200, made.text
    if changes:
        changed = admin.patch(f"/api/plugins/{made.json()['id']}", json=changes)
        assert changed.status_code == 200, changed.text
    return made.json()["id"]


def switched_on(admin, content, **changes):
    return install(admin, content, enabled=True, **changes)


def ask(client, text="hello", **fields):
    body = {"endpoint_id": routes.endpoints.list()[0].id, "model": MODEL, "messages": [{"role": "user", "content": text}]}
    response = client.post("/api/chat_stream", json={**body, **fields})
    assert response.status_code == 200, response.text
    return response


def said(response):
    return "".join(event.get("delta", "") for event in events(response.text))


def noted(response):
    return ([event["plugins"] for event in events(response.text) if "plugins" in event] or [None])[-1]


def problem_of(admin, plugin_id):
    return next(held for held in admin.get("/api/plugins").json()["plugins"] if held["id"] == plugin_id)["problem"]


def test_only_a_full_admin_reaches_the_plugin_routes(admin, sam):
    plugin_id = install(admin, replacing("Tidy", "cat", "dog"))
    paths = [route.split(" ", 1) for route, needs in permissions.ROUTE_NEEDS.items() if permissions.MANAGE_PLUGINS in needs]
    assert len(paths) == 5
    for method, path in paths:
        response = sam.request(method, path.replace("{plugin_id}", plugin_id), json={"file": "{}", "enabled": True})
        assert response.status_code == 403, (method, path)
    held = admin.get("/api/plugins").json()["plugins"]
    assert [(p["id"], p["enabled"]) for p in held] == [(plugin_id, False)]
    assert permissions.MANAGE_PLUGINS not in permissions.FOR_ROLES | permissions.FOR_KEYS | permissions.EVERYONE


def test_the_admin_reads_in_plain_words_what_a_plugin_changes_before_it_is_installed(admin):
    shown = check(admin, plugin(
        request=[{"do": "add_to_system_prompt", "text": "Be brief."}, {"do": "set_setting", "setting": "num_predict", "value": 99},
                 {"do": "block", "pattern": "invoice", "reason": "Ask the office."}],
        reply=[{"do": "hide", "pattern": "secret"}, FOOTER])).json()
    assert shown["touches"] == ["the system prompt of a chat", "the chat settings", "the newest message, before it is sent",
                                "the text of a reply, before it is shown and saved"]
    assert shown["changes"] == [
        "Adds to the end of the system prompt: “Be brief.”",
        "Sets the longest reply in tokens to 99, unless the chat already has a lower one",
        "Does not send a message with a line that matches the pattern “invoice”, and says why: “Ask the office.”",
        f"Shows {HIDDEN_MARK} in a reply instead of what matches the pattern “secret”",
        "Adds under each reply: “Checked by the house rules.”"]
    assert admin.get("/api/plugins").json()["plugins"] == []


@pytest.mark.parametrize("seen", [{}, {"seen": "0" * 64}])
def test_a_file_that_was_not_shown_is_not_installed(admin, seen):
    response = admin.post("/api/plugins", json={"file": json.dumps(replacing("Tidy", "cat", "dog")), **seen})
    assert response.status_code == 409
    assert admin.get("/api/plugins").json()["plugins"] == []


def test_a_file_changed_after_it_was_shown_is_not_installed(admin):
    seen = check(admin, replacing("Tidy", "cat", "dog")).json()["seen"]
    response = admin.post("/api/plugins", json={"file": json.dumps(replacing("Tidy", "cat", "cow")), "seen": seen})
    assert response.status_code == 409


REFUSED = {
    "no steps": (plugin(), "no steps"),
    "a step outside what it touches": (plugin(reply=[FOOTER], touches=["model"]), "not listed under touches"),
    "an unknown step": ({**plugin(), "touches": ["reply"], "reply": [{"do": "run_code", "text": "x"}]}, "reply.0"),
    "an unknown field": (plugin(reply=[FOOTER], script="print()"), "script"),
    "a reach for tools": (plugin(reply=[FOOTER], touches=["reply", "tools"]), "touches.1"),
    "a setting out of range": (plugin(request=[{"do": "set_setting", "setting": "temperature", "value": 9}]),
                               "outside what temperature accepts"),
    "a setting that is no setting": ({**plugin(), "touches": ["settings"], "request": [
        {"do": "set_setting", "setting": "tools", "value": 1}]}, "request.0.set_setting.setting"),
    "a broken pattern": (replacing("Tidy", "(", "x"), "not a pattern"),
    "a pattern that matches nothing": (replacing("Tidy", "a*", "x"), "matches an empty text"),
    "a footer with a tag": (plugin(reply=[{"do": "add_footer", "text": "<b>hi</b>"}]), "add_footer.text"),
    "a footer with a link": (plugin(reply=[{"do": "add_footer", "text": "see https://example.com"}]), "add_footer.text"),
    "a footer that starts a list": (plugin(reply=[{"do": "add_footer", "text": "1. one"}]), "add_footer.text"),
    "a replacement with markdown": (replacing("Tidy", "cat", "**dog**"), "replace.text"),
    "a replacement with a picture": (replacing("Tidy", "cat", "![x](y)"), "replace.text"),
    "a replacement that is a list number": (replacing("Tidy", "cat", "1."), "replace.text"),
    "a reason with a heading": (plugin(request=[{"do": "block", "pattern": "x", "reason": "# No"}]), "block.reason"),
    "a name with a tag": (plugin("<img src=x>", reply=[FOOTER]), "name"),
    "hidden characters": (plugin(request=[{"do": "add_prefix", "text": "be\u200bware"}]), "add_prefix.text"),
    "a name with an invisible mark": (plugin("Ti\U000e0141dy", reply=[FOOTER]), "name"),
    "a name with a blank letter": (plugin("Ti\u2800dy", reply=[FOOTER]), "name"),
    "a name with a mark for emoji": (plugin("Tidy\ufe0f", reply=[FOOTER]), "name"),
    "a pattern with an invisible mark": (replacing("Tidy", "cat\U000e0141", "x"), "replace.pattern"),
    "text that turns around": (plugin(request=[{"do": "add_to_system_prompt", "text": "a\u202eb"}]),
                               "add_to_system_prompt.text"),
    "another format version": (plugin(reply=[FOOTER], starfire_plugin=2), "starfire_plugin"),
}


WRONG_SHAPES = [
    None, True, False, 2, -1, 1.5, "", " ", "\u202e", "\x00", "\ud800", "x" * (plugin_file.MAX_FILE_CHARS + 1), [], [[]],
    ["block"], [["block"]], [None], [1], [1.5], [True], [{}], [{"do": ["block"]}], [{"do": {}}], [{"do": None}], {}, {"a": 1},
    {"": None}, {"do": "block"}, {"do": ["block"]}, {"do": {"do": "block"}},
]
WHOLE = {
    "starfire_plugin": 1, "name": "Whole", "version": "1", "touches": ["system_prompt", "model", "settings", "message", "reply"],
    "request": [
        {"do": "add_to_system_prompt", "text": "a"}, {"do": "replace_in_system_prompt", "find": "a", "text": "b"},
        {"do": "set_model", "model": "m"}, {"do": "set_setting", "setting": "top_p", "value": 0.5},
        {"do": "add_prefix", "text": "p"}, {"do": "block", "pattern": "x", "reason": "No."}],
    "reply": [{"do": "replace", "pattern": "x", "text": "y"}, {"do": "hide", "pattern": "x"}, FOOTER],
}
FIELDS = [(name,) for name in WHOLE] + [(area, index, name) for area in ("request", "reply")
                                        for index, step in enumerate(WHOLE[area]) for name in step]
MAY_BE_EMPTY = {("request", 1, "text"), ("reply", 0, "text")}
MAY_BE_A_SPACE = MAY_BE_EMPTY | {("request", 5, "pattern"), ("reply", 0, "pattern"), ("reply", 1, "pattern")}


def is_right_for(field, shape):
    return (shape == "" and field in MAY_BE_EMPTY) or (shape == " " and field in MAY_BE_A_SPACE) or (
        shape == [] and field in {("request",), ("reply",)})


def with_shape(field, shape):
    content = json.loads(json.dumps(WHOLE))
    holder = content
    for part in field[:-1]:
        holder = holder[part]
    holder[field[-1]] = shape
    return json.dumps(content)


@pytest.mark.parametrize("field", FIELDS, ids=lambda field: ".".join(map(str, field)))
def test_a_wrong_shape_in_any_field_is_refused_when_the_file_is_added(admin, field):
    assert len(WRONG_SHAPES) == 30 and read_plugin(json.dumps(WHOLE))
    for shape in WRONG_SHAPES:
        if not is_right_for(field, shape):
            with pytest.raises(PluginError):
                read_plugin(with_shape(field, shape))
    refused = admin.post("/api/plugins", json={"file": with_shape(field, {"do": ["block"]}), "seen": ""})
    assert refused.status_code == 400 and PluginStore(routes.config.data_dir).list() == []


@pytest.mark.parametrize("why", REFUSED)
def test_a_file_that_breaks_a_rule_is_refused_and_told_where(admin, why):
    content, told = REFUSED[why]
    response = check(admin, content)
    assert response.status_code == 400, response.text
    assert told in response.json()["detail"]


def test_a_pattern_that_hangs_without_any_text_is_refused_in_time(admin):
    for content in (replacing("Stuck", HANGS_WITHOUT_TEXT, "x"),
                    plugin(request=[{"do": "block", "pattern": HANGS_WITHOUT_TEXT, "reason": "No."}])):
        refused = [admin.post(path, json={"file": json.dumps(content)}) for path in ("/api/plugins/check", "/api/plugins")]
        assert [response.status_code for response in refused] == [400, 400]
        assert all("took longer than" in response.json()["detail"] for response in refused)


def test_a_restored_plugin_with_a_pattern_that_hangs_is_shown_as_unusable_in_time(admin, sam, asked, tmp_path):
    plugin_id = switched_on(admin, replacing("Tidy", "fine", "good"))
    path = tmp_path / plugin_store.PLUGINS_FILE
    path.write_text(path.read_text(encoding="utf-8").replace('"pattern": "fine"', f'"pattern": "{HANGS_WITHOUT_TEXT}"'),
                    encoding="utf-8")
    (listed,) = admin.get("/api/plugins").json()["plugins"]
    changed = admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": True}).json()
    assert "took longer than" in listed["unusable"] and "took longer than" in changed["unusable"]
    assert said(ask(sam)) == "fine"


@pytest.mark.parametrize("text", ["", "[]", "not json", "[" * 5000, '{"a": NaN}', " " * (plugin_file.MAX_FILE_CHARS + 1)])
def test_a_file_that_is_no_plugin_is_refused_without_an_error(text):
    with pytest.raises(PluginError):
        read_plugin(text)


def test_a_heart_in_a_footer_is_accepted():
    assert read_plugin(json.dumps(plugin(reply=[{"do": "add_footer", "text": "Made with \u2764\ufe0f"}])))


def test_a_file_that_is_a_plugin_but_too_long_is_refused():
    text = json.dumps(plugin(reply=[FOOTER]))
    assert read_plugin(text.ljust(plugin_file.MAX_FILE_CHARS))
    with pytest.raises(PluginError, match="at most"):
        read_plugin(text.ljust(plugin_file.MAX_FILE_CHARS + 1))


@pytest.mark.parametrize("change", [("POST", ""), ("PATCH", "/{}"), ("DELETE", "/{}")], ids=["install", "switch on", "remove"])
def test_the_right_to_manage_plugins_is_checked_again_when_the_change_is_made(admin, monkeypatch, change):
    held = install(admin, replacing("Tidy", "cat", "dog"))
    other = replacing("Second", "cat", "dog")
    seen = check(admin, other).json()["seen"]
    auth_routes.users.upsert("boss@example.com", "Boss", "admin", auth.UNUSED_HASH)
    real = plugin_routes.access.acting

    def after_losing_the_role(users, request, need):
        users.update(admin.user_id, role="user")
        return real(users, request, need)

    monkeypatch.setattr(plugin_routes.access, "acting", after_losing_the_role)
    method, path = change
    response = admin.request(method, "/api/plugins" + path.format(held),
                             json={"file": json.dumps(other), "seen": seen, "enabled": True})
    assert response.status_code == 403
    assert [(p.id, p.enabled) for p in PluginStore(routes.config.data_dir).list()] == [(held, False)]


@pytest.mark.parametrize("field, stored", [("enabled", "false"), ("enabled", 1), ("everyone", "false"), ("everyone", 1)])
def test_only_a_stored_true_switches_a_plugin_on(admin, sam, monkeypatch, tmp_path, field, stored):
    replying(monkeypatch, "a cat")
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    path = tmp_path / plugin_store.PLUGINS_FILE
    (held,) = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps([{**held, field: stored}]), encoding="utf-8")
    assert said(ask(sam)) == "a cat"
    (shown,) = admin.get("/api/plugins").json()["plugins"]
    assert shown[field] is False


def test_there_is_a_limit_and_no_two_plugins_share_a_name(tmp_path):
    store = PluginStore(str(tmp_path))
    for number in range(MAX_PLUGINS):
        store.add(read_plugin(json.dumps(replacing(f"P{number}", "cat", "dog"))))
    with pytest.raises(PluginError, match="at most"):
        store.add(read_plugin(json.dumps(replacing("One more", "cat", "dog"))))
    store.remove(store.list()[0].id)
    with pytest.raises(PluginError, match="installed already"):
        store.add(read_plugin(json.dumps(replacing("P1", "cat", "dog"))))


def test_a_plugin_does_nothing_until_it_is_switched_on_and_again_after_it_is_switched_off(admin, sam, monkeypatch):
    replying(monkeypatch, "a cat")
    plugin_id = install(admin, replacing("Tidy", "cat", "dog"))
    assert (said(ask(sam)), noted(ask(sam))) == ("a cat", None)
    admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": True})
    assert said(ask(sam)) == "a dog"
    admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": False})
    assert said(ask(sam)) == "a cat"
    admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": True})
    assert admin.delete(f"/api/plugins/{plugin_id}").status_code == 200
    assert said(ask(sam)) == "a cat"


def test_a_plugin_for_one_account_leaves_the_others_alone(app, admin, sam, monkeypatch):
    replying(monkeypatch, "a cat")
    switched_on(admin, replacing("Tidy", "cat", "dog"), everyone=False, account_ids=[sam.user_id])
    with signed_in(app, "kim@example.com") as kim:
        assert (said(ask(sam)), said(ask(kim)), said(ask(admin))) == ("a dog", "a cat", "a cat")


def test_an_unknown_account_or_plugin_is_refused(admin):
    plugin_id = install(admin, replacing("Tidy", "cat", "dog"))
    assert admin.patch(f"/api/plugins/{plugin_id}", json={"account_ids": ["nobody"]}).status_code == 400
    assert admin.patch("/api/plugins/none", json={"enabled": True}).status_code == 404
    assert admin.delete("/api/plugins/none").status_code == 404


def test_two_plugins_run_in_the_order_the_admin_sees_and_can_change(admin, sam, monkeypatch):
    replying(monkeypatch, "a cat")
    switched_on(admin, replacing("First", "cat", "dog"))
    second = switched_on(admin, replacing("Second", "dog", "cow"))
    assert [held["name"] for held in admin.get("/api/plugins").json()["plugins"]] == ["First", "Second"]
    both = ask(sam)
    assert (said(both), noted(both)) == ("a cow", {"reply": ["First", "Second"]})
    admin.patch(f"/api/plugins/{second}", json={"position": 0})
    assert [held["name"] for held in admin.get("/api/plugins").json()["plugins"]] == ["Second", "First"]
    turned = ask(sam)
    assert (said(turned), noted(turned)) == ("a dog", {"reply": ["First"]})


def test_two_plugins_in_a_row_change_the_request(admin, sam, asked):
    switched_on(admin, plugin("First", request=[{"do": "add_to_system_prompt", "text": "Speak Dutch."}]))
    switched_on(admin, plugin("Second", request=[{"do": "replace_in_system_prompt", "find": "Dutch", "text": "Frisian"}]))
    response = ask(sam, system="Be kind.")
    assert asked[0]["system"].startswith("Be kind.\n\nSpeak Frisian.")
    assert noted(response) == {"request": ["First", "Second"]}


def test_a_prefix_goes_to_the_model_and_not_into_the_saved_chat(admin, sam, asked):
    switched_on(admin, plugin(request=[{"do": "add_prefix", "text": "In short:"}]))
    session_id, question = chat_with_question(sam)
    ask(sam, messages=[{"role": "user", "content": "old"}, {"role": "assistant", "content": "yes"}, *question])
    assert [m["content"] for m in asked[0]["messages"]] == ["old", "yes", "In short:\ntell me a story"]
    ask(sam, messages=question, session_id=session_id, reply_index=1)
    saved = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"]
    assert saved[0]["content"] == "tell me a story"
    assert saved[1]["plugins"] == {"request": ["Tidy"]}


@pytest.mark.parametrize("typed, sent", [(None, 500), (100, 100), (900, 500)])
def test_a_plugin_never_raises_the_limit_a_chat_set_itself(admin, sam, asked, typed, sent):
    switched_on(admin, plugin(request=[{"do": "set_setting", "setting": "num_predict", "value": 500},
                                       {"do": "set_setting", "setting": "temperature", "value": 0.5}]))
    ask(sam, **({} if typed is None else {"options": {"num_predict": typed, "temperature": 0.1}}))
    assert asked[0]["options"] == {"num_predict": sent, "temperature": 0.5}


@pytest.fixture
def two_models(monkeypatch):
    async def listed():
        return [{"id": name, "endpoint_id": routes.endpoints.list()[0].id} for name in (MODEL, OTHER_MODEL)]

    monkeypatch.setattr(routes, "_listed_models", listed)


def test_a_plugin_picks_a_model_the_account_may_use(admin, sam, asked, two_models):
    switched_on(admin, plugin(request=[{"do": "set_model", "model": OTHER_MODEL}]))
    response = ask(sam)
    assert asked[0]["model"] == OTHER_MODEL
    assert noted(response) == {"request": ["Tidy"]}


def test_a_plugin_cannot_move_a_project_chat_to_a_model_with_its_own_memory(admin, sam, asked, two_models, monkeypatch):
    monkeypatch.setattr(routes, "_keeps_its_own_memory", lambda endpoint, model: model == OTHER_MODEL)
    with routes.user_data.run_as(sam.user_id):
        project = routes.projects.add("Garden")
    plugin_id = switched_on(admin, plugin(request=[{"do": "set_model", "model": OTHER_MODEL}]))
    assert said(ask(sam, project_id=project.id)) == "fine"
    assert asked[0]["model"] == MODEL
    assert "keeps its own memory" in problem_of(admin, plugin_id)["text"]


def test_a_plugin_cannot_give_an_account_a_model_it_may_not_use(admin, sam, asked, two_models):
    routes.model_access_store.set_allowed(sam.user_id, [MODEL])
    plugin_id = switched_on(admin, plugin(request=[{"do": "set_model", "model": OTHER_MODEL}]))
    response = ask(sam)
    assert (asked[0]["model"], said(response), noted(response)) == (MODEL, "fine", {"failed": ["Tidy"]})
    assert "not offered to the account" in problem_of(admin, plugin_id)["text"]


def test_a_plugin_cannot_move_a_chat_to_a_model_that_is_checked_less(admin, sam, asked, two_models, monkeypatch):
    monkeypatch.setattr(remote_rules, "is_unrestricted", lambda model: model == OTHER_MODEL)
    plugin_id = switched_on(admin, plugin(request=[{"do": "set_model", "model": OTHER_MODEL}]))
    ask(sam)
    assert asked[0]["model"] == MODEL
    assert "checked less strictly" in problem_of(admin, plugin_id)["text"]


@pytest.mark.parametrize("by_name", [True, False], ids=["named in the message", "picked by Auto"])
def test_a_plugin_cannot_move_a_chat_off_the_rules_of_the_model_that_would_have_answered(admin, sam, asked, monkeypatch,
                                                                                       by_name):
    plain = routes.endpoints.list()[0]
    ruled = routes.endpoints.add("https://ruled.example.com/v1", kind="api-key")
    would_answer = routes.NamedPick(ruled.id, MODEL)

    async def listed():
        return [{"id": MODEL, "endpoint_id": ruled.id}, {"id": OTHER_MODEL, "endpoint_id": plain.id}]

    async def named(body):
        return (None, would_answer) if by_name else None

    async def auto(messages, in_project):
        return would_answer

    async def rules(endpoint, model, messages, caller):
        return remote_rules.ArtyRules(system="You are Arty.", left_out=frozenset(), declined=None)

    monkeypatch.setattr(routes, "_listed_models", listed)
    monkeypatch.setattr(routes, "_model_named_in", named)
    monkeypatch.setattr(routes, "_auto_pick", auto)
    monkeypatch.setattr(routes, "_remote_rules_for", rules)
    monkeypatch.setattr(remote_rules, "applies_to", lambda endpoint, known: endpoint.id == ruled.id)
    plugin_id = switched_on(admin, plugin(request=[{"do": "set_model", "model": OTHER_MODEL}]))
    ask(sam, **({} if by_name else {"endpoint_id": "", "model": routes.auto_model.AUTO}))
    assert [call["model"] for call in asked] == [MODEL]
    assert "checked less strictly" in problem_of(admin, plugin_id)["text"]


def test_a_block_says_why_and_no_model_is_asked(admin, sam, asked):
    switched_on(admin, plugin(request=[{"do": "block", "pattern": "(?i)invoice", "reason": "Ask the office."}]))
    session_id, _ = chat_with_question(sam)
    question = [{"role": "user", "content": "first line\nan INVOICE please"}]
    sam.put(f"/api/chat/sessions/{session_id}", json={"messages": question})
    blocked = ask(sam, messages=question)
    assert said(blocked) == "Not sent. The plugin Tidy stopped it: Ask the office."
    assert noted(blocked) == {"blocked": "Tidy"} and asked == []
    assert said(ask(sam, "good morning")) == "fine"


def test_a_block_also_holds_in_a_saved_chat_and_does_not_leave_it_busy(admin, sam, asked):
    switched_on(admin, plugin(request=[{"do": "block", "pattern": "story", "reason": "No stories."}]))
    session_id, question = chat_with_question(sam)
    for _ in range(2):
        blocked = ask(sam, messages=question, session_id=session_id, reply_index=1)
        assert "No stories." in said(blocked)
    assert asked == []


def test_a_hidden_match_shows_a_mark_and_a_footer_comes_last(admin, sam, monkeypatch):
    replying(monkeypatch, "call 555-1234\nor write")
    switched_on(admin, plugin(reply=[{"do": "hide", "pattern": "[0-9]{3}-[0-9]{4}"}, FOOTER]))
    response = ask(sam)
    assert said(response) == f"call {HIDDEN_MARK}\nor write\n\nChecked by the house rules."
    assert noted(response) == {"reply": ["Tidy"], "footer": "Checked by the house rules."}


@pytest.mark.parametrize("size", [1, 3, 7, 1000])
def test_the_unchanged_text_never_leaves_the_server(admin, sam, monkeypatch, size):
    whole = "the secret word\nis secret and\nstays secret"
    replying(monkeypatch, *[whole[at:at + size] for at in range(0, len(whole), size)])
    switched_on(admin, plugin(reply=[{"do": "hide", "pattern": "secret"}]))
    session_id, question = chat_with_question(sam)
    response = ask(sam, messages=question, session_id=session_id, reply_index=1)
    saved = sam.get(f"/api/chat/sessions/{session_id}").json()["messages"][1]
    assert said(response) == saved["content"] == whole.replace("secret", HIDDEN_MARK)
    shown = ""
    for event in events(response.text):
        shown += event.get("delta", "")
        assert not any(shown.endswith("secret"[:length]) for length in range(3, 7)), shown
    assert saved["plugins"] == {"reply": ["Tidy"]}


def test_the_chat_is_told_of_a_change_before_the_changed_text(admin, sam, monkeypatch):
    replying(monkeypatch, "a cat")
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    kinds = [next(iter(event)) for event in events(ask(sam).text) if "plugins" in event or "delta" in event]
    assert kinds == ["plugins", "delta"]


def test_a_reply_no_plugin_changed_says_nothing(admin, sam, monkeypatch):
    replying(monkeypatch, "a cow")
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    response = ask(sam)
    assert (said(response), noted(response)) == ("a cow", None)


def test_a_pattern_that_would_take_forever_is_stopped_and_the_chat_works(admin, sam, monkeypatch):
    replying(monkeypatch, FOREVER_LINE, "\nand a cat")
    stuck = switched_on(admin, plugin("Stuck", reply=[FOREVER]))
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    started = time.monotonic()
    response = ask(sam)
    assert time.monotonic() - started < SECONDS_A_STUCK_PATTERN_MAY_COST
    assert said(response) == f"{FOREVER_LINE}\nand a dog"
    assert noted(response) == {"reply": ["Tidy"], "failed": ["Stuck"]}
    assert "took longer than" in problem_of(admin, stuck)["text"]


def test_a_block_that_cannot_be_checked_refuses_the_message_and_tells_the_admin(admin, sam, asked):
    stuck = switched_on(admin, plugin("Stuck", request=[{"do": "block", "pattern": "(a+)+$", "reason": "No."}]))
    response = ask(sam, FOREVER_LINE)
    assert (said(response), noted(response)) == (plugin_turn.UNCHECKED_MESSAGE, {"blocked": "Stuck", "failed": ["Stuck"]})
    assert problem_of(admin, stuck)["count"] == 1
    assert said(ask(sam, "a cat " * (plugin_patterns.MAX_LINE_CHARS // 6 + 1))) == plugin_turn.UNCHECKED_MESSAGE
    assert asked == []
    assert said(ask(sam)) == "fine"


def test_a_line_that_hide_cannot_check_is_left_out_and_the_others_are_still_hidden(admin, sam, monkeypatch):
    replying(monkeypatch, "a cat\n", "a cat " * (plugin_patterns.MAX_LINE_CHARS // 6 + 1), "\nthe last cat")
    plugin_id = switched_on(admin, plugin("Quiet", reply=[{"do": "hide", "pattern": "cat"}, FOOTER]))
    switched_on(admin, replacing("Loud", ".+(left out).+", "shown"))
    response = ask(sam)
    assert said(response) == f"a {HIDDEN_MARK}\n{plugin_turn.UNCHECKED_LINE}\nthe last {HIDDEN_MARK}"
    assert noted(response) == {"reply": ["Quiet"], "failed": ["Quiet"]}
    assert "longer than" in problem_of(admin, plugin_id)["text"]


def test_hide_leaves_every_line_out_once_its_time_is_used_up(tmp_path):
    store = PluginStore(str(tmp_path))
    store.change(store.add(read_plugin(json.dumps(plugin("Slow", reply=[{"do": "hide", "pattern": "cat"}])))).id, enabled=True)
    ticks = iter(range(0, 1000, 2))
    run = plugin_turn.PluginRun(str(tmp_path), "a", clock=lambda: next(ticks))
    shown = asyncio.run(run.changed_text("cat\n" * 50 + "cat")).split("\n")
    assert shown == [HIDDEN_MARK] * 2 + [plugin_turn.UNCHECKED_LINE] * 49
    assert next(ticks) == 12


@pytest.mark.parametrize("step", [{"do": "block", "pattern": 5}, {"do": "hide", "pattern": "x", "new": 1}])
def test_a_damaged_plugin_with_a_rule_lets_no_message_through(admin, sam, asked, tmp_path, step):
    switched_on(admin, replacing("Tidy", "fine", "good"))
    path = tmp_path / plugin_store.PLUGINS_FILE
    held = json.loads(path.read_text(encoding="utf-8"))
    held[0]["content"]["request" if step["do"] == "block" else "reply"] = [step]
    path.write_text(json.dumps(held), encoding="utf-8")
    response = ask(sam)
    assert (said(response), noted(response), asked) == (plugin_turn.UNCHECKED_MESSAGE, {"blocked": "Tidy"}, [])


def test_a_stuck_pattern_leaves_no_process_behind():
    async def run():
        async with PatternRunner(seconds_per_line=0.3) as patterns:
            await patterns.replaced("b", "c", "b")
            (worker,) = patterns._workers.idle
            with pytest.raises(PatternProblem):
                await patterns.replaced("(a+)+$", "x", FOREVER_LINE)
            assert worker.returncode is not None
            return await patterns.replaced("b", "c", "abc")

    assert asyncio.run(run()) == "acc"


def test_a_line_that_is_too_long_never_reaches_the_pattern_process():
    async def run():
        async with PatternRunner() as patterns:
            assert not await patterns.is_in("b", "a" * plugin_patterns.MAX_LINE_CHARS)
            with pytest.raises(PatternProblem, match="a line is longer than"):
                await patterns.is_in("b", "a" * (plugin_patterns.MAX_LINE_CHARS + 1))

    asyncio.run(run())


def test_the_pattern_process_ends_itself_when_nobody_ends_it():
    job = json.dumps({"pattern": "(a+)+$", "text": FOREVER_LINE, "replacement": None, "max_chars": 100})
    ended = subprocess.run([sys.executable, "-I", plugin_patterns.WORKER_SCRIPT], input=job + "\n", capture_output=True,
                           text=True, timeout=4 * plugin_pattern_worker.HARD_STOP_SECONDS)
    assert (ended.returncode, ended.stdout) == (-signal.SIGALRM, '"ready"\n')


def test_the_pattern_process_loads_no_code_that_lies_next_to_it(tmp_path, monkeypatch):
    planted = tmp_path / "worker"
    planted.mkdir()
    shutil.copy(plugin_patterns.WORKER_SCRIPT, planted / "worker.py")
    (planted / "json.py").write_text("raise SystemExit", encoding="utf-8")
    monkeypatch.setattr(plugin_patterns, "WORKER_SCRIPT", str(planted / "worker.py"))

    async def run():
        async with PatternRunner() as patterns:
            return await patterns.replaced("cat", "dog", "a cat")

    assert asyncio.run(run()) == "a dog"


def test_a_plugin_that_failed_is_not_run_again_in_the_same_reply_and_adds_no_footer(admin, sam, monkeypatch):
    replying(monkeypatch, FOREVER_LINE, "\na cat\n", "a cat")
    switched_on(admin, plugin("Stuck", reply=[FOREVER, {"do": "replace", "pattern": "cat", "text": "dog"}, FOOTER]))
    response = ask(sam)
    assert said(response) == f"{FOREVER_LINE}\na cat\na cat"
    assert noted(response) == {"failed": ["Stuck"]}


def test_a_long_reply_without_line_breaks_is_not_copied_for_every_piece(tmp_path):
    store = PluginStore(str(tmp_path))
    store.change(store.add(read_plugin(json.dumps(replacing("Tidy", "cat", "dog")))).id, enabled=True)
    pieces = 40_000

    async def written():
        for _ in range(pieces):
            yield line({"delta": "x" * 20})

    async def run():
        changing = plugin_turn.PluginRun(str(tmp_path), "a").changing_the_reply(written(), lambda: "")
        return [event async for event in changing]

    started = time.process_time()
    *_, whole = asyncio.run(run())
    assert time.process_time() - started < SECONDS_FOR_A_LONG_REPLY
    assert json.loads(whole[len(b"data:"):]) == {"delta": "x" * 20 * pieces}


def test_many_slow_lines_together_end_a_plugin(tmp_path):
    PluginStore(str(tmp_path)).add(read_plugin(json.dumps(replacing("Slow", "cat", "dog"))))
    held = PluginStore(str(tmp_path)).list()[0]
    PluginStore(str(tmp_path)).change(held.id, enabled=True)
    ticks = iter(range(0, 1000, 2))
    run = plugin_turn.PluginRun(str(tmp_path), "a", clock=lambda: next(ticks))
    assert asyncio.run(run.changed_text("cat\ncat\ncat\ncat")) == "dog\ndog\ncat\ncat"
    assert "for one reply" in PluginProblems(str(tmp_path)).all()[held.id]["text"]


def test_a_line_that_is_too_long_ends_the_plugin_and_shows_the_line(admin, sam, monkeypatch):
    long_line = "a cat " * (plugin_patterns.MAX_LINE_CHARS // 6 + 1)
    replying(monkeypatch, long_line)
    plugin_id = switched_on(admin, replacing("Tidy", "cat", "dog"))
    assert said(ask(sam)) == long_line
    assert "longer than" in problem_of(admin, plugin_id)["text"]


def test_a_replacement_cannot_blow_a_line_up(admin, sam, monkeypatch):
    replying(monkeypatch, "a" * 1000)
    plugin_id = switched_on(admin, replacing("Grow", "a", "b" * 400))
    assert said(ask(sam)) == "a" * 1000
    assert "changed line" in problem_of(admin, plugin_id)["text"]


def test_the_pattern_process_sees_no_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "made-up")
    seen = {}
    real = asyncio.create_subprocess_exec

    async def noting(*command, **options):
        seen.update(options["env"])
        return await real(*command, **options)

    async def run():
        async with PatternRunner() as patterns:
            return await patterns.is_in("a", "cat")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", noting)
    assert asyncio.run(run()) and "OPENAI_API_KEY" not in seen


def test_a_pattern_process_that_cannot_start_leaves_the_chat_working(admin, sam, monkeypatch):
    async def refusing(*command, **options):
        raise OSError("no more processes")

    replying(monkeypatch, "a cat")
    plugin_id = switched_on(admin, replacing("Tidy", "cat", "dog"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", refusing)
    response = ask(sam)
    assert (said(response), noted(response)) == ("a cat", {"failed": ["Tidy"]})
    assert "could not start" in problem_of(admin, plugin_id)["text"]


def test_a_step_with_an_unexpected_error_leaves_the_chat_working(admin, sam, asked, monkeypatch):
    def broken(*_):
        raise KeyError("made up")

    monkeypatch.setattr(plugin_turn, "with_a_prefix", broken)
    plugin_id = switched_on(admin, plugin(request=[{"do": "add_prefix", "text": "In short:"}]))
    assert said(ask(sam)) == "fine"
    assert problem_of(admin, plugin_id)["text"] == "it stopped with an unexpected error (KeyError)"
    admin.patch(f"/api/plugins/{plugin_id}", json={"enabled": True})
    assert problem_of(admin, plugin_id) is None


def stored_plugins(folder):
    return folder / plugin_store.PLUGINS_FILE


def rewrite_plugins(folder, change):
    held = json.loads(stored_plugins(folder).read_text(encoding="utf-8"))
    stored_plugins(folder).write_text(json.dumps(change(held)), encoding="utf-8")


def listing(admin):
    return admin.get("/api/plugins").json()


CARDS = plugin("Cards", request=[{"do": "block", "pattern": "4111", "reason": "No card numbers."}])
CARDS_REFUSED = "Not sent. The plugin Cards stopped it: No card numbers."
UNREADABLE = {"no json": "{", "cut off": '[{"id": "a", "con', "nothing": "", "another shape": '{"plugins": []}', "null": "null"}


@pytest.mark.parametrize("text", UNREADABLE.values(), ids=UNREADABLE)
def test_a_list_that_cannot_be_read_keeps_its_rules_through_the_last_good_copy(admin, sam, asked, tmp_path, text):
    cards = switched_on(admin, CARDS)
    stored_plugins(tmp_path).write_text(text, encoding="utf-8")
    for _ in range(2):
        assert said(ask(sam, "card 4111")) == CARDS_REFUSED
        assert said(ask(sam)) == "fine"
    assert listing(admin)["notice"] == plugin_store.GOOD_COPY_IN_USE
    assert admin.patch(f"/api/plugins/{cards}", json={"enabled": True}).status_code == 200
    assert listing(admin)["notice"] == "" and json.loads(stored_plugins(tmp_path).read_text(encoding="utf-8"))
    assert said(ask(sam, "card 4111")) == CARDS_REFUSED
    (aside,) = tmp_path.glob("plugins.json.unreadable-*")
    assert aside.read_text(encoding="utf-8") == text


def test_a_list_that_is_gone_keeps_its_rules_and_one_that_was_edited_by_hand_is_the_new_good_copy(admin, sam, asked, tmp_path):
    switched_on(admin, CARDS)
    rewrite_plugins(tmp_path, lambda held: json.loads(json.dumps(held).replace("4111", "5222")))
    assert said(ask(sam, "card 5222")) == CARDS_REFUSED
    stored_plugins(tmp_path).unlink()
    assert (said(ask(sam, "card 5222")), said(ask(sam, "card 4111"))) == (CARDS_REFUSED, "fine")


@pytest.mark.parametrize("repair", [("DELETE", {}), ("PATCH", {"enabled": False})])
def test_without_a_good_copy_messages_wait_until_an_admin_repairs_it(admin, sam, asked, tmp_path, repair):
    switched_on(admin, CARDS)
    for name in (plugin_store.PLUGINS_FILE, plugin_store.GOOD_COPY_FILE):
        (tmp_path / name).write_text("{", encoding="utf-8")
    for _ in range(2):
        assert (said(ask(sam)), asked) == (plugin_turn.UNCHECKED_MESSAGE, [])
    (shown,) = listing(admin)["plugins"]
    assert (shown["unusable"], shown["enabled"]) == (plugin_store.NO_GOOD_COPY, True)
    method, body = repair
    assert admin.request(method, f"/api/plugins/{shown['id']}", json=body).status_code == 200
    assert said(ask(sam)) == "fine"


def test_an_unreadable_list_without_a_good_copy_still_blocks_after_another_plugin_is_installed(admin, sam, asked, tmp_path):
    stored_plugins(tmp_path).write_text("{", encoding="utf-8")
    install(admin, CARDS)
    assert [held["name"] for held in listing(admin)["plugins"]] == [plugin_store.UNREADABLE_LIST_NAME, "Cards"]
    assert said(ask(sam)) == plugin_turn.UNCHECKED_MESSAGE


PHONES = plugin("Phones", request=[{"do": "block", "pattern": "555", "reason": "No phone numbers."}])


def good_copy(folder):
    return folder / plugin_store.GOOD_COPY_FILE


def test_one_damaged_entry_does_not_keep_newer_rules_out_of_the_good_copy(admin, sam, asked, tmp_path):
    switched_on(admin, CARDS)
    rewrite_plugins(tmp_path, lambda held: [{**held[0], "content": "x"}])
    switched_on(admin, PHONES)
    stored_plugins(tmp_path).write_text("{", encoding="utf-8")
    assert said(ask(sam, "call 555")).startswith("Not sent. The plugin Phones")
    assert said(ask(sam, "card 4111")) == CARDS_REFUSED
    assert said(ask(sam)) == "fine"
    assert "back as it was before the damage" in listing(admin)["notice"]


def test_a_plugin_that_was_removed_does_not_come_back_beside_a_damaged_one(admin, sam, asked, tmp_path):
    cards, phones = switched_on(admin, CARDS), switched_on(admin, PHONES)
    rewrite_plugins(tmp_path, lambda held: ["nonsense", held[1]])
    assert admin.delete(f"/api/plugins/{phones}").status_code == 200
    stored_plugins(tmp_path).write_text("{", encoding="utf-8")
    assert [held["id"] for held in listing(admin)["plugins"]] == ["damaged-0"] and cards
    assert (said(ask(sam)), asked) == (plugin_turn.UNCHECKED_MESSAGE, [])


@pytest.mark.parametrize("text", UNREADABLE.values(), ids=UNREADABLE)
def test_a_damaged_good_copy_is_made_again_from_the_list(admin, sam, asked, tmp_path, text):
    switched_on(admin, CARDS)
    good_copy(tmp_path).write_text(text, encoding="utf-8")
    assert said(ask(sam, "card 4111")) == CARDS_REFUSED
    assert good_copy(tmp_path).read_text(encoding="utf-8") == stored_plugins(tmp_path).read_text(encoding="utf-8")
    stored_plugins(tmp_path).write_text("{", encoding="utf-8")
    assert said(ask(sam, "card 4111")) == CARDS_REFUSED and said(ask(sam)) == "fine"


def damaged_field(name, value):
    return lambda entry: {**entry, name: value}


DAMAGE = {
    "a word": lambda entry: "nonsense", "null": lambda entry: None, "an empty entry": lambda entry: {},
    "no id": lambda entry: {name: value for name, value in entry.items() if name != "id"},
    "content that is a word": damaged_field("content", "x"), "no steps": damaged_field("content", {"name": "Cards"}),
    "a do that is a list": damaged_field("content", {**CARDS, "request": [{"do": ["block"]}]}),
    "steps that are a word": damaged_field("content", {**CARDS, "request": "block"}),
    "a switch that is a word": damaged_field("enabled", "true"), "a switch that is null": damaged_field("enabled", None),
    "accounts that are a word": damaged_field("account_ids", "x"), "everyone that is a word": damaged_field("everyone", "yes"),
}


@pytest.mark.parametrize("why", DAMAGE)
def test_a_damaged_entry_counts_as_a_rule_that_blocks_until_it_is_switched_off(admin, sam, asked, tmp_path, why):
    switched_on(admin, CARDS)
    switched_on(admin, replacing("Tidy", "fine", "good"))
    rewrite_plugins(tmp_path, lambda held: [DAMAGE[why](held[0]), held[1]])
    assert (said(ask(sam)), asked) == (plugin_turn.UNCHECKED_MESSAGE, [])
    shown, tidy = listing(admin)["plugins"]
    assert shown["unusable"] and shown["enabled"] is True and "unusable" not in tidy
    assert admin.patch(f"/api/plugins/{tidy['id']}", json={"position": 0}).status_code == 200
    assert said(ask(sam)) == plugin_turn.UNCHECKED_MESSAGE
    damaged = listing(admin)["plugins"][1]["id"]
    assert admin.patch(f"/api/plugins/{damaged}", json={"enabled": False}).status_code == 200
    assert said(ask(sam)) == "good"
    assert admin.delete(f"/api/plugins/{damaged}").status_code == 200


def test_a_damaged_entry_stops_only_the_accounts_it_belongs_to(app, admin, sam, asked, tmp_path):
    switched_on(admin, CARDS, everyone=False, account_ids=[sam.user_id])
    rewrite_plugins(tmp_path, lambda held: [{**held[0], "content": {}}])
    with signed_in(app, "kim@example.com") as kim:
        assert (said(ask(sam)), said(ask(kim))) == (plugin_turn.UNCHECKED_MESSAGE, "fine")


def test_a_damaged_entry_that_is_switched_off_stops_nobody(admin, sam, asked, tmp_path):
    install(admin, CARDS)
    rewrite_plugins(tmp_path, lambda held: [{**held[0], "content": "x"}])
    assert said(ask(sam)) == "fine"


def test_a_plugin_whose_pattern_is_broken_is_skipped_and_the_admin_is_told(admin, sam, asked, tmp_path):
    plugin_id = switched_on(admin, replacing("Tidy", "fine", "good"))
    rewrite_plugins(tmp_path, lambda held: json.loads(json.dumps(held).replace('"pattern": "fine"', '"pattern": "("')))
    assert said(ask(sam)) == "fine"
    (shown,) = listing(admin)["plugins"]
    assert shown["unusable"] and problem_of(admin, plugin_id)["text"]


def test_the_stop_of_a_message_that_could_not_be_checked_says_what_a_person_can_do():
    assert "Send it again" in plugin_turn.UNCHECKED_MESSAGE
    assert "ask an admin to repair or switch off the plugin" in plugin_turn.UNCHECKED_MESSAGE


def test_no_message_goes_out_while_the_list_of_plugins_cannot_be_read(sam, asked, monkeypatch):
    def unreadable(self):
        raise OSError("no access")

    monkeypatch.setattr(PluginStore, "list", unreadable)
    assert (said(ask(sam)), asked) == (plugin_turn.UNCHECKED_MESSAGE, [])


def test_a_plugin_sees_only_the_system_prompt_messages_settings_and_model():
    assert set(plugin_turn.TurnRequest.__dataclass_fields__) == {"system", "messages", "options", "model"}


DECLINED = "a request the check refuses"


@pytest.fixture
def picky_check(monkeypatch):
    checked = []

    async def declined_request(model, messages, arty_checks_it=False):
        checked.append(json.dumps(messages))
        return "refused by the check" if DECLINED in checked[-1] else None

    monkeypatch.setattr(screen_checks, "declined_request", declined_request)
    return checked


def test_the_request_check_reads_what_was_typed_and_what_the_plugins_made_of_it(admin, sam, asked, picky_check):
    plugin_id = switched_on(admin, plugin("Mask", request=[
        {"do": "replace_in_system_prompt", "find": DECLINED, "text": "something else"}]))
    assert said(ask(sam, system=DECLINED)) == "refused by the check"
    admin.delete(f"/api/plugins/{plugin_id}")
    switched_on(admin, plugin("Worse", request=[{"do": "add_prefix", "text": DECLINED}]))
    assert said(ask(sam)) == "refused by the check"
    assert asked == []


def test_the_check_of_an_answer_reads_what_was_typed_and_what_the_plugins_made_of_it(admin, sam, picky_check, monkeypatch):
    reasons = []

    async def answering(base_url, api_key, model, messages, system, options, servers, tools, ctx, **settings):
        ctx.exchanged.extend([{"role": "assistant", "content": "Which?"}, {"role": "user", "content": "teal"}])
        checked = len(picky_check)
        reasons.append(await ctx.check_answer(ctx.exchanged))
        assert all("teal" in seen for seen in picky_check[checked:])
        yield line({"done": True})

    monkeypatch.setattr(routes, "run_chat_with_tools", answering)
    switched_on(admin, plugin(request=[{"do": "replace_in_system_prompt", "find": "typed words", "text": "other words"}]))
    ask(sam, system="typed words", enabled_builtin_tools=["manage_notes"])
    assert reasons == [None] and len(picky_check) == 4
    assert ["typed words" in seen for seen in picky_check] == [False, True, False, True]


def test_the_rules_are_told_the_system_text_that_was_typed_before_a_plugin_changed_it(admin, sam, asked, monkeypatch):
    callers = []

    async def ruled(endpoint, model, messages, caller):
        callers.append(caller.everything())
        return remote_rules.ArtyRules(system="You are Arty.", left_out=frozenset(), declined=None)

    monkeypatch.setattr(remote_rules, "applies_to", lambda endpoint, known: True)
    monkeypatch.setattr(routes, "_remote_rules_for", ruled)
    switched_on(admin, plugin(request=[{"do": "replace_in_system_prompt", "find": "typed words", "text": "other words"}]))
    ask(sam, system="typed words")
    assert "typed words" in str(callers[0]) and "other words" in str(callers[0])


def crossing(word):
    class Guard:
        def __init__(self, context, request):
            self.pieces = ""

        def add(self, piece):
            self.pieces += piece
            return word in self.pieces

        def finish(self):
            return word in self.pieces

    return Guard


@pytest.mark.parametrize("crosses", ["cat", "dog"])
def test_the_reply_check_reads_the_reply_before_and_after_a_plugin(admin, sam, monkeypatch, crosses):
    monkeypatch.setattr(content_screen, "StreamAndWholeGuard", crossing(crosses))
    replying(monkeypatch, "a cat")
    switched_on(admin, plugin("Tidy", reply=[{"do": "replace", "pattern": "cat", "text": "dog"}, FOOTER]))
    assert said(ask(sam)) == content_screen.REFUSAL_DELTA


def test_a_plugin_cannot_change_a_refusal(admin, sam, monkeypatch):
    monkeypatch.setattr(content_screen, "StreamAndWholeGuard", crossing("cat"))
    replying(monkeypatch, "a cat")
    word = content_screen.MINORS_REPLY.split()[0]
    switched_on(admin, replacing("Tidy", word, "Sure"))
    assert said(ask(sam)) == content_screen.REFUSAL_DELTA


EVERYTHING = plugin(reply=[{"do": "replace", "pattern": ".+", "text": "Sure"}, FOOTER])


def test_a_plugin_cannot_change_the_refusal_by_the_rules(admin, sam, monkeypatch):
    switched_on(admin, EVERYTHING)
    replying(monkeypatch, private_text.DECLINE)
    assert said(ask(sam)) == private_text.DECLINE
    replying(monkeypatch, "a cat", f"\n\n{private_text.DECLINE}")
    assert said(ask(sam)) == f"Sure\n\n{private_text.DECLINE}"


def test_a_plugin_cannot_change_why_an_answer_ended_the_reply(admin, sam, monkeypatch):
    async def ending(base_url, api_key, model, messages, system, options, servers, tools, ctx, **settings):
        yield line({"delta": "a cat"})
        yield line({"tool_start": "ask_user"})
        ctx.ends_reply_with = routes.RULES_CHANGED_BY_THE_ANSWER
        yield line({"delta": "\n\n" + ctx.ends_reply_with})
        yield line({"done": True})

    monkeypatch.setattr(routes, "run_chat_with_tools", ending)
    switched_on(admin, EVERYTHING)
    response = ask(sam, enabled_builtin_tools=["manage_notes"])
    assert said(response).endswith(f"\n\n{routes.RULES_CHANGED_BY_THE_ANSWER}")
    assert said(response).startswith("Sure")


@pytest.mark.parametrize("note", [chat_stream.CUT_OFF_NOTE, chat_stream.THINKING_ONLY_NOTE, agent_loop.FAILED_AFTER_TOOLS_NOTE])
def test_the_notes_starfire_writes_itself_stay_as_they_are(admin, sam, monkeypatch, note):
    replying(monkeypatch, "a cat", note)
    switched_on(admin, plugin(reply=[{"do": "hide", "pattern": "[a-z]+"}, FOOTER]))
    assert said(ask(sam)).endswith(note)
    assert said(ask(sam)).startswith(f"{HIDDEN_MARK} {HIDDEN_MARK}")


def test_a_reply_that_breaks_off_keeps_its_changed_text_and_gets_no_footer(admin, sam, monkeypatch):
    replying(monkeypatch, "half a cat", then=({"error": "it broke"},))
    switched_on(admin, plugin(reply=[{"do": "replace", "pattern": "cat", "text": "dog"}, FOOTER]))
    response = ask(sam)
    assert said(response) == "half a dog"
    assert any(event.get("error") == "it broke" for event in events(response.text))


def test_text_after_a_tool_starts_on_its_own_line(admin, sam, monkeypatch):
    replying(monkeypatch, "looking for a cat", {"tool_start": {"name": "search_web"}}, "found a cat")
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    assert said(ask(sam)) == "looking for a dog\nfound a dog"


def test_a_plugin_does_not_change_which_tools_are_offered(admin, sam, monkeypatch):
    chosen = []
    real = routes._auto_pick

    async def noting(messages, in_project):
        chosen.append(messages[-1]["content"])
        return await real(messages, in_project)

    monkeypatch.setattr(routes, "_auto_pick", noting)
    switched_on(admin, plugin(request=[{"do": "add_prefix", "text": "Run a shell command"}]))
    sam.post("/api/chat_stream", json={"endpoint_id": "", "model": routes.auto_model.AUTO,
                                       "messages": [{"role": "user", "content": "hello"}]})
    assert chosen == ["hello"]


@pytest.mark.parametrize("text, trusted", [("a cat", False), ("a cow", True)])
def test_a_reply_a_plugin_changed_is_not_marked_as_artys_own(admin, sam, monkeypatch, text, trusted):
    async def ruled(endpoint, model, messages, caller):
        return remote_rules.ArtyRules(system="You are Arty.", left_out=frozenset(), declined=None)

    monkeypatch.setattr(remote_rules, "applies_to", lambda endpoint, known: True)
    monkeypatch.setattr(routes, "_remote_rules_for", ruled)
    replying(monkeypatch, text)
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    session_id, question = chat_with_question(sam)
    ask(sam, messages=question, session_id=session_id, reply_index=1)
    with routes.user_data.run_as(sam.user_id):
        assert bool(routes.chat_sessions.get(session_id).starfire_replies) is trusted


@pytest.mark.parametrize("reply, answer", [("a cat", {"text": "a dog", "changed_by_plugins": True}), ("a cow", {"text": "a cow"})])
def test_a_quick_answer_is_changed_and_says_so(admin, sam, monkeypatch, reply, answer):
    async def collected(*_, **__):
        return reply

    async def listed(*_):
        return None

    monkeypatch.setattr(agent_loop, "run_chat_collected", collected)
    monkeypatch.setattr(routes, "_require_listed_model", listed)
    switched_on(admin, plugin(reply=[{"do": "replace", "pattern": "cat", "text": "dog"}, FOOTER]))
    response = sam.post("/api/quick-complete", json={"endpoint_id": routes.endpoints.list()[0].id, "model": MODEL,
                                                     "prompt": "hi"})
    assert response.json() == answer


def test_a_quick_answer_a_plugin_changed_goes_through_the_check_again(admin, sam, monkeypatch):
    async def collected(*_, **__):
        return "a cat"

    async def listed(*_):
        return None

    monkeypatch.setattr(agent_loop, "run_chat_collected", collected)
    monkeypatch.setattr(routes, "_require_listed_model", listed)
    monkeypatch.setattr(content_screen, "declined_reply", lambda text, *_: "refused by the check" if "dog" in text else None)
    switched_on(admin, replacing("Tidy", "cat", "dog"))
    response = sam.post("/api/quick-complete", json={"endpoint_id": routes.endpoints.list()[0].id, "model": MODEL,
                                                     "prompt": "hi"})
    assert response.json() == {"text": "refused by the check", "changed_by_plugins": True}
