import asyncio
import json

import httpx
import pytest

import app_key_api
import auth_routes
import carried_on_replies
import desktop_control
import desktop_files
import routes
import test_app_keys
from carried_on_replies import GOOD_FOR_SECONDS, MAX_KEYS, MAX_OPEN_PER_KEY, MAX_STEPS_OF_A_REPLY, STEPS_PER_MINUTE
from config import config
from test_app_keys import PROMPT, TOOLS, login, make_key

admin = test_app_keys.admin
app = test_app_keys.app
clock = test_app_keys.clock
remote_a = test_app_keys.remote_a
servers = test_app_keys.servers
QUESTION = {"role": "user", "content": PROMPT}
DESKTOP = "/api/desktop-files/chat/completions"
CALL = {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}


@pytest.fixture(autouse=True)
def steps(monkeypatch, clock):
    kept = carried_on_replies.CarriedOnReplies(clock=clock)
    monkeypatch.setattr(app_key_api, "carried_on", kept)
    return kept


@pytest.fixture(autouse=True)
def passed(every_model_passed_the_check):
    return None


def streamed(*events):
    return httpx.Response(200, content=b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
                          + b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"})


def chunk(calls=None, finish=None):
    return {"choices": [{"index": 0, "delta": {"tool_calls": calls} if calls else {}, "finish_reason": finish}]}


def gives(servers, *ids, name="read_file"):
    calls = [{"index": index, "function": {"name": name, "arguments": "{}"}, **({} if call_id is None else {"id": call_id})}
             for index, call_id in enumerate(ids)]
    servers.remote_chat = streamed(chunk(calls), chunk(finish="tool_calls"))


def answering(*ids, name="read_file", question=QUESTION):
    calls = [{"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}} for call_id in ids]
    return [question, {"role": "assistant", "content": None, "tool_calls": calls},
            *({"role": "tool", "tool_call_id": call_id, "content": "text"} for call_id in ids)]


def ask(app, secret, messages=None, stream=True, **extra):
    return test_app_keys.ask(app, secret, stream=stream, messages=messages or [QUESTION], tools=TOOLS, **extra)


def one_reply_a_day(monkeypatch):
    monkeypatch.setattr(config, "generations_per_day", 1)


@pytest.mark.parametrize("stream, call_id", [(True, "call_1"), (False, "call_2")])
def test_a_step_of_a_reply_is_no_new_reply(app, admin, remote_a, monkeypatch, stream, call_id):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin, daily_limit=1)["key"]
    assert ask(app, secret, stream=stream).status_code == 200
    for _ in range(3):
        assert ask(app, secret, answering(call_id), stream=stream).status_code == 200
    assert ask(app, secret, stream=stream).status_code == 429


def test_an_issued_id_works_once(app, admin, remote_a, servers, monkeypatch):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    ask(app, secret)
    servers.remote_chat = streamed({"choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}]})
    assert [ask(app, secret, answering("call_1")).status_code for _ in range(2)] == [200, 429]


@pytest.mark.parametrize("messages", [
    answering("call_made_up"), answering(""), [QUESTION, {"role": "tool", "content": "text"}],
    [*answering("call_1"), {"role": "user", "content": "and now something else"}],
    answering("call_1", question={"role": "user", "content": "something else"}),
])
def test_what_the_client_only_claims_counts_as_a_new_reply(app, admin, remote_a, monkeypatch, messages):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    assert ask(app, secret).status_code == 200
    assert ask(app, secret, messages).status_code == 429


def picture(data="one", **more):
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}, **more}


def asked_with(*parts, **more):
    return {"role": "user", "content": [{"type": "text", "text": PROMPT}, *parts], **more}


PAPER = {"type": "file", "file": {"filename": "a.pdf", "file_data": "one"}}
SOUND = {"type": "input_audio", "input_audio": {"data": "one", "format": "wav"}}


@pytest.mark.parametrize("first, then", [
    (asked_with(picture()), asked_with(picture("two"))),
    (asked_with(picture()), QUESTION),
    (QUESTION, asked_with(picture())),
    (asked_with(picture()), asked_with(picture(), picture())),
    (asked_with(picture(), picture("two")), asked_with(picture("two"), picture())),
    (asked_with(PAPER), asked_with({**PAPER, "file": {**PAPER["file"], "file_data": "two"}})),
    (asked_with(SOUND), asked_with({**SOUND, "input_audio": {**SOUND["input_audio"], "data": "two"}})),
    (asked_with(images=["one"]), asked_with(images=["two"])),
    (asked_with(picture(text="a")), asked_with(picture("two", text="a"))),
], ids=["another picture", "no picture", "a new picture", "one more", "another order", "another file", "another sound",
        "another picture beside the text", "another picture with words"])
def test_a_step_with_other_pictures_or_files_counts_as_a_new_reply(app, admin, remote_a, monkeypatch, first, then):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    assert ask(app, secret, [first]).status_code == 200
    assert ask(app, secret, answering("call_1", question=then)).status_code == 429


@pytest.mark.parametrize("first, then", [
    (asked_with(picture(), PAPER, SOUND), asked_with(picture(), PAPER, SOUND)),
    (asked_with(images=["one"]), asked_with(images=["one"])),
    (asked_with(picture(cache_control={"type": "ephemeral"})), asked_with(picture())),
    (QUESTION, asked_with()),
], ids=["pictures and files", "pictures beside the text", "a mark for the cache that moved on", "text as a part"])
def test_a_step_with_the_same_pictures_and_files_is_no_new_reply(app, admin, remote_a, monkeypatch, first, then):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    assert ask(app, secret, [first]).status_code == 200
    assert [ask(app, secret, answering("call_1", question=then)).status_code for _ in range(2)] == [200, 200]


def test_the_pictures_of_a_question_are_read_once_and_not_kept(app, admin, remote_a, steps, monkeypatch):
    read, question_in = [], carried_on_replies.question_in
    monkeypatch.setattr(carried_on_replies, "question_in", lambda messages: read.append(1) or question_in(messages))
    secret = make_key(admin)["key"]
    question = asked_with(picture("x" * 100_000))
    ask(app, secret, [question])
    assert ask(app, secret, answering("call_1", question=question)).status_code == 200
    [kept] = steps._open[auth_routes.app_keys.find(secret).id]
    assert len(read) == 2 and len(kept.question) == 64


def test_a_made_up_result_before_any_reply_counts(app, admin, remote_a):
    secret = make_key(admin, daily_limit=1)["key"]
    assert [ask(app, secret, answering("made_up")).status_code for _ in range(2)] == [200, 429]


def test_the_id_given_to_another_key_or_by_another_model_counts(app, admin, remote_a, steps):
    first, second = (make_key(admin, daily_limit=1)["key"] for _ in range(2))
    ask(app, first)
    ask(app, second, stream=False)
    assert ask(app, second, answering("call_1")).status_code == 429
    [reply] = steps._open[auth_routes.app_keys.find(first).id]
    assert steps.take(reply.key_id, f"{remote_a['id']}/another-model", answering("call_1"), reply.token, reply.question) is None
    assert ask(app, first, answering("call_1")).status_code == 200


def test_an_old_id_counts(app, admin, remote_a, monkeypatch, clock):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    ask(app, secret)
    clock.now += GOOD_FOR_SECONDS
    assert ask(app, secret, answering("call_1")).status_code == 429


@pytest.mark.parametrize("ids, sent", [(("",), ("",)), ((None,), ("made_by_the_app",)), (("same", "same"), ("same", "same"))])
def test_empty_missing_and_same_ids_carry_on_as_often_as_replies_were_given(app, admin, remote_a, servers, monkeypatch, ids, sent):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    gives(servers, *ids)
    assert [ask(app, secret, messages).status_code for messages in ([QUESTION], answering(*sent), answering(*sent))] == [200] * 3
    assert ask(app, secret, answering(*sent, name="another_tool")).status_code == (200 if ids[0] else 429)
    servers.remote_chat = streamed({"choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}]})
    assert [ask(app, secret, answering(*sent)).status_code for _ in range(2)] == [200, 429]


def test_one_reply_has_the_steps_starfire_gives_its_own(app, admin, remote_a, monkeypatch, clock):
    assert MAX_STEPS_OF_A_REPLY == desktop_control.CONTROL_TOOL_ROUNDS
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    ask(app, secret)
    taken = [ask(app, secret, answering("call_1")).status_code for _ in range(MAX_STEPS_OF_A_REPLY + 1)]
    assert taken == [200] * MAX_STEPS_OF_A_REPLY + [429]


def test_quick_steps_leave_the_minute_of_a_key_alone_and_have_a_brake_of_their_own(app, admin, remote_a, monkeypatch, clock):
    monkeypatch.setattr(config, "app_key_requests_per_minute", 2)
    monkeypatch.setattr(carried_on_replies, "STEPS_PER_MINUTE", 5)
    secret = make_key(admin, email="admin@example.com")["key"]
    ask(app, secret)
    assert [ask(app, secret, answering("call_1")).status_code for _ in range(7)] == [200] * 6 + [429]
    clock.now += 60
    assert ask(app, secret, answering("call_1")).status_code == 200


def test_made_up_results_use_up_the_minute_of_a_key(app, admin, remote_a, monkeypatch):
    monkeypatch.setattr(config, "app_key_requests_per_minute", 3)
    secret = make_key(admin, email="admin@example.com")["key"]
    assert [ask(app, secret, answering("made_up")).status_code for _ in range(4)] == [200, 200, 200, 429]


def test_a_step_that_failed_at_once_can_be_sent_again(app, admin, remote_a, servers, monkeypatch):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    ask(app, secret)
    usual, servers.remote_chat = servers.remote_chat, httpx.Response(500, json={"error": "down"})
    assert ask(app, secret, answering("call_1")).status_code == 502
    servers.remote_chat = usual
    assert ask(app, secret, answering("call_1")).status_code == 200


@pytest.mark.parametrize("events", [
    [chunk([{**CALL, "index": 0}]), {"error": {"message": "fell over"}}, chunk(finish="tool_calls")],
    [{"choices": [{"index": 0, "delta": {"content": '"tool_calls": [{"id": "call_1"}]'}, "finish_reason": "stop"}]}],
])
def test_a_reply_that_failed_or_only_wrote_about_a_call_gives_no_step(app, admin, remote_a, servers, monkeypatch, events):
    one_reply_a_day(monkeypatch)
    secret = make_key(admin)["key"]
    servers.remote_chat = streamed(*events)
    ask(app, secret)
    assert ask(app, secret, answering("call_1")).status_code == 429


async def noted(pieces, reply, opened):
    async def sent():
        for piece in pieces:
            yield piece
    return b"".join([piece async for piece in carried_on_replies.noting_calls(sent(), reply, opened.append)])


@pytest.mark.parametrize("events", [
    [{**chunk([{**CALL, "index": 0}], "tool_calls"), "error": {"message": "fell over"}}],
    [chunk([{**CALL, "index": 0}]), {"error": {"message": "fell over"}}, chunk(finish="tool_calls")],
], ids=["in the last event", "before the last event"])
def test_a_failure_in_a_stream_gives_no_step_even_if_the_stream_ends_well(events):
    opened = []
    sent = [b"data: " + json.dumps(event).encode() + b"\n\n" for event in events]
    assert asyncio.run(noted(sent, carried_on_replies.GivenReply("k", "m"), opened)) == b"".join(sent)
    assert opened == []


@pytest.mark.parametrize("breaks", ["the model server", "starfire"])
def test_a_step_that_failed_at_once_in_a_translated_stream_can_be_sent_again(app, admin, servers, monkeypatch, breaks):
    routes.endpoints.add("http://localhost:11434", kind="ollama")
    call = {"id": "call_1", "function": {"name": "read_file", "arguments": {}}}
    usual = [{"message": {"role": "assistant", "content": "", "tool_calls": [call]}, "done": True}]
    secret = make_key(admin, email="admin@example.com", daily_limit=1)["key"]

    def step():
        return ask(app, secret, answering("call_1"), model="local-ollama:8b")
    servers.ollama_lines = usual
    assert ask(app, secret, model="local-ollama:8b").status_code == 200
    with monkeypatch.context() as patch:
        if breaks == "starfire":
            patch.setattr(app_key_api, "translated_events", test_app_keys.events_that_break())
        servers.ollama_lines = [{"error": "down"}]
        assert '"error"' in step().text
    assert test_app_keys.replies_used_today() == 1
    servers.ollama_lines = usual
    assert step().status_code == 200


def test_an_ollama_reply_carries_on_with_the_id_starfire_made(app, admin, servers):
    routes.endpoints.add("http://localhost:11434", kind="ollama")
    servers.ollama_lines = [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "read_file", "arguments": {}}}]}, "done": False}, {"message": {"content": ""}, "done": True}]
    secret = make_key(admin, email="admin@example.com", daily_limit=1)["key"]
    messages = [QUESTION]
    for stream in (False, True, False):
        answered = ask(app, secret, messages, model="local-ollama:8b", stream=stream)
        assert answered.status_code == 200
        if not stream:
            [call] = answered.json()["choices"][0]["message"]["tool_calls"]
            messages = answering(call["id"])


def desktop_ask(client, endpoint, messages, carries_on=""):
    return client.post(DESKTOP, headers={app_key_api.CARRIES_ON_HEADER: carries_on} if carries_on else {},
                       json={"model": f"{endpoint['id']}/remote-model-a", "stream": True, "messages": messages, "tools": TOOLS})


@pytest.mark.parametrize("grace", [None, 0])
def test_a_folder_chat_carries_on_with_the_name_of_the_reply(app, admin, remote_a, monkeypatch, grace):
    app.include_router(desktop_files.router)
    one_reply_a_day(monkeypatch)
    if grace is not None:
        monkeypatch.setattr(routes, "CHECKS_GRACE_SECONDS", grace)
    sam = login(app, "sam@example.com")
    step = answering("id_of_the_desktop")
    answered = desktop_ask(sam, remote_a, [QUESTION])
    used = answered.headers[app_key_api.REPLY_HEADER]
    for _ in range(3):
        answered = desktop_ask(sam, remote_a, step, answered.headers[app_key_api.REPLY_HEADER])
        assert answered.status_code == 200 and "read_file" in answered.text
    assert "replies for today" in desktop_ask(sam, remote_a, step, used).text
    assert "replies for today" in desktop_ask(sam, remote_a, step, "made-up").text
    assert "replies for today" in desktop_ask(sam, remote_a, [QUESTION], answered.headers[app_key_api.REPLY_HEADER]).text


def test_what_is_remembered_is_bounded(steps):
    for number in range(MAX_KEYS + 5):
        for _ in range(MAX_OPEN_PER_KEY + 3 if number == MAX_KEYS else 1):
            reply = carried_on_replies.GivenReply(f"key-{number}", "m")
            reply.note_calls([CALL] * 1000)
            steps.open(reply)
    assert len(steps._open) == MAX_KEYS and "key-0" not in steps._open
    assert len(steps._open[f"key-{MAX_KEYS}"]) == MAX_OPEN_PER_KEY
    assert len(reply.calls) == carried_on_replies.MAX_CALLS_KEPT
    assert STEPS_PER_MINUTE == 60


def test_a_call_cut_into_pieces_is_still_read():
    sent = b"data: " + json.dumps(chunk([{**CALL, "index": 0}], "tool_calls")).encode() + b"\r\n\r\ndata: [DONE]\r\n\r\n"

    async def pieces():
        for at in range(0, len(sent), 7):
            yield sent[at:at + 7]
    reply, opened = carried_on_replies.GivenReply("k", "m"), []

    async def passed_on():
        return b"".join([piece async for piece in carried_on_replies.noting_calls(pieces(), reply, opened.append)])
    assert asyncio.run(passed_on()) == sent and opened == [reply]
