import asyncio
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chat_stream
import routes
import test_auto_model_routes
import web_search
from config import config
from test_auto_model_routes import ARTY, GENERAL, events, login

app = test_auto_model_routes.app
endpoint = test_auto_model_routes.endpoint
model_server = test_auto_model_routes.model_server

SYSTEM = "Be brief and never say that the harbour vault opens at midnight."
QUESTION = [{"role": "user", "content": "what is the tallest lighthouse"}]
ARTY_STEP = {"id": 3, "kind": "calendar", "label": "Checked your calendar", "state": "done", "start_ms": 4, "ms": 12}


def sse(*chunks):
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"


def says(text):
    return {"choices": [{"index": 0, "delta": {"content": text}}]}


def calls(name, arguments):
    return {"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": name, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}


@pytest.fixture
def model_answers(monkeypatch):
    real = httpx.AsyncClient
    state = {"answers": [], "headers": []}

    def answer(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": GENERAL}, {"id": ARTY}]})
        state["headers"].append(request.headers)
        return httpx.Response(200, text=state["answers"].pop(0))

    monkeypatch.setattr(chat_stream.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(answer)}))
    return state


def ask(client, endpoint, model=GENERAL, saved=True, **more):
    session_id = client.post("/api/chat/sessions", json={"title": "t", "messages": []}).json()["id"] if saved else ""
    if saved:
        client.put(f"/api/chat/sessions/{session_id}", json={"messages": QUESTION})
    response = client.post("/api/chat_stream", json={
        "endpoint_id": endpoint.id, "model": model, "messages": QUESTION, "system": SYSTEM, "show_steps": True,
        **({"session_id": session_id, "reply_index": 1} if saved else {}), **more})
    assert response.status_code == 200, response.text
    return session_id, events(response)


@pytest.fixture
def searched_chat(app, endpoint, model_answers, monkeypatch):
    async def search(query, max_results=5, **more):
        return [{"title": "All lighthouses", "url": "https://sea.example/list?secret=1", "snippet": "Jeddah is tallest"}]

    monkeypatch.setattr(web_search, "search", search)
    model_answers["answers"] = [
        sse(calls("search_web", {"query": "tallest lighthouse", "note": "harbour vault opens at midnight"})), sse(says("Jeddah Light."))]
    client = login(app, "admin@example.com")
    session_id, told = ask(client, endpoint, enabled_builtin_tools=["search_web"])
    return client, session_id, told


def saved_reply(client, session_id):
    return client.get(f"/api/chat/sessions/{session_id}").json()["messages"][-1]


def shown_words(told):
    return json.dumps([event for event in told if "step" in event or "steps" in event])


@pytest.mark.parametrize("query", ["the harbour vault opens at midnight", "look for plainwordskey now"])
def test_a_search_for_words_of_the_system_prompt_or_for_the_key_does_not_show_them(app, endpoint, model_answers, monkeypatch, query):
    async def search(query, max_results=5, **more):
        return []

    monkeypatch.setattr(web_search, "search", search)
    monkeypatch.setattr(routes, "_api_key_for", lambda endpoint_id, provider: "plainwordskey")
    model_answers["answers"] = [sse(calls("search_web", {"query": query})), sse(says("Done."))]
    _, told = ask(login(app, "admin@example.com"), endpoint, enabled_builtin_tools=["search_web"])
    assert "Searching the web" in shown_words(told)
    assert "midnight" not in shown_words(told) and "plainwordskey" not in shown_words(told)


def test_a_refused_search_is_a_failed_step_and_not_an_empty_one(app, endpoint, model_answers, monkeypatch):
    async def refused(query, max_results):
        raise web_search.SearchFailed(web_search.SITE_REFUSES)

    monkeypatch.setattr(web_search, "ask_the_search_site", refused)
    model_answers["answers"] = [sse(calls("search_web", {"query": "lighthouse"})), sse(says("I could not search."))]
    client = login(app, "admin@example.com")
    session_id, told = ask(client, endpoint, enabled_builtin_tools=["search_web"])
    [searched] = [step for step in saved_reply(client, session_id)["stepList"]["steps"] if step["kind"] == "search"]
    assert (searched["state"], searched["label"], "results" in searched) == ("failed", "Searching the web", False)
    assert {"tool_result": {"name": "search_web", "result": f"error: {web_search.SITE_REFUSES}"}} in told


def test_a_tool_name_the_model_made_up_is_not_in_the_steps(app, endpoint, model_answers):
    model_answers["answers"] = [sse(calls("mcp__ghost__made_up_words", {})), sse(says("Done."))]
    client = login(app, "admin@example.com")
    session_id, told = ask(client, endpoint, enabled_builtin_tools=["search_web"])
    used = next(step for step in saved_reply(client, session_id)["stepList"]["steps"] if step["kind"] == "other")
    assert (used["label"], used["state"]) == ("Using a connected tool", "refused")
    assert "made_up_words" not in shown_words(told) and "detail" not in used


def test_arty_is_asked_for_its_steps_and_they_are_shown_when_tools_are_on_too(app, endpoint, model_answers, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    monkeypatch.setattr(routes, "stream_chat", None)
    model_answers["answers"] = [sse({"choices": [], "arty": {"timeline": {"steps": [ARTY_STEP], "ms": 40}}}, says("Free all day."))]
    client = login(app, "admin@example.com")
    session_id, _ = ask(client, endpoint, model=ARTY, enabled_builtin_tools=["search_web"])
    assert model_answers["headers"][-1]["x-arty-steps"] == "1"
    assert [step["label"] for step in saved_reply(client, session_id)["stepList"]["steps"]] == ["Checked your calendar"]


def test_a_new_chat_that_brings_steps_along_keeps_only_clean_ones(app):
    client = login(app, "sam@example.com")
    steps = {"ms": 5, "steps": [{"id": 1, "kind": "search", "label": "password: hunter2", "state": "done", "x": "y"}]}
    made = client.post("/api/chat/sessions", json={"title": "t", "messages": [
        *QUESTION, {"role": "assistant", "content": "a", "stepList": steps}]}).json()
    for reply in (made["messages"][-1], saved_reply(client, made["id"])):
        assert reply["stepList"]["steps"] == [{"id": 1, "kind": "search", "label": "Search", "state": "done", "start_ms": 0, "ms": None}]


def test_a_chat_says_how_long_its_running_reply_has_been_going(app, monkeypatch):
    client = login(app, "sam@example.com")
    session_id = client.post("/api/chat/sessions", json={"title": "t"}).json()["id"]
    assert client.get(f"/api/chat/sessions/{session_id}").json()["running_reply_ms"] == 0
    run = SimpleNamespace(summary=lambda: {"id": "r1", "reply_index": 1}, elapsed_ms=lambda: 2500)
    monkeypatch.setattr(routes.reply_runs, "running_for_session", lambda user_id, asked: run if asked == session_id else None)
    assert client.get(f"/api/chat/sessions/{session_id}").json()["running_reply_ms"] == 2500


def test_a_reply_shows_the_tool_that_ran_and_keeps_the_steps_with_the_saved_reply(searched_chat):
    client, session_id, told = searched_chat
    final = [event["steps"] for event in told if "steps" in event][-1]
    search = next(step for step in final["steps"] if step["kind"] == "search")
    assert (search["label"], search["detail"], search["state"]) == ("Searched the web", "tallest lighthouse", "done")
    reply = saved_reply(client, session_id)
    assert reply["content"] == "Jeddah Light."
    assert [step["label"] for step in reply["stepList"]["steps"]] == [step["label"] for step in final["steps"]]


def test_the_steps_hold_no_system_prompt_no_other_argument_and_no_link_query(searched_chat):
    client, session_id, told = searched_chat
    steps = json.dumps([event for event in told if "step" in event or "steps" in event])
    kept = json.dumps(saved_reply(client, session_id)["stepList"])
    for hidden in ("midnight", "note", "secret=1", "Be brief"):
        assert hidden not in steps and hidden not in kept


def test_the_steps_are_in_the_export_and_go_with_the_chat(searched_chat, tmp_path):
    client, session_id, _ = searched_chat
    exported = client.get("/api/chat/sessions/export").json()
    assert "Searched the web" in json.dumps(exported)
    assert any("Searched the web" in path.read_text() for path in tmp_path.rglob("chat_sessions.json"))
    assert client.delete(f"/api/chat/sessions/{session_id}").status_code == 200
    assert not any("Searched the web" in path.read_text() for path in tmp_path.rglob("*.json"))


def test_another_account_cannot_read_the_steps(app, searched_chat):
    _, session_id, _ = searched_chat
    sam = login(app, "sam@example.com")
    assert sam.get(f"/api/chat/sessions/{session_id}").status_code == 404
    assert "Searched the web" not in sam.get("/api/chat/sessions/export").text


def test_a_request_that_does_not_ask_for_steps_gets_none(app, endpoint, model_answers):
    model_answers["answers"] = [sse(says("hi"))]
    session_id, told = ask(client := login(app, "admin@example.com"), endpoint, show_steps=False)
    assert not [event for event in told if "step" in event or "steps" in event]
    assert "stepList" not in saved_reply(client, session_id)


def test_the_page_saves_only_clean_steps(app):
    client = login(app, "sam@example.com")
    session_id = client.post("/api/chat/sessions", json={"title": "t"}).json()["id"]
    steps = {"ms": 5, "steps": [{"id": 1, "kind": "search", "label": "password: hunter2", "state": "done", "x": "y",
                                 "pages": [{"url": "javascript:alert(1)", "title": "t"}]}]}
    client.put(f"/api/chat/sessions/{session_id}", json={"messages": [*QUESTION, {"role": "assistant", "content": "a", "stepList": steps}]})
    assert saved_reply(client, session_id)["stepList"] == {
        "ms": 5, "steps": [{"id": 1, "kind": "search", "label": "Search", "state": "done", "start_ms": 0, "ms": None}]}


def test_arty_is_asked_for_its_steps_and_they_are_shown_and_saved(app, endpoint, model_answers, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url)
    model_answers["answers"] = [sse({"choices": [], "arty": {"steps": 1, "step": {**ARTY_STEP, "state": "running", "ms": None}}},
                                    says("Free all day."), {"choices": [], "arty": {"steps": 1, "timeline": {"steps": [ARTY_STEP], "ms": 40}}})]
    client = login(app, "admin@example.com")
    session_id, told = ask(client, endpoint, model=ARTY)
    assert model_answers["headers"][-1]["x-arty-steps"] == "1"
    assert "running" in [event["step"]["state"] for event in told if event.get("step", {}).get("kind") == "calendar"] or any(
        step["state"] == "running" and step["kind"] == "calendar" for event in told if "steps" in event for step in event["steps"]["steps"])
    assert [step["label"] for step in saved_reply(client, session_id)["stepList"]["steps"]] == ["Checked your calendar"]


@pytest.mark.parametrize("arty_address, show_steps", [("http://elsewhere.test/v1", True), ("same", False)])
def test_no_other_connection_and_no_request_without_steps_sends_the_arty_header(app, endpoint, model_answers, monkeypatch,
                                                                             arty_address, show_steps):
    monkeypatch.setattr(config, "arty_base_url", endpoint.base_url if arty_address == "same" else arty_address)
    model_answers["answers"] = [sse({"choices": [], "arty": {"step": ARTY_STEP}}, says("ok"))]
    _, told = ask(login(app, "admin@example.com"), endpoint, model=GENERAL if show_steps else ARTY, saved=False, show_steps=show_steps)
    assert "x-arty-steps" not in model_answers["headers"][-1]
    assert "Checked your calendar" not in json.dumps(told)


def test_the_stream_reader_passes_arty_steps_on_only_when_it_asked_for_them(model_answers):
    async def read(asks):
        model_answers["answers"] = [sse({"choices": [], "arty": {"steps": 2, "step": ARTY_STEP}}, says("ok"))]
        told = chat_stream.stream_chat_once("http://brain.test/v1", "key", "m", QUESTION, None, None, arty_steps=asks)
        return [payload async for kind, payload in told if kind == chat_stream.ARTY_STEPS_KIND]

    assert asyncio.run(read(True)) == [{"step": ARTY_STEP}]
    assert asyncio.run(read(False)) == []


def test_a_running_reply_says_how_long_it_has_been_going():
    now = [10.0]

    async def held():
        yield chat_stream._sse_line({"delta": "x"})
        await asyncio.Event().wait()

    async def check():
        run = routes.ReplyRuns(clock=lambda: now[0]).start("u1", "s1", 1, held(), lambda r, completed: None)
        now[0] += 2.5
        elapsed = run.elapsed_ms()
        run.task.cancel()
        await asyncio.gather(run.task, return_exceptions=True)
        return elapsed

    assert asyncio.run(check()) == 2500
