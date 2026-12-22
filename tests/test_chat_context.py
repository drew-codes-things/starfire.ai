import json
import os
import sys

import bcrypt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import auth
import auth_routes
import builtin_tools
import chat_context
import chat_stream
import remote_rules
import routes
import user_data
from api_key_manager import APIKeyManager
from auth import SessionStore, UserStore
from config import config
from generation_quota import GenerationQuota
from model_access import ModelAccessStore
from model_endpoints import ModelEndpointStore

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

PASSWORD = "correct horse battery staple"
HEADERS = {"X-Starfire-Client": "1"}
MODEL = "general:14b"
CHARS_PER_TOKEN = 4
SUMMARY_TEXT = "They planned a trip to Lisbon and chose the train."


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = str(tmp_path)
    users, sessions = UserStore(data_dir), SessionStore(data_dir)
    monkeypatch.setattr(config, "data_dir", data_dir)
    monkeypatch.setattr(config, "ollama_base_url", None)
    monkeypatch.setattr(auth_routes, "users", users)
    monkeypatch.setattr(auth_routes, "sessions", sessions)
    monkeypatch.setattr(auth_routes, "known_addresses", auth.KnownAddresses(data_dir))
    monkeypatch.setattr(routes, "registry", user_data.configure(data_dir))
    monkeypatch.setattr(routes, "api_keys", APIKeyManager(data_dir))
    monkeypatch.setattr(routes, "endpoints", ModelEndpointStore(data_dir))
    monkeypatch.setattr(routes, "model_access_store", ModelAccessStore(data_dir))
    monkeypatch.setattr(routes, "generation_quota", GenerationQuota())
    monkeypatch.setattr(routes, "reply_runs", routes.ReplyRuns())
    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    users.upsert("sam@example.com", "Sam", "user", hashed)
    users.upsert("kim@example.com", "Kim", "user", hashed)
    application = FastAPI()
    auth.install(application, users, sessions)
    application.include_router(auth_routes.router)
    application.include_router(routes.router)
    return application


@pytest.fixture
def endpoint():
    return routes.endpoints.add("https://models.example.com/v1", kind="api-key")


@pytest.fixture
def summaries(monkeypatch):
    prompts = []

    async def collected(base_url, api_key, model, messages, *args, **kwargs):
        prompts.append(messages[0]["content"])
        return SUMMARY_TEXT

    monkeypatch.setattr("agent_loop.run_chat_collected", collected)
    return prompts


def signed_in(app, email):
    client = TestClient(app, base_url="https://testserver", headers=HEADERS)
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return client


def talk(count):
    turns = []
    for number in range(count):
        role = "user" if number % 2 == 0 else "assistant"
        turns.append({"role": role, "content": f"message number {number} " + "x" * 80})
    return turns


def chat(client, endpoint, messages, **fields):
    session = client.post("/api/chat/sessions", json={"title": "trip"}).json()
    client.put(f"/api/chat/sessions/{session['id']}", json={
        "messages": messages, "endpoint_id": endpoint.id, "model": MODEL, **fields})
    return session["id"]


def stored_messages(client, session_id):
    return client.get(f"/api/chat/sessions/{session_id}").json()["messages"]


def test_the_breakdown_adds_up_from_instructions_tools_and_messages(app, endpoint):
    with signed_in(app, "sam@example.com") as sam:
        messages = [{"role": "user", "content": "a" * 400}, {"role": "assistant", "content": "b" * 200}]
        session_id = chat(sam, endpoint, messages, system_prompt="c" * 300, params={"num_ctx": 4096})
        body = sam.post(f"/api/chat/sessions/{session_id}/context",
                        json={"enabled_builtin_tools": ["manage_notes"]}).json()

    schemas = builtin_tools.schemas_for({"manage_notes"})
    tools = len(json.dumps(schemas, separators=(",", ":"))) // CHARS_PER_TOKEN
    instructions = (300 + len("\n\n") + len(routes.PRIVATE_INSTRUCTIONS_NOTE)) // CHARS_PER_TOKEN
    tokens = body["tokens"]
    assert tokens["messages"] == 100 + 50
    assert tokens["tools"] == tools > 0
    assert tokens["instructions"] == instructions
    assert tokens["total"] == tokens["messages"] + tokens["tools"] + tokens["instructions"]
    assert body["window"] == 4096 and body["window_source"] == "chat setting"
    assert body["share"] == round(tokens["total"] / 4096, 4)
    assert body["message_count"] == 2 and body["summarise_suggested"] is False


def test_an_unknown_window_gives_no_share_but_still_says_where_trimming_starts(app, endpoint):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(3))
        body = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert body["window"] is None and body["window_source"] == "unknown"
    assert body["budget"] == chat_context.DEFAULT_WINDOW_TOKENS
    assert body["share"] == round(body["tokens"]["total"] / body["budget"], 4)
    assert body["summarise_from_tokens"] == round(body["budget"] * chat_context.SUMMARISE_FROM_SHARE)
    assert body["summarise_suggested"] is False
    assert body["trims_at_tokens"] == chat_context.DEFAULT_WINDOW_TOKENS - 512
    assert body["tokens"]["tools"] == 0


def test_a_window_the_last_reply_reported_is_used_when_nothing_else_is_known(app, endpoint):
    with signed_in(app, "sam@example.com") as sam:
        messages = talk(2)
        messages[1]["usage"] = {"prompt_tokens": 10, "context_window": 32768}
        session_id = chat(sam, endpoint, messages)
        body = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert body["window"] == 32768 and body["window_source"] == "last reply"


def test_the_share_and_the_summarise_point_follow_the_budget_the_prompt_is_really_cut_to(app, endpoint):
    with signed_in(app, "sam@example.com") as sam:
        messages = [{"role": "user", "content": "w" * 12000}, {"role": "assistant", "content": "w" * 12000},
                    {"role": "user", "content": "w" * 12000}, {"role": "assistant", "content": "x" * 400,
                                                              "usage": {"context_window": 32768}}]
        session_id = chat(sam, endpoint, messages)
        body = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert body["window"] == 32768 and body["budget"] == chat_context.DEFAULT_WINDOW_TOKENS
    assert body["share"] == round(body["tokens"]["total"] / body["budget"], 4)
    assert body["summarise_from_tokens"] == round(body["budget"] * chat_context.SUMMARISE_FROM_SHARE)
    assert body["summarise_suggested"] is True and body["messages_left_out"] == 1


def test_the_view_says_to_summarise_once_the_chat_passes_the_share_of_the_window(app, endpoint):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, [{"role": "user", "content": "w" * 1700}], params={"num_ctx": 512})
        body = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert body["summarise_from_tokens"] == round(512 * chat_context.SUMMARISE_FROM_SHARE)
    assert body["tokens"]["messages"] == 425 and body["summarise_suggested"] is True
    assert body["messages_left_out"] == 0


def test_an_empty_chat_has_zero_counts_and_cannot_be_compacted(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, [])
        view = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})

    assert view["tokens"] == {"instructions": view["tokens"]["instructions"], "tools": 0, "messages": 0, "total": view["tokens"]["total"]}
    assert view["message_count"] == 0 and view["compactable_messages"] == 0
    assert compact.status_code == 400 and summaries == []


def test_a_short_chat_is_not_compacted(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(chat_context.KEEP_RECENT_MESSAGES))
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 400 and len(kept) == chat_context.KEEP_RECENT_MESSAGES and summaries == []


def test_compacting_replaces_older_messages_with_one_summary_and_keeps_the_originals(app, endpoint, summaries):
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)
        exported = sam.get("/api/chat/sessions/export").json()

    older = original[:-chat_context.KEEP_RECENT_MESSAGES]
    assert compact.status_code == 200 and compact.json()["summarised"] == len(older)
    assert kept[1:] == original[-chat_context.KEEP_RECENT_MESSAGES:]
    assert kept[0]["role"] == "assistant" and kept[0]["content"] == chat_context.SUMMARY_PREFIX + SUMMARY_TEXT
    assert kept[0][chat_context.SUMMARY_FLAG] is True and compact.json()["messages"] == kept
    assert older[0]["content"] in summaries[0] and original[-1]["content"] not in summaries[0]
    saved = next(s for s in exported if s["id"] == session_id)
    assert saved["compactions"][0]["messages"] == older


def test_a_summary_of_untrusted_text_is_still_marked_untrusted(app, endpoint, summaries):
    original = talk(9)
    marked = [{**original[0], "untrustedRead": True}, *original[1:]]
    with signed_in(app, "sam@example.com") as sam:
        plain, untrusted = chat(sam, endpoint, original), chat(sam, endpoint, marked)
        for session_id in (plain, untrusted):
            assert sam.post(f"/api/chat/sessions/{session_id}/compact", json={}).status_code == 200
        assert "untrustedRead" not in stored_messages(sam, plain)[0]
        assert stored_messages(sam, untrusted)[0]["untrustedRead"] is True


def test_the_next_prompt_carries_the_summary_and_not_the_summarised_messages(app, endpoint, summaries, monkeypatch):
    original = talk(9)
    sent = []

    async def fake_stream(base_url, api_key, model, messages, system, options, **rest):
        sent.append(messages)
        yield chat_stream._sse_line({"delta": "ok"})
        yield chat_stream._sse_line({"done": True})

    monkeypatch.setattr(routes, "stream_chat", fake_stream)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        asked = stored_messages(sam, session_id) + [{"role": "user", "content": "and the hotel?"}]
        reply = sam.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": MODEL, "messages": asked})

    assert reply.status_code == 200
    contents = [m["content"] for m in sent[0]]
    assert contents[0] == chat_context.SUMMARY_PREFIX + SUMMARY_TEXT
    assert original[0]["content"] not in contents and contents[-1] == "and the hotel?"
    assert len(contents) == 1 + chat_context.KEEP_RECENT_MESSAGES + 1


def test_the_summary_is_counted_in_the_breakdown_after_compacting(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        before = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        after = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert after["message_count"] == 1 + chat_context.KEEP_RECENT_MESSAGES < before["message_count"]
    assert after["tokens"]["messages"] < before["tokens"]["messages"]
    assert after["compactions_kept"] == 1


def test_undo_brings_the_original_messages_back(app, endpoint, summaries):
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        undone = sam.post(f"/api/chat/sessions/{session_id}/compact/undo")
        again = sam.post(f"/api/chat/sessions/{session_id}/compact/undo")
        restored = stored_messages(sam, session_id)

    assert undone.status_code == 200 and restored == original
    assert again.status_code == 409


def test_undo_is_refused_once_the_summary_is_gone_from_the_chat(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        sam.put(f"/api/chat/sessions/{session_id}", json={"messages": talk(2)})
        undone = sam.post(f"/api/chat/sessions/{session_id}/compact/undo")

    assert undone.status_code == 409


def test_another_account_cannot_read_compact_or_undo_a_chat(app, endpoint, summaries):
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam, signed_in(app, "kim@example.com") as kim:
        session_id = chat(sam, endpoint, original)
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)
        attempts = [kim.post(f"/api/chat/sessions/{session_id}/context", json={}),
                    kim.post(f"/api/chat/sessions/{session_id}/compact", json={}),
                    kim.post(f"/api/chat/sessions/{session_id}/compact/undo")]
        unchanged = stored_messages(sam, session_id)

    assert [a.status_code for a in attempts] == [404, 404, 404]
    assert unchanged == kept and len(summaries) == 1


def test_a_failed_summary_leaves_the_chat_alone(app, endpoint, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("engine fell over")

    monkeypatch.setattr("agent_loop.run_chat_collected", broken)
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 502 and "engine fell over" in compact.json()["detail"]
    assert kept == original


def test_a_chat_that_changed_during_the_summary_is_left_alone(app, endpoint, monkeypatch):
    original = talk(9)
    edited = [{"role": "user", "content": "edited meanwhile"}, *original[1:]]

    async def collected(*args, **kwargs):
        with signed_in(app, "sam@example.com") as again:
            again.put(f"/api/chat/sessions/{session_id}", json={"messages": edited})
        return SUMMARY_TEXT

    monkeypatch.setattr("agent_loop.run_chat_collected", collected)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 409 and kept == edited


def test_the_summary_is_never_trusted_so_a_ruled_connection_still_sees_it_as_caller_text(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)
        with user_data.run_as(auth_routes.users.find_by_email("sam@example.com").id):
            wrote = routes._starfire_replies_in(session_id)
        caller = remote_rules.caller_text(kept, starfire_wrote=wrote)

    assert wrote(kept[0]) is False
    assert SUMMARY_TEXT in caller.everything()


def test_a_declined_transcript_is_refused_and_nothing_is_stored(app, endpoint, summaries, monkeypatch):
    async def declined(model, messages, arty_checks_it=False):
        return "declined"

    monkeypatch.setattr(routes.screen_checks, "declined_request", declined)
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 400 and compact.json()["detail"] == routes.COMPACT_DECLINED
    assert kept == original and summaries == []


def test_a_declined_summary_is_never_stored_as_the_summary(app, endpoint, summaries, monkeypatch):
    seen = []

    def declined_reply(answer, context, request=None):
        seen.append(answer)
        return "refusal"

    monkeypatch.setattr(routes.screen_checks.content_screen, "declined_reply", declined_reply)
    original = talk(9)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 400 and seen == [SUMMARY_TEXT]
    assert kept == original


def test_a_reply_that_starts_during_the_summary_stops_the_compaction(app, endpoint, monkeypatch):
    original = talk(9)
    asked = []
    real = routes.reply_runs.running_for_session

    def running(user_id, session_id):
        asked.append(session_id)
        return object() if len(asked) > 1 else real(user_id, session_id)

    async def collected(*args, **kwargs):
        return SUMMARY_TEXT

    monkeypatch.setattr("agent_loop.run_chat_collected", collected)
    monkeypatch.setattr(routes.reply_runs, "running_for_session", running)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, original)
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        monkeypatch.setattr(routes.reply_runs, "running_for_session", real)
        kept = stored_messages(sam, session_id)

    assert compact.status_code == 409 and kept == original


def test_undo_says_how_many_messages_came_back(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        sam.post(f"/api/chat/sessions/{session_id}/compact", json={})
        undone = sam.post(f"/api/chat/sessions/{session_id}/compact/undo").json()

    assert undone["restored"] == 9 - chat_context.KEEP_RECENT_MESSAGES and len(undone["messages"]) == 9


def test_a_refused_model_rename_is_not_worked_around(app, endpoint, summaries, monkeypatch):
    monkeypatch.setattr(routes, "_renamed_target", lambda endpoint_id, model: None)
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        view = sam.post(f"/api/chat/sessions/{session_id}/context", json={})
        compact = sam.post(f"/api/chat/sessions/{session_id}/compact", json={})

    assert view.status_code == 409 and compact.status_code == 409 and summaries == []


def test_only_the_latest_few_compactions_are_kept(app, endpoint, summaries):
    with signed_in(app, "sam@example.com") as sam:
        session_id = chat(sam, endpoint, talk(9))
        for _ in range(chat_context.MAX_KEPT_COMPACTIONS + 2):
            assert sam.post(f"/api/chat/sessions/{session_id}/compact", json={}).status_code == 200
            sam.put(f"/api/chat/sessions/{session_id}", json={"messages": stored_messages(sam, session_id) + talk(4)})
        view = sam.post(f"/api/chat/sessions/{session_id}/context", json={}).json()

    assert view["compactions_kept"] == chat_context.MAX_KEPT_COMPACTIONS == view["compactions_limit"]
