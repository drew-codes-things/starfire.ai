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

import agent_loop
import arty_account
import builtin_tools
import chat_stream
import model_failures
import routes
import screen_checks
import test_chat_routing
import user_data
from config import config
from measured_time import answers_within
from test_chat_routing import login
from told_failures import answer_sentence, making_sentence

app = test_chat_routing.app

pytestmark = pytest.mark.usefixtures("unreadable_model_lists")

SERVER = "https://models.example.com/v1"
MODEL = "big-model"
KEY = "sk-PLACEHOLDER-for-tests"
HELLO = [{"role": "user", "content": "hello"}]
RAW = f"no room in /srv/models for http://10.1.2.3:9000 with key {KEY}"
ADMIN, SAM = "admin@example.com", "sam@example.com"


@pytest.mark.parametrize("failure, kind", [
    ("Ollama 500: model requires more system memory (31.1 GiB) than is available (7.2 GiB)", "memory"),
    ("Ollama: llama runner failed: CUDA error: out of memory", "memory"),
    ("no room on the GPU for big-model: every loaded model is busy", "memory"),
    (chat_stream.NeverReachedServer("cannot reach the model server: nothing answers"), "unreachable"),
    (chat_stream.NeverReachedInTime("cannot reach the model server: it did not answer in time"), "unreachable"),
    ("Ollama 404: model 'tiny' not found", "not_installed"),
    ('Ollama: model "tiny" not found, try pulling it first', "not_installed"),
    ("404: The model `tiny` does not exist or you do not have access to it.", "not_installed"),
    ("401: nope", "key_refused"),
    ("Anthropic 401: invalid x-api-key", "key_refused"),
    ("400: Incorrect API key provided", "key_refused"),
    ("429: slow down", "too_many"),
    ("rate limited", "too_many"),
    (chat_stream.TimedOut("the model server stopped before the reply was complete"), "too_slow"),
    ("504: <html>Gateway Timeout</html>", "too_slow"),
    ("400: This model's maximum context length is 8192 tokens", "too_long"),
    ("Ollama 400: the request exceeds the available context size, try increasing it", "too_long"),
    ("Anthropic 400: prompt is too long: 210000 tokens > 200000 maximum", "too_long"),
])
def test_a_known_failure_is_named_by_its_status_its_type_or_a_fixed_phrase(failure, kind):
    assert str(model_failures.answer_failed(failure, MODEL)) == answer_sentence(kind, MODEL)


@pytest.mark.parametrize("failure", [
    "404: page not found", "403: forbidden", "429: You exceeded your current quota, please check your plan and billing",
    "500: the model failed to load", "503: overloaded", "400: m does not support images", "404: model runner not found", "",
    "400: the context length must be a number", chat_stream.BrokenOffAfterSending("it closed the connection"),
])
def test_a_failure_whose_cause_is_not_known_gets_the_sentence_that_claims_none(failure):
    assert str(model_failures.answer_failed(failure, MODEL)) == answer_sentence("unknown", MODEL)


@pytest.mark.parametrize("sentence", [chat_stream.CUT_CALL, chat_stream.ENDLESS_REPLY, arty_account.OWNER_ONLY])
def test_a_sentence_of_starfire_itself_is_told_as_it_is(sentence):
    assert model_failures.answer_failed(sentence, MODEL).event() == {"error": sentence}


def test_no_sentence_starts_with_the_name_of_a_model_because_the_page_makes_the_first_letter_large():
    assert not any(sentence.startswith("{") for sentence in model_failures.ANSWER_SENTENCES.values())


def test_every_sentence_is_plain_and_says_what_to_do():
    for sentence in [*model_failures.ANSWER_SENTENCES.values(), *model_failures.MAKING_SENTENCES.values()]:
        assert any(advice in sentence.lower() for advice in ("try again", "pick ", "ask an administrator", "start a new chat"))
        assert not any(jargon in sentence for jargon in ("HTTP", "404", "VRAM", ".env", "API", "token"))


@pytest.fixture
def answering(app, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "data_dir", str(tmp_path))
    reply = {"status": 500, "body": json.dumps({"error": {"message": RAW}})}
    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("transport", None)
        return real_client(*args, transport=httpx.MockTransport(
            lambda request: httpx.Response(reply["status"], text=reply["body"])), **kwargs)

    monkeypatch.setattr(chat_stream.httpx, "AsyncClient", client)
    endpoint = routes.endpoints.add(SERVER, kind="api-key")
    routes.api_keys.save(endpoint.id, KEY)
    return endpoint, reply


def asked(client, endpoint, **more):
    return client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": MODEL, "messages": HELLO, **more})


def events(response):
    return [json.loads(line[len("data:"):]) for line in response.text.splitlines() if line.startswith("data:")]


def assert_tells_no_original(text):
    assert not any(secret in text for secret in ("/srv/models", "10.1.2.3", KEY, "no room in"))


def test_a_normal_user_gets_the_sentence_and_nothing_of_the_original(app, answering):  # noqa: F811
    response = asked(login(app, SAM), answering[0])
    assert events(response) == [{"error": answer_sentence("unknown", MODEL)}]
    assert_tells_no_original(response.text)


def test_an_administrator_also_gets_the_original_without_its_key(app, answering):  # noqa: F811
    [event] = events(asked(login(app, ADMIN), answering[0]))
    assert event["error"] == answer_sentence("unknown", MODEL)
    assert event["error_detail"].startswith("500: no room in /srv/models for http://10.1.2.3:9000")
    assert KEY not in event["error_detail"]


@pytest.mark.parametrize("email", [ADMIN, SAM])
def test_the_log_always_gets_the_original_without_its_key(app, answering, caplog, email):  # noqa: F811
    asked(login(app, email), answering[0])
    assert f"{MODEL} failed: 500: no room in /srv/models" in caplog.text and KEY not in caplog.text


def test_words_already_answered_stay_before_the_sentence(app, answering):  # noqa: F811
    endpoint, reply = answering
    reply.update(status=200, body="\n\n".join([
        'data: {"choices": [{"delta": {"content": "Half an answer"}}]}', "data: " + json.dumps({"error": {"message": RAW}})]))
    response = asked(login(app, SAM), endpoint)
    told = events(response)
    assert "".join(event.get("delta", "") for event in told) == "Half an answer"
    assert told[-1] == {"error": answer_sentence("unknown", MODEL)}
    assert_tells_no_original(response.text)


@pytest.mark.parametrize("email, tells_the_original", [(ADMIN, True), (SAM, False)])
def test_a_short_helper_answer_such_as_a_title_fails_with_the_sentence(app, answering, email, tells_the_original):  # noqa: F811
    response = login(app, email).post("/api/quick-complete", json={
        "endpoint_id": answering[0].id, "model": MODEL, "prompt": "a title", "messages": HELLO, "helper": True})
    assert response.status_code == 502 and response.json()["detail"] == answer_sentence("unknown", MODEL)
    assert ("error_detail" in response.json()) is tells_the_original
    if not tells_the_original:
        assert_tells_no_original(response.text)


def test_summarising_a_chat_fails_with_the_sentence(app, answering):  # noqa: F811
    sam = login(app, SAM)
    said = [{"role": "user" if n % 2 == 0 else "assistant", "content": f"message {n}"} for n in range(12)]
    session = sam.post("/api/chat/sessions", json={"messages": said}).json()["id"]
    response = sam.post(f"/api/chat/sessions/{session}/compact", json={"endpoint_id": answering[0].id, "model": MODEL})
    assert (response.status_code, response.json()) == (502, {"detail": answer_sentence("unknown", MODEL)})


def told_about_a_failing_picture(monkeypatch, user_id):
    rounds = iter([[("tool_calls", [{"id": "c1", "name": "generate_image", "arguments": {"prompt": "a boat"}}])],
                   [("error", f"500: {RAW}")]])

    async def scripted(*args, **kwargs):
        for item in next(rounds):
            yield item

    async def failing(name, arguments, ctx):
        return model_failures.making_failed(RuntimeError(RAW), "ComfyUI", "picture")

    monkeypatch.setattr(agent_loop, "stream_chat_once", scripted)
    monkeypatch.setattr(builtin_tools, "call_builtin_tool", failing)
    ctx = SimpleNamespace(may_use_host_tools=True, picture_permission=lambda: True)

    async def collect():
        return [json.loads(chunk.decode()[len("data:"):]) async for chunk in agent_loop.run_chat_with_tools(
            SERVER, None, MODEL, HELLO, None, None, set(), {"generate_image"}, ctx)]

    with user_data.run_as(user_id):
        return asyncio.run(collect())


@pytest.mark.parametrize("email, tells_the_original", [(ADMIN, True), (SAM, False)])
def test_a_picture_and_an_answer_after_it_fail_with_their_sentences(app, monkeypatch, email, tells_the_original):  # noqa: F811
    user_id = routes.auth_routes.users.find_by_email(email).id
    told = told_about_a_failing_picture(monkeypatch, user_id)
    [picture] = [event["tool_result"] for event in told if "tool_result" in event]
    [ending] = [event for event in told if "failed_after_tools" in event]
    assert picture["failure"] == making_sentence("unknown", "ComfyUI", "picture")
    assert picture["result"] == "error: " + picture["failure"]
    assert ending["failed_after_tools"] == answer_sentence("unknown", MODEL)
    assert ("error_detail" in picture, "error_detail" in ending) == (tells_the_original, tells_the_original)
    assert told[-1] == {"done": True} and KEY not in json.dumps(told)
    if not tells_the_original:
        assert_tells_no_original(json.dumps(told))


def long_chat(client):
    said = [{"role": "user" if n % 2 == 0 else "assistant", "content": f"message {n}"} for n in range(12)]
    return client.post("/api/chat/sessions", json={"messages": said}).json()["id"]


@pytest.mark.parametrize("email, tells_the_original", [(ADMIN, True), (SAM, False)])
def test_a_failed_summary_gives_the_reply_back_and_shows_its_original_to_an_administrator(
        app, answering, monkeypatch, email, tells_the_original):  # noqa: F811
    counted = []
    monkeypatch.setattr(routes, "_take_generation", lambda: counted.append(1))
    monkeypatch.setattr(routes, "_give_back_generation", lambda: counted.append(-1))
    client = login(app, email)
    response = client.post(f"/api/chat/sessions/{long_chat(client)}/compact", json={"endpoint_id": answering[0].id, "model": MODEL})
    assert response.status_code == 502 and counted == [1, -1]
    assert response.json().get("error_detail", "").startswith("500: no room in /srv/models") is tells_the_original
    assert ("error_detail" in response.json()) is tells_the_original


def test_the_original_of_a_kept_reply_is_gone_for_somebody_who_is_no_longer_an_administrator(app, answering):  # noqa: F811
    admin = login(app, ADMIN)
    session = admin.post("/api/chat/sessions", json={"messages": HELLO}).json()["id"]
    first, failed = events(asked(admin, answering[0], session_id=session, reply_index=1))
    followed = f"/api/chat/replies/{first['reply']['id']}/events"
    assert "error_detail" in failed and events(admin.get(followed)) == [failed]
    users = routes.auth_routes.users
    users.create("second@example.com", "Second", "correct horse battery", role="admin")
    users.update(users.find_by_email(ADMIN).id, role="user")
    later = admin.get(followed)
    assert later.status_code == 200 and events(later) == [{"error": failed["error"]}]


def test_the_original_of_a_failed_tool_is_taken_out_for_a_reader_who_may_not_see_it(app):  # noqa: F811
    told = [{"tool_result": {"name": "generate_image", "failure": "no", "error_detail": RAW}}, {"delta": 'an "error_detail" in words'}]
    chunk = b"".join(map(chat_stream._sse_line, told))
    ids = {email: routes.auth_routes.users.find_by_email(email).id for email in (ADMIN, SAM)}
    assert model_failures.as_the_reader_may_see(chunk, ids[ADMIN]) == chunk
    seen = model_failures.as_the_reader_may_see(chunk, ids[SAM])
    assert seen == b"".join(map(chat_stream._sse_line, [{"tool_result": {"name": "generate_image", "failure": "no"}}, told[1]]))


@pytest.mark.parametrize("status, body", [(204, ""), (200, ""), (200, "\n\n")])
@pytest.mark.parametrize("server", [SERVER, "http://engine.example.com:11434", "https://api.anthropic.com"])
def test_an_answer_without_anything_in_it_is_told_as_nothing_sent_back(app, answering, monkeypatch, server, status, body):  # noqa: F811
    answering[1].update(status=status, body=body)

    async def collect():
        return [item async for item in chat_stream.stream_chat_once(server, None, MODEL, HELLO, None, None)]

    [(kind, failure)] = asyncio.run(collect())
    assert kind == "error"
    assert str(model_failures.answer_failed(failure, MODEL)) == answer_sentence("said_nothing", MODEL)


def test_the_chat_says_that_the_model_sent_nothing_back(app, answering):  # noqa: F811
    answering[1].update(status=204, body="")
    assert events(asked(login(app, SAM), answering[0])) == [{"error": answer_sentence("said_nothing", MODEL)}]


def test_the_original_outlives_a_tool_call_that_is_held_back_in_a_guarded_stream():
    call = {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"name": "f", "arguments": "a"}}]}}]}
    failure = {"error": "it failed", "error_detail": "500: no room"}

    async def pieces():
        yield chat_stream._sse_line(call)
        yield chat_stream._sse_line(failure)

    async def collect():
        return [piece async for piece in screen_checks.guarded_openai_stream(pieces(), "", "hello", MODEL)]

    assert asyncio.run(collect()) == [b"data: " + json.dumps(failure).encode() + b"\n\n"]


@pytest.mark.parametrize("body", ["data: [DONE]\n\n", ": ping\n\n: ping\n\ndata: [DONE]\n\n", ": ping\n\n", ": ping",
                                  'event: ping\ndata: {"type": "ping"}\n\n'])
@pytest.mark.parametrize("server", [SERVER, "http://engine.example.com:11434", "https://api.anthropic.com"])
def test_an_answer_of_only_an_end_or_a_ping_is_told_as_nothing_sent_back(app, answering, server, body):  # noqa: F811
    answering[1].update(status=200, body=body)
    assert asyncio.run(items_from(server)) == [("error", chat_stream.NOTHING_SENT)]


async def items_from(server):
    return [item async for item in chat_stream.stream_chat_once(server, None, MODEL, HELLO, None, None)]


@pytest.mark.parametrize("body, items", [
    (': ping\n\ndata: {"choices": [{"delta": {"content": "Hi"}}]}\n\ndata: [DONE]\n\n', [("delta", "Hi")]),
    ('data: {"choices": [{"delta": {"reasoning_content": "hm"}}]}\n\ndata: [DONE]\n\n', []),
])
def test_an_answer_with_a_ping_or_only_thoughts_is_not_told_as_nothing(app, answering, body, items):  # noqa: F811
    answering[1].update(status=200, body=body)
    assert asyncio.run(items_from(SERVER)) == items


MANY_SIGNS = 1_000_000


@pytest.mark.parametrize("line", [
    *(f"data:{space * MANY_SIGNS}x" for space in (" ", "\t", "\r")), f"data:{' ' * MANY_SIGNS}[DONE]{' ' * MANY_SIGNS}x",
    f"{' ' * MANY_SIGNS}x", f'data: {{{" " * MANY_SIGNS}"type"{" " * MANY_SIGNS}: "ping"{" " * MANY_SIGNS}x',
    "data:" * MANY_SIGNS, "data: \r" * MANY_SIGNS + "x",
], ids=["spaces", "tabs", "line ends", "after the end", "before all", "in a ping", "many starts", "starts and line ends"])
@pytest.mark.parametrize("pattern", [chat_stream.SAYS_NOTHING, chat_stream.STREAM_END], ids=["nothing", "end"])
def test_a_long_line_that_says_something_is_read_at_once(pattern, line):
    with answers_within(1):
        assert not pattern.fullmatch(line)


def test_many_short_lines_without_words_are_read_at_once(app, answering):  # noqa: F811
    answering[1].update(status=200, body="data: \n" * (MANY_SIGNS // 10))
    with answers_within(1):
        assert asyncio.run(items_from(SERVER)) == [("error", chat_stream.NOTHING_SENT)]


LATE_KEY = "late-key-for-tests"
REFUSAL = f"no room in /srv/files {'x' * 170}{LATE_KEY} at http://10.0.0.5:8081/v1, try less"


@pytest.mark.parametrize("email, tells_the_original", [(ADMIN, True), (SAM, False)])
def test_a_refused_file_shows_its_original_only_to_an_administrator(
        app, answering, caplog, email, tells_the_original):  # noqa: F811
    endpoint, reply = answering
    reply.update(status=400, body=REFUSAL)
    routes.api_keys.save(endpoint.id, LATE_KEY)
    client = login(app, email)
    clip = client.post("/api/attachments", files={"file": ("clip.mp4", b"video", "video/mp4")}).json()
    response = asked(client, endpoint, messages=[{**HELLO[0], "attachments": [clip["id"]]}])
    told = response.json()
    assert response.status_code == 400
    assert told["detail"].endswith(" did not accept clip.mp4. Try another file or ask an administrator.")
    original = f"400: no room in /srv/files {'x' * 170}__secret_removed__ at http://10.0.0.5:8081/v1, try less"
    assert told.get("error_detail") == (original if tells_the_original else None)
    assert original in caplog.text and LATE_KEY not in caplog.text
    if not tells_the_original:
        assert not any(secret in response.text for secret in ("/srv", "10.0.0.5", "no room", LATE_KEY))


def test_nobody_reads_an_original_when_nobody_is_signed_in(app):  # noqa: F811
    chunk = chat_stream._sse_line({"error": "it failed", "error_detail": RAW})
    assert model_failures.as_the_reader_may_see(chunk, None) == chat_stream._sse_line({"error": "it failed"})
    with user_data.run_as(None):
        assert model_failures.answer_failed("500: no room", MODEL).event() == {"error": answer_sentence("unknown", MODEL)}


def test_an_original_inside_a_list_is_taken_out_too(app):  # noqa: F811
    sam = routes.auth_routes.users.find_by_email(SAM).id
    chunk = chat_stream._sse_line({"steps": [{"name": "a", "error_detail": RAW}, [{"error_detail": RAW}]]})
    assert model_failures.as_the_reader_may_see(chunk, sam) == chat_stream._sse_line({"steps": [{"name": "a"}, [{}]]})
