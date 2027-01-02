import asyncio
import contextlib
import gzip
import json
import random
import os
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import app_key_api
import attachments
import capped_replies
import chat_stream
import comfyui_client
import connection_health
import content_screen
import image_search
import image_service
import mcp_manager
import mcp_oauth
import media_generation
import peak_memory_of_a_reply
import remote_rules
import screen_checks
from test_capped_replies import (CHAT_ADDRESSES, HOME, KEEP_THE_REPLY, MIB, SHORT_QUESTIONS, SHORT_TEXT, SHOWN_AS, SentBody,
                                 ask_outside, asks_arty_for_its_devices, asks_what_a_model_can_do, chat_with, draws, draws_with_the_image_service, endless_server,
                                 gets_a_checkpoint, gets_a_voice, gets_files_from_comfyui, guarded_pieces, listed_at_home,
                                 one_call, outside_server, reply_sent_with, speaks)

SHARED_FIXTURES = (endless_server, outside_server, reply_sent_with)
MOST_MIB = 200
MOST_MIB_FOR_A_TOOL_RESULT = 350
READ_WHOLE = ("mcp events",)
WHATEVER_THE_SIZE = ("endless arguments", "many calls", "calls full of values", "mcp events")
SIZES = [(name, size) for name in peak_memory_of_a_reply.CASES for size in ((63,) if name in WHATEVER_THE_SIZE else (63, 6))]
NO_STEPS = "[" * 200_000


@pytest.mark.parametrize("name, size", SIZES)
def test_a_small_reply_never_fills_the_memory_when_it_is_read(tmp_path, name, size):
    done = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "peak_memory_of_a_reply.py"), name, str(size)],
                          capture_output=True, text=True, timeout=100, env={**os.environ, "DATA_DIR": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-1000:]
    peak = int(done.stdout.split()[0])
    most = MOST_MIB_FOR_A_TOOL_RESULT if name in READ_WHOLE else MOST_MIB
    assert peak < most, f"{name} took {peak} MiB"


@pytest.mark.parametrize("name", peak_memory_of_a_reply.TOOL_RESULTS)
def test_an_honest_tool_result_is_read_and_even_the_largest_leaves_memory_free(tmp_path, name):
    done = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "peak_memory_of_a_reply.py"), name],
                          capture_output=True, text=True, timeout=100, env={**os.environ, "DATA_DIR": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-1000:]
    peak, outcome = done.stdout.split()
    assert outcome == "answered" and int(peak) < MOST_MIB_FOR_A_TOOL_RESULT


TOO_MUCH = {"content": [], "structuredContent": {"x": [[]] * 700_000}}


def tools_that_answer(monkeypatch, results, as_events):
    handled, real_client = peak_memory_of_a_reply.tool_server(lambda: []), httpx.AsyncClient

    def answer(request):
        asked = json.loads(request.content) if request.method == "POST" else {}
        if asked.get("method") != "tools/call":
            return handled(request)
        body = json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": results[asked["params"]["name"]]}).encode()
        content_type = "text/event-stream" if as_events else "application/json"
        return httpx.Response(200, headers={"content-type": content_type},
                              stream=SentBody(b"data: " + body + b"\n\n" if as_events else body))
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **settings: real_client(
        **{**settings, "transport": httpx.MockTransport(answer)}))


@pytest.mark.parametrize("as_events", [False, True], ids=["json", "events"])
def test_a_tool_result_that_is_too_big_fails_only_its_own_call_and_says_so(monkeypatch, as_events):
    small = {"content": [{"type": "text", "text": "small"}]}
    tools_that_answer(monkeypatch, {"big": TOO_MUCH, "small": small}, as_events)

    async def call():
        tools = mcp_manager.McpManager()
        await tools.connect("files", "", [], transport="http", url=f"{HOME}/mcp")
        at_once = await asyncio.gather(tools.call_tool("mcp__files__big", {}), tools.call_tool("mcp__files__small", {}),
                                       return_exceptions=True)
        return *at_once, tools.is_connected("files"), await tools.call_tool("mcp__files__small", {})
    refused, *others = asyncio.run(call())
    assert str(refused) == mcp_manager.TOO_BIG and "too big" in mcp_manager.TOO_BIG
    assert others == ["small", True, "small"]


def test_a_sign_in_answer_that_is_too_big_is_never_turned_into_a_tool_answer(monkeypatch):
    answer_with(monkeypatch, json.dumps(TOO_MUCH).encode())

    async def ask():
        async with mcp_manager._capped_client() as client:
            return await client.post(HOME, json={"client_name": "starfire"})
    with pytest.raises(capped_replies.TooMuchInside):
        asyncio.run(ask())


def test_an_event_without_an_end_is_not_gathered_for_long(monkeypatch):
    body = SentBody(b"data: ", *[b"a" * MIB] * 40)
    answer = httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=body)

    async def read():
        await mcp_manager._cap_what_is_kept_whole(answer)
        return await answer.aread()
    with pytest.raises(capped_replies.ReplyTooLarge):
        asyncio.run(read())
    assert body.read < 12


def test_a_list_of_long_numbers_is_refused_though_each_comma_costs_little():
    numbers = "[" + "11111111111111111111," * 100_000 + "0]"
    assert not capped_replies.holds_too_many_values(numbers, 80 * 100_000 + 150)
    assert capped_replies.holds_too_many_values(numbers, 80 * 100_000)


@pytest.mark.parametrize("text, size", [("[]", 60), ("{ }", 60), ("[\n ]", 60), ('""', 0), ('"a"', 60), ("[[]]", 210),
                                        ('["", ""]', 190), ('{"a": 0}', 300), ('["[]", "{}"]', 310),
                                        ("1" * 20, 40), ("9" * 19, 40), ("-" + "1" * 5000, 40), ("1" * 19, 0), ("1" * 18, 0),
                                        ("1.2345678901234567", 0), ('"%s"' % ("1" * 20), 60)])
def test_what_holds_nothing_counts_less_than_what_holds_something(text, size):
    assert capped_replies.memory_for_values(text, float("inf")) == size


def test_many_empty_values_that_fit_are_not_counted_one_by_one(monkeypatch):
    monkeypatch.setattr(capped_replies, "memory_for_values", lambda text, enough: pytest.fail("the values were counted"))
    for empty in ("{}", "[]"):
        assert not capped_replies.holds_too_many_values("[" + ",".join([empty] * 690_000) + "]", capped_replies.MEMORY_FOR_VALUES)


def test_the_quick_look_never_lets_more_through_than_the_count():
    shuffled = random.Random(7)
    for _ in range(3000):
        text = "".join(shuffled.choices(["{}", "[]", "{", "}", "[", "]", '"', '""', ",", ":", " ", "\\", "7" * 20, "a"], k=12))
        needed = capped_replies.memory_for_values(text, float("inf"))
        assert not capped_replies.holds_too_many_values(text, needed), text
        assert needed == 0 or capped_replies.holds_too_many_values(text, needed - 1), text


@pytest.mark.parametrize("start, memory", [(b"", 1500), ("\u2019".encode(), 1500), (b"\\u2019", 1500), (b"\\udead", 1500),
                                           ("\U0001f600".encode(), 2700), ("\U0010ffff".encode(), 2700),
                                           (b"\\ud83d\\ude00", 2700), (b"\\uD83D\\uDE00", 2700)])
def test_a_message_without_values_counts_by_its_length_and_more_beside_a_wide_character(start, memory):
    message = start.ljust(1000, b"a")
    capped_replies.refuse_a_message_too_large(message, memory)
    with pytest.raises(capped_replies.TooMuchInside):
        capped_replies.refuse_a_message_too_large(message, memory - 1)


def test_a_message_too_large_by_its_length_is_refused_without_looking_for_values(monkeypatch):
    monkeypatch.setattr(capped_replies, "memory_for_values", lambda text, enough: pytest.fail("the values were counted"))
    with pytest.raises(capped_replies.TooMuchInside):
        capped_replies.refuse_a_message_too_large("\U0001f600".encode() * 1000, 4000)


def test_a_reply_is_gathered_only_as_far_as_its_text_alone_fits_the_memory():
    body = SentBody(*[b"a" * MIB] * 40)
    counted = capped_replies.CountedStream(httpx.Response(200, stream=body), 64 * MIB, 9 * MIB)

    async def read():
        return [piece async for piece in counted]
    with pytest.raises(capped_replies.ReplyTooLarge):
        asyncio.run(read())
    assert body.read == 7


def answer_with(monkeypatch, body, content_type="application/json"):
    real_client, asked = httpx.AsyncClient, []

    def answer(request):
        asked.append(request.url.path)
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p"})
        return httpx.Response(200, headers={"content-type": content_type}, stream=SentBody(body))
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **settings: real_client(
        **{**settings, "transport": httpx.MockTransport(answer)}))
    return asked


LONG_TEXT = "a, [b], {c}, \"d\" \\ \u00fc \U0001f600\n" * 200_000


async def tool_answer(body, content_type):
    client = mcp_manager._capped_client()
    async with client, client.stream("POST", HOME) as answer:
        return await answer.aread()


@pytest.mark.parametrize("content_type, start, end", [("application/json", b"", b""), ("text/event-stream", b"data: ", b"\n\n")])
def test_a_tool_result_of_a_few_megabytes_arrives_whole(monkeypatch, content_type, start, end):
    result = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": LONG_TEXT}]}}
    body = start + json.dumps(result, ensure_ascii=False).encode() + end
    assert len(body) > 5 * MIB
    answer_with(monkeypatch, body, content_type)
    assert asyncio.run(tool_answer(body, content_type)) == body


def test_events_arrive_as_they_come_and_whole(monkeypatch):
    pieces = [b": ping\r\n\r", b"\ndata: 1\n", b"\ndata: 2\r\r", b"data: 3"]
    answer = httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=SentBody(*pieces))

    async def read():
        await mcp_manager._cap_what_is_kept_whole(answer)
        return [piece async for piece in answer.aiter_raw()]
    got = asyncio.run(read())
    assert b"".join(got) == b"".join(pieces) and len(got) == 3


@pytest.mark.parametrize("hidden_by", [b'event: "\n', b': "\n', b'data: "\n\n'])
def test_a_quote_outside_the_data_never_hides_the_values_of_an_event(monkeypatch, hidden_by):
    body = hidden_by + b"data: [" + b"[]," * 700_000 + b"0]\n\n"
    answer_with(monkeypatch, body, "text/event-stream")
    with pytest.raises(capped_replies.TooMuchInside):
        asyncio.run(tool_answer(body, "text/event-stream"))


def test_a_comfyui_history_with_many_pictures_is_read(monkeypatch):
    pictures = [{"filename": f"starfire_{n:05}_.png", "subfolder": "", "type": "output"} for n in range(5000)]
    workflow = {str(n): {"class_type": "KSampler", "inputs": {"seed": n, "text": "a cat, a dog"}} for n in range(5000)}
    history = {"p": {"prompt": [1, "p", workflow], "outputs": {"9": {"images": pictures}}}}
    answer_with(monkeypatch, json.dumps(history).encode())
    outputs = asyncio.run(comfyui_client._queue_and_wait(HOME, {}))
    assert len(comfyui_client._extract_file_refs(outputs)) == 5000


def test_a_comfyui_history_that_is_too_large_is_not_asked_for_again(monkeypatch):
    monkeypatch.setattr(comfyui_client, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(comfyui_client, "GENERATE_TIMEOUT", 3)
    asked = answer_with(monkeypatch, b'{"p": [' + b"[]," * MIB + b"0]}")
    with pytest.raises(RuntimeError, match="too large to read"):
        asyncio.run(comfyui_client._queue_and_wait(HOME, {}))
    assert asked == ["/prompt", "/history/p"]


def test_a_long_chat_is_read_to_its_end(monkeypatch):
    piece = "word, " * 100
    event = b"data: %s\n\n" % json.dumps({"choices": [{"index": 0, "delta": {"content": piece}}]}).encode()
    answer_with(monkeypatch, event * 20_000 + b"data: [DONE]\n\n", "text/event-stream")
    assert sum(len(text) for kind, text in chat_with(CHAT_ADDRESSES[2])) == 20_000 * len(piece)


def test_a_model_list_with_thousands_of_entries_is_read():
    models = [{"id": f"maker/model-{n}", "object": "model", "created": n, "owned_by": "maker",
               "pricing": {"prompt": "0.1", "completion": "0.2"}, "context_length": 131072} for n in range(9000)]
    assert len(capped_replies.parsed_json(json.dumps({"data": models}).encode())["data"]) == 9000


def test_a_picture_of_many_megabytes_is_read(monkeypatch):
    encoded = "QUJD" * (5 * MIB)
    answer_with(monkeypatch, json.dumps({"data": [{"b64_json": encoded, "revised_prompt": "caf\u00e9 \u2019"}]},
                                        ensure_ascii=False).encode())
    assert asyncio.run(media_generation.generate_image("a cat", HOME, "k")) == b"ABC" * (5 * MIB)


def test_a_huge_reply_with_wide_characters_is_refused_before_it_is_decoded():
    with pytest.raises(capped_replies.TooMuchInside):
        capped_replies.parsed_json(b'["\xf0\x9f\x98\x80' + b"a" * (8 * MIB) + b'"]')


@pytest.mark.parametrize("wide", ["\U0001f600", "\U0010ffff"])
def test_a_reply_with_a_wide_character_is_read_up_to_eight_megabytes(wide):
    text = f'["{wide}'.encode().ljust(8 * MIB - 2, b"a")
    assert capped_replies.parsed_json(text + b'"]')[0].startswith(wide)
    with pytest.raises(capped_replies.TooMuchInside):
        capped_replies.parsed_json(text + b'a"]')


@pytest.mark.parametrize("text", ['["' + "[],{}," * MIB + '"]', '["' + '\\",[' * MIB + '"]', '["' + "\\\\" * MIB + '", 1]'])
def test_signs_inside_a_text_do_not_count_as_values(text):
    assert capped_replies.parsed_json(text) == json.loads(text)


@pytest.mark.parametrize("sent", ['["\\\\",' + "[]," * MIB + "0]", b"[" + b"{}," * MIB + b"0]", "[" * 100_000,
                                  ("[" + "[]," * MIB + "0]").encode("utf-16"),
                                  '["\u2200",'.encode("utf-16-le") + ("[]," * MIB + "0]").encode("utf-16-le")])
def test_a_reply_with_too_many_values_or_levels_is_refused(sent):
    with pytest.raises(capped_replies.TooMuchInside) as refused:
        capped_replies.parsed_json(sent)
    assert isinstance(refused.value, httpx.HTTPError) and isinstance(refused.value, ValueError)


def arguments_event(text, index=0):
    return one_call(index, text, name="write_file")


def anthropic_events(kind, **fields):
    return f"event: {kind}\ndata: {json.dumps(fields)}\n\n".encode()


OPENAI_END = b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}\n\n'
ANTHROPIC_START = anthropic_events("content_block_start", index=0, content_block={"type": "tool_use", "id": "t", "name": "f"})
ANTHROPIC_END = anthropic_events("message_delta", delta={"stop_reason": "tool_use"})


def anthropic_piece(text):
    return anthropic_events("content_block_delta", index=0, delta={"type": "input_json_delta", "partial_json": text})


def ollama_call(arguments):
    return json.dumps({"message": {"tool_calls": [{"function": {"name": "f", "arguments": arguments}}]}}).encode() + b"\n"


def test_endless_packed_tool_arguments_end_early_and_leave_the_server_free(sent_with):
    sent_with(SentBody(gzip.compress(arguments_event("a" * 200) * 200_000)), "gzip")
    turns = []

    async def others():
        while True:
            turns.append(1)
            await asyncio.sleep(0)

    async def read():
        watching = asyncio.create_task(others())
        try:
            return [item async for item in chat_stream._stream_from(CHAT_ADDRESSES[2], None, "m", [], None, None)]
        finally:
            watching.cancel()
    assert asyncio.run(asyncio.wait_for(read(), 60)) == [("error", chat_stream.ENDLESS_REPLY)]
    assert len(turns) > 40


ENDLESS_CALLS = {
    "openai pieces": (CHAT_ADDRESSES[2], [arguments_event("a" * MIB)] * 40 + [OPENAI_END]),
    "openai calls": (CHAT_ADDRESSES[2], [b"".join(arguments_event("", n * 1000 + at) for at in range(1000))
                                        for n in range(40)] + [OPENAI_END]),
    "openai names": (CHAT_ADDRESSES[2], [one_call(n, "", name="a" * MIB) for n in range(40)] + [OPENAI_END]),
    "openai values": (CHAT_ADDRESSES[2], [arguments_event("[" + "[]," * 100_000 + "0]", n) for n in range(20)] + [OPENAI_END]),
    "anthropic pieces": (CHAT_ADDRESSES[1], [ANTHROPIC_START] + [anthropic_piece("a" * MIB)] * 40 + [ANTHROPIC_END]),
    "ollama texts": (CHAT_ADDRESSES[0], [ollama_call({"text": "a" * MIB})] * 40),
    "ollama values": (CHAT_ADDRESSES[0], [ollama_call({"list": [[]] * 100_000})] * 20),
    "ollama values in a text": (CHAT_ADDRESSES[0], [ollama_call("[" + "[]," * 100_000 + "0]")] * 20),
}


@pytest.mark.parametrize("address, pieces", ENDLESS_CALLS.values(), ids=ENDLESS_CALLS)
def test_a_reply_with_too_much_in_its_tool_calls_is_stopped(sent_with, address, pieces):
    sent_with(SentBody(*pieces), "")
    said = chat_with(address)
    assert said[-1] == ("error", chat_stream.ENDLESS_REPLY)


@pytest.mark.parametrize("address", CHAT_ADDRESSES)
def test_a_line_without_an_end_is_not_gathered_for_long(sent_with, address):
    body = SentBody(*[b"a" * MIB] * 40)
    sent_with(body, "")
    assert chat_with(address) == [("error", chat_stream.ENDLESS_REPLY)]
    assert body.read < 12


LARGE_ARGUMENT = {"path": "a.csv", "content": "1,2,\"b\"\n" * 500_000}
LARGE_CALLS = {
    "openai": (CHAT_ADDRESSES[2], [arguments_event(json.dumps(LARGE_ARGUMENT)), OPENAI_END]),
    "anthropic": (CHAT_ADDRESSES[1], [ANTHROPIC_START, anthropic_piece(json.dumps(LARGE_ARGUMENT)), ANTHROPIC_END]),
    "ollama": (CHAT_ADDRESSES[0], [ollama_call(LARGE_ARGUMENT)]),
}


@pytest.mark.parametrize("address, pieces", LARGE_CALLS.values(), ids=LARGE_CALLS)
def test_a_tool_argument_of_a_few_megabytes_arrives_whole(sent_with, address, pieces):
    sent_with(SentBody(*pieces), "")
    [(kind, [call])] = chat_with(address)
    assert kind == "tool_calls" and call["arguments"] == LARGE_ARGUMENT


TABLE = {"rows": [[12.5, 7.25, 3.75, 9.5]] * 180_000}


@pytest.mark.parametrize("address, pieces", [
    (CHAT_ADDRESSES[2], [arguments_event(json.dumps(TABLE)), OPENAI_END]),
    (CHAT_ADDRESSES[1], [ANTHROPIC_START, anthropic_piece(json.dumps(TABLE)), ANTHROPIC_END]),
    (CHAT_ADDRESSES[0], [ollama_call(TABLE)])], ids=["openai", "anthropic", "ollama"])
def test_a_tool_call_with_a_large_table_of_numbers_arrives_whole(sent_with, address, pieces):
    sent_with(SentBody(*pieces), "")
    [(kind, [call])] = chat_with(address)
    assert kind == "tool_calls" and call["arguments"] == TABLE


CUT = '{"path": "a.csv", "content": "1,2'
CUT_ARGUMENTS = {"in a text": CUT, "after a number too large": '{"n": 1e999, "path": "a', "after no number": '{"n": NaN',
                 "after a long number": '{"n": ' + "1" * 5000, "deep inside": '{"a": ' + NO_STEPS}


@pytest.mark.parametrize("cut", CUT_ARGUMENTS.values(), ids=CUT_ARGUMENTS)
@pytest.mark.parametrize("address, pieces", [
    (CHAT_ADDRESSES[2], lambda cut: [arguments_event(cut), OPENAI_END]),
    (CHAT_ADDRESSES[1], lambda cut: [ANTHROPIC_START, anthropic_piece(cut), ANTHROPIC_END]),
    (CHAT_ADDRESSES[0], lambda cut: [ollama_call(cut)])], ids=["openai", "anthropic", "ollama"])
def test_a_tool_call_with_cut_arguments_never_runs(sent_with, address, pieces, cut):
    sent_with(SentBody(*pieces(cut)), "")
    assert chat_with(address) == [("error", chat_stream.CUT_CALL)]


@pytest.mark.parametrize("nothing", ["", " ", "{}"])
def test_a_tool_call_without_arguments_still_runs(sent_with, nothing):
    sent_with(SentBody(arguments_event(nothing), OPENAI_END), "")
    [(kind, [call])] = chat_with(CHAT_ADDRESSES[2])
    assert kind == "tool_calls" and call["arguments"] == {}


def test_an_app_is_told_when_its_stream_ends_in_the_middle_of_a_tool_call(monkeypatch):
    got, _ = guarded_pieces(monkeypatch, [SHORT_TEXT, one_call(0, CUT, name="write_file")])
    assert got == SHORT_TEXT + refused_app_stream(app_key_api.CUT_CALL)
    assert "must not be run" in app_key_api.CUT_CALL


def refused_app_stream(reason):
    return app_key_api.sse(app_key_api.error_body(reason, "upstream_error"))


@pytest.mark.parametrize("ending", [b"", OPENAI_END], ids=["alone", "with its end"])
def test_a_tool_call_too_large_for_an_app_is_refused_whole_and_says_not_to_run_it(monkeypatch, ending):
    got, _ = guarded_pieces(monkeypatch, [SHORT_TEXT, one_call(0, "a" * 40_000) + ending, OPENAI_END])
    assert got == SHORT_TEXT + refused_app_stream(app_key_api.TOO_LONG)
    assert "must not be run" in app_key_api.TOO_LONG


@pytest.mark.parametrize("extra", ["[]," * 700_000 + "0", NO_STEPS + "]" * len(NO_STEPS)], ids=["values", "levels"])
def test_an_event_that_cannot_be_checked_never_reaches_an_app(monkeypatch, extra):
    event = b'data: {"choices": [{"index": 0, "delta": {"content": "unseen"}}], "x": [%s]}\n\n' % extra.encode()
    monkeypatch.setattr(app_key_api, "MAX_REPLY_BYTES", 8 * MIB)

    async def read():
        return b"".join([data async for data in screen_checks.guarded_openai_stream(
            one_piece(event), "", "", "m", 8 * MIB, b"refused")])
    assert asyncio.run(read()) == b"refused"


async def one_piece(piece):
    yield piece


@pytest.mark.parametrize("extra", ["[]," * MIB + "0", NO_STEPS + "]" * len(NO_STEPS)], ids=["values", "levels"])
def test_a_whole_reply_that_cannot_be_checked_never_reaches_an_app(extra):
    content = b'{"choices": [], "x": [%s]}' % extra.encode()
    with pytest.raises(capped_replies.ReplyTooLarge):
        screen_checks.guarded_openai_whole(content, "", "")


def whole_app_reply(monkeypatch, content):
    answer_with(monkeypatch, content)
    return asyncio.run(app_key_api.forward_whole(SimpleNamespace(base_url=HOME), None, {"model": "m", "messages": []},
                                                 SimpleNamespace(name="k", user_id="u"))).body


def test_a_long_whole_reply_with_the_chances_of_every_word_reaches_the_app(monkeypatch):
    word = {"token": " the", "logprob": -0.123, "bytes": [32, 116, 104, 101]}
    words = [{**word, "top_logprobs": [word] * 20}] * 4000
    content = json.dumps({"choices": [{"message": {"content": "the"}, "logprobs": {"content": words}}]}).encode()
    assert whole_app_reply(monkeypatch, content) == content


def test_a_whole_reply_that_is_too_long_is_refused_without_talk_of_a_tool_call(monkeypatch):
    for content in (b'{"choices": [], "x": [%s0]}' % (b"[]," * MIB), b" " * (app_key_api.MAX_REPLY_BYTES + 1)):
        with pytest.raises(app_key_api.ApiRefusal) as refused:
            whole_app_reply(monkeypatch, content)
        assert (refused.value.status, refused.value.message) == (502, app_key_api.WHOLE_REPLY_TOO_LONG)
    assert "too long" in app_key_api.WHOLE_REPLY_TOO_LONG and "tool" not in app_key_api.WHOLE_REPLY_TOO_LONG


def test_words_in_a_tool_call_that_is_nested_too_deeply_are_still_seen():
    deep = '{"t": "\\u0068ello", "x": %s}' % (NO_STEPS + "]" * len(NO_STEPS))
    assert "hello" in content_screen.call_arguments({"function": {"arguments": deep}})
    with pytest.raises(capped_replies.TooMuchInside):
        content_screen.call_arguments({"function": {"arguments": deep[:-1] + ', "u": "\\o"}'}})


def test_words_hidden_in_a_tool_call_that_cannot_be_checked_never_reach_an_app():
    hidden = '{"t": "\\u0068ello", "x": [%s0]}' % ("[]," * MIB)
    call = {"function": {"name": "f", "arguments": hidden}}
    with pytest.raises(capped_replies.TooMuchInside):
        screen_checks.guarded_openai_whole(json.dumps({"choices": [{"message": {"tool_calls": [call]}}]}).encode(), "", "")

    async def read():
        return b"".join([data async for data in screen_checks.guarded_openai_stream(
            one_piece(one_call(0, hidden) + OPENAI_END), "", "", "m", 16 * MIB, b"refused")])
    assert asyncio.run(read()) == b"refused"


def test_a_model_list_full_of_empty_values_is_not_read(sent_with):
    body = b'{"models": [], "x": [%s0]}' % (b"[]," * 300_000)
    assert len(body) < connection_health.MAX_LIST_BYTES
    sent_with(SentBody(body), "")
    assert listed_at_home() == (None, connection_health.BAD_ANSWER)


def test_what_a_model_wrote_is_never_read_as_json_with_too_many_values():
    text = "[" + "[]," * MIB + "0]"
    with pytest.raises(capped_replies.TooMuchInside):
        content_screen.call_arguments({"function": {"arguments": text}})
    assert remote_rules.parsed_arguments(text) == text
    assert remote_rules.is_json_reply(text) is False


class Drip(httpx.AsyncByteStream):

    def __init__(self, count=100_000):
        self.count = count

    async def __aiter__(self):
        for _ in range(self.count):
            await asyncio.sleep(0.005)
            yield b" "


@pytest.fixture
def allowed(monkeypatch):
    seconds, real_limit = [], getattr(capped_replies, "no_longer_than", None)

    @contextlib.asynccontextmanager
    async def shorter(allowed_seconds):
        seconds.append(allowed_seconds)
        async with real_limit(allowed_seconds and allowed_seconds / 1000):
            yield
    for module in (capped_replies, image_search, mcp_oauth):
        monkeypatch.setattr(module, "no_longer_than", shorter, raising=False)
    return seconds


async def sends_a_file():
    store = attachments.AttachmentStore(os.environ["TMPDIR"])
    kept = await store.save("cat.png", "image/png", one_piece(b"\x89PNG\r\n\x1a\n"))
    with contextlib.suppress(httpx.HTTPError):
        await attachments.upload_to_endpoint(store, kept, HOME, None, "the server")


async def without_its_error(question):
    with contextlib.suppress(httpx.HTTPError, RuntimeError, app_key_api.HTTPException):
        await question()


@pytest.mark.parametrize("question", [*SHORT_QUESTIONS, asks_what_a_model_can_do, speaks, draws, asks_arty_for_its_devices,
                                      sends_a_file])
def test_a_reply_that_drips_in_ends_in_time(endless, allowed, monkeypatch, tmp_path, question):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("arty_devices.brain_key", lambda: "k")
    monkeypatch.setattr("arty_devices.brain_address", lambda: HOME)
    endless.answer = lambda request: httpx.Response(200, stream=Drip())
    asyncio.run(asyncio.wait_for(without_its_error(question), 10))
    assert allowed and None not in allowed


@pytest.mark.parametrize("question, seconds", [
    (draws, media_generation.TIMEOUT), (draws_with_the_image_service, image_service.TIMEOUT_SECONDS),
    (speaks, 600), (sends_a_file, attachments.UPLOAD_DEADLINE_SECONDS)])
def test_what_takes_long_by_itself_has_its_own_total_time(endless, allowed, monkeypatch, tmp_path, question, seconds):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(image_service, "read_key", lambda path: "k")
    endless.answer = lambda request: httpx.Response(200, content=b'{"id": "f"}')
    with contextlib.suppress(image_service.ImageServiceError):
        asyncio.run(without_its_error(question))
    assert allowed == [seconds] and seconds > capped_replies.MAX_WAIT_SECONDS


def test_a_speech_that_takes_longer_than_a_minute_to_arrive_is_heard_to_its_end(endless, allowed):
    endless.answer = lambda request: httpx.Response(200, stream=Drip(16))
    assert asyncio.run(media_generation.generate_audio("hello", HOME, "")) == b" " * 16


DOWNLOADS = (gets_files_from_comfyui, gets_a_checkpoint, gets_a_voice)
NOT_ASKED_BY_ITSELF = ("connects_to_tools", "connects_to_older_tools")


@pytest.mark.parametrize("question", [question for question in KEEP_THE_REPLY
                                      if question not in DOWNLOADS and question.__name__ not in NOT_ASKED_BY_ITSELF])
def test_a_reply_from_outside_that_drips_in_ends_in_time(outside, allowed, tmp_path, question):
    outside(Drip(), content_type=SHOWN_AS.get(question, "application/json"))
    ask_outside(question, tmp_path)
    assert allowed and None not in allowed


@pytest.mark.parametrize("question", [gets_files_from_comfyui, gets_a_checkpoint])
def test_a_slow_download_that_still_makes_progress_is_not_ended(outside, allowed, tmp_path, question):
    outside(Drip(60), content_type="image/png")
    assert ask_outside(question, tmp_path) is None


def test_a_slow_voice_that_still_makes_progress_is_not_ended(outside, allowed, tmp_path):
    outside(Drip(60))
    ask_outside(gets_a_voice, tmp_path)
    assert [path.read_bytes() for path in tmp_path.glob("*.onnx")] == [b" " * 60]


@pytest.mark.parametrize("address", CHAT_ADDRESSES)
def test_a_refusal_that_drips_in_tells_its_status_in_time(sent_with, allowed, address):
    sent_with(Drip(), "", status=503)
    [(kind, said)] = chat_with(address)
    assert kind == "error" and "503" in said


def test_a_slow_chat_that_still_makes_progress_is_not_ended(sent_with, allowed):
    class SlowChat(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(60):
                await asyncio.sleep(0.005)
                yield SHORT_TEXT
    sent_with(SlowChat(), "")
    assert chat_with(CHAT_ADDRESSES[2]) == [("delta", "ok")] * 60


def test_the_time_limits_fit_what_is_waited_for():
    assert capped_replies.MAX_WAIT_SECONDS <= 30 < image_search.DOWNLOAD_SECONDS <= 60


@pytest.mark.parametrize("text, size", [("\u00fc" * 100, 200), ("\U0001f600", 4), ("\ud800", 3)],
                         ids=["two bytes", "four bytes", "half a character"])
def test_kept_arguments_are_counted_in_bytes_also_with_half_a_character(text, size):
    empty, filled = (screen_checks.OpenAIStreamGuard("", "") for _ in range(2))
    empty.keep_arguments(0, "")
    filled.keep_arguments(0, text)
    assert filled.kept_bytes() - empty.kept_bytes() == size


def answered(status=200, **headers):
    body = SentBody(gzip.compress(b"a body"))
    return httpx.Response(status, headers={name.replace("_", "-"): value for name, value in headers.items()}, stream=body), body


def test_a_page_that_is_not_json_nor_unicode_still_reaches_the_reader(monkeypatch):
    answer_with(monkeypatch, b"<p>caf\xe9</p>", "text/html")
    assert asyncio.run(tool_answer(b"", "")) == b"<p>caf\xe9</p>"


def test_a_redirect_loses_its_body_and_its_connection_is_closed():
    closed = []

    class Closing(SentBody):
        async def aclose(self):
            closed.append(True)
    answer = httpx.Response(302, headers={"location": "/moved", "content-encoding": "gzip"}, stream=Closing(b"x"))

    async def read():
        await capped_replies.drop_the_body_of_a_redirect(answer)
        return await answer.aread()
    assert asyncio.run(read()) == b"" and closed == [True]
    assert "content-encoding" not in answer.headers


def test_an_answer_without_a_place_to_go_keeps_its_body():
    answer, _ = answered(302, content_encoding="gzip")

    async def read():
        await capped_replies.drop_the_body_of_a_redirect(answer)
        return await answer.aread()
    assert asyncio.run(read()) == b"a body"


@pytest.mark.parametrize("content_type", ["application/json", "text/event-stream"])
def test_a_counted_answer_is_unpacked_once_and_no_longer_says_how_it_was_sent(content_type):
    answer = httpx.Response(200, headers={"content-type": content_type, "content-encoding": "gzip", "content-length": "33"},
                            stream=SentBody(gzip.compress(b"[1]")))

    async def read():
        await mcp_manager._cap_what_is_kept_whole(answer)
        return await answer.aread()
    assert asyncio.run(read()) == b"[1]"
    assert not capped_replies.HEADERS_OF_THE_SENT_BYTES & set(answer.headers)


def test_a_refusal_that_calls_itself_an_event_stream_has_a_limit(monkeypatch):
    monkeypatch.setattr(mcp_manager, "MAX_JSON_REPLY_BYTES", MIB, raising=False)
    monkeypatch.setattr(mcp_manager, "MAX_LONG_REPLY_BYTES", MIB, raising=False)
    body = SentBody(*[b"data: " + b"a" * 100_000 + b"\n\n"] * 100)
    answer = httpx.Response(500, headers={"content-type": "text/event-stream"}, stream=body)

    async def read():
        await mcp_manager._cap_what_is_kept_whole(answer)
        return await answer.aread()
    with pytest.raises(capped_replies.ReplyTooLarge):
        asyncio.run(read())
    assert body.read < 20
