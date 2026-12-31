import asyncio
import gzip
import json
import os
import socket
import subprocess
import sys
import threading
import tracemalloc
import zlib
from types import SimpleNamespace

import httpcore
import httpx
import pytest
from fastapi import HTTPException

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import app_key_api
import arty_devices
import attachments
import capped_replies
import change_watch
import chat_stream
import comfyui_client
import connection_health
import deep_research
import embeddings
import image_search
import image_service
import mcp_manager
import mcp_oauth
import media_generation
import model_checks
import model_endpoints
import pinned_addresses
import piper_tts
import routes
import screen_checks
import screen_look
import web_search

MIB = 1024 * 1024
HOME = "http://192.168.50.10:11434"
MOST_PIECES_READ = 5


class EndlessServer:

    def __init__(self, status=200, piece=b" " * MIB):
        self.status, self.piece, self.read, self.encodings = status, piece, 0, []

    def answer(self, request):
        async def endless():
            for _ in range(600):
                self.read += 1
                yield self.piece
        self.encodings.append(request.headers.get("accept-encoding"))
        return httpx.Response(self.status, content=endless())


@pytest.fixture(name="endless")
def endless_server(monkeypatch):
    server, real_client = EndlessServer(), httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **settings: real_client(
        **{**settings, "transport": httpx.MockTransport(server.answer)}))
    return server


async def asks_the_embedding():
    assert await embeddings.embed("hello", HOME) is None


async def asks_what_a_model_can_do():
    assert await screen_look.ollama_capabilities(HOME, None, "m") is None


async def asks_which_server_it_is():
    assert await model_endpoints.identify_backend(HOME) is None


async def looks_for_servers():
    assert await model_endpoints.discover_servers() == []


async def asks_which_api_it_speaks():
    assert await model_endpoints.filing_for_local_server("http://localhost:11434") is None


async def tries_a_new_connection():
    ok, _ = await routes._probe_endpoint(HOME, None)
    assert ok is False


async def warms_a_model():
    added = routes.endpoints.add(HOME, kind="ollama")
    assert await routes.warm({"endpoint_id": added.id, "model": "m"}) == {"ok": True}


async def warms_arty():
    await routes._warm_brain_model(routes.endpoints.add("http://192.168.50.9:8000/v1", kind="api-key"), "Arty")


SHORT_QUESTIONS = [asks_the_embedding, asks_which_server_it_is, looks_for_servers, asks_which_api_it_speaks,
                   tries_a_new_connection, warms_a_model, warms_arty]


@pytest.mark.parametrize("question", SHORT_QUESTIONS)
def test_an_endless_reply_to_a_short_question_is_cut_off(endless, question):
    asyncio.run(question())
    assert endless.encodings and set(endless.encodings) == {"identity"}
    assert endless.read <= MOST_PIECES_READ * len(endless.encodings)


def test_an_endless_description_of_a_model_is_cut_off(endless, monkeypatch):
    monkeypatch.setattr(screen_look, "MAX_JSON_REPLY_BYTES", 2 * MIB)
    asyncio.run(asks_what_a_model_can_do())
    assert endless.read <= MOST_PIECES_READ


async def speaks():
    await media_generation.generate_audio("hello", HOME, "")


async def draws():
    await media_generation.generate_image("a cat", HOME, "")


async def draws_with_the_image_service():
    await image_service.generate_image(image_service.ImageService(url=HOME, key_file=""), "a cat")


async def asks_arty_for_its_devices():
    await arty_devices.ask_brain("GET", "/v1/devices")


@pytest.mark.parametrize("module, limit, ask, error", [
    (media_generation, "MAX_LONG_REPLY_BYTES", speaks, RuntimeError),
    (media_generation, "MAX_PICTURE_REPLY_BYTES", draws, RuntimeError),
    (image_service, "MAX_PICTURE_REPLY_BYTES", draws_with_the_image_service, image_service.ImageServiceError),
    (arty_devices, "MAX_JSON_REPLY_BYTES", asks_arty_for_its_devices, HTTPException)])
def test_an_endless_picture_sound_or_list_of_devices_is_cut_off(endless, monkeypatch, module, limit, ask, error):
    monkeypatch.setattr(module, limit, 2 * MIB)
    monkeypatch.setattr(image_service, "read_key", lambda path: "k")
    monkeypatch.setattr(arty_devices, "brain_key", lambda: "k")
    monkeypatch.setattr(arty_devices, "brain_address", lambda: HOME)
    with pytest.raises(error):
        asyncio.run(ask())
    assert 0 < endless.read <= MOST_PIECES_READ


def test_an_endless_answer_to_a_sent_file_is_cut_off(endless, tmp_path):
    async def picture():
        yield b"\x89PNG\r\n\x1a\n"

    store = attachments.AttachmentStore(str(tmp_path))
    kept = asyncio.run(store.save("cat.png", "image/png", picture()))
    with pytest.raises(capped_replies.ReplyTooLarge):
        asyncio.run(attachments.upload_to_endpoint(store, kept, HOME, None, "the server"))
    assert 0 < endless.read <= MOST_PIECES_READ


@pytest.mark.parametrize("address", [HOME, "https://api.anthropic.com", "https://models.example.com/v1"])
@pytest.mark.parametrize("status", [200, 500])
def test_an_endless_answer_or_refusal_in_a_chat_ends_with_a_plain_error(endless, monkeypatch, address, status):
    endless.status = status
    monkeypatch.setattr(chat_stream, "MAX_LONG_REPLY_BYTES", 2 * MIB)

    async def read():
        return [item async for item in chat_stream._stream_from(address, None, "m", [], None, None)]
    [(kind, said)] = asyncio.run(read())
    assert kind == "error" and (said == chat_stream.ENDLESS_REPLY) is (status == 200)
    assert endless.read <= MOST_PIECES_READ


def test_an_endless_stream_to_an_app_ends_with_an_error(monkeypatch):
    monkeypatch.setattr(app_key_api, "MAX_STREAMED_REPLY_BYTES", 3 * MIB)
    server, closed = EndlessServer(), []

    async def close():
        closed.append(1)

    async def read():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server.answer)) as client:
            async with client.stream("GET", HOME) as upstream:
                return [chunk async for chunk in app_key_api.relayed_bytes(upstream, close, SimpleNamespace(name="k"), "m")]
    *passed, last = asyncio.run(read())
    assert len(passed) == 3 and app_key_api.TOO_LONG.encode() in last and closed == [1]


def test_a_short_compressed_reply_is_still_read():
    def answer(request):
        return httpx.Response(201, headers={"content-encoding": "gzip", "server": "arty-engine/1"},
                              stream=SentBody(gzip.compress(b'{"models": []}')))

    async def ask():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await capped_replies.asked_with_a_cap(client, "GET", HOME)
    told = asyncio.run(ask())
    assert (told.status_code, told.json(), told.headers.get_list("server")) == (201, {"models": []}, ["arty-engine/1"])


class SentBody(httpx.AsyncByteStream):

    def __init__(self, *pieces):
        self.pieces, self.read = pieces, 0

    async def __aiter__(self):
        for piece in self.pieces:
            self.read += 1
            yield piece


@pytest.fixture(name="sent_with")
def reply_sent_with(monkeypatch):
    real_client, asked = httpx.AsyncClient, []

    def set_up(body, encoding, status=200):
        def answer(request):
            asked.append(request.headers.get("accept-encoding"))
            return httpx.Response(status, headers={"content-encoding": encoding} if encoding else {}, stream=body)
        monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **settings: real_client(
            **{**settings, "transport": httpx.MockTransport(answer)}))
        return asked
    return set_up


CHAT_ADDRESSES = [HOME, "https://api.anthropic.com", "https://models.example.com/v1"]


def chat_with(address):
    async def read():
        return [item async for item in chat_stream._stream_from(address, None, "m", [], None, None)]
    return asyncio.run(read())


def listed_at_home():
    endpoint = SimpleNamespace(id="e", base_url=HOME, provider="ollama", label="")
    return asyncio.run(connection_health.models_or_failure(endpoint, lambda endpoint: None))


def relayed_to_an_app():
    async def read():
        async with app_key_api.upstream_client() as client:
            async with client.stream("GET", HOME) as upstream:
                return [chunk async for chunk in app_key_api.relayed_bytes(upstream, nothing_to_close, SimpleNamespace(
                    name="k", user_id="u"), "m")]
    return b"".join(asyncio.run(read()))


def whole_for_an_app():
    async def read():
        async with app_key_api.upstream_client() as client:
            async with client.stream("GET", HOME) as upstream:
                return await app_key_api.capped_reply(upstream)
    return asyncio.run(read())


async def nothing_to_close():
    return None


@pytest.mark.parametrize("encoding", ["gzip, gzip", "deflate", "br", "zstd", "identity, gzip"])
def test_a_reply_in_another_encoding_is_refused_before_a_byte_is_read(sent_with, encoding):
    body = SentBody(gzip.compress(gzip.compress(b'{"models": []}')))
    asked = sent_with(body, encoding)
    for question in SHORT_QUESTIONS:
        asyncio.run(question())
    for address in CHAT_ADDRESSES:
        [(kind, _)] = chat_with(address)
        assert kind == "error"
    assert listed_at_home() == (None, connection_health.BAD_ANSWER)
    assert app_key_api.UPSTREAM_FAILED.encode() in relayed_to_an_app()
    with pytest.raises(httpx.HTTPError):
        whole_for_an_app()
    assert body.read == 0 and len(asked) > len(SHORT_QUESTIONS)


@pytest.mark.parametrize("address", CHAT_ADDRESSES)
def test_every_chat_asks_for_a_reply_that_is_not_packed(sent_with, address):
    asked = sent_with(SentBody(b""), "")
    chat_with(address)
    assert asked and set(asked) == {"identity"}


@pytest.mark.parametrize("address", CHAT_ADDRESSES)
def test_a_refusal_in_another_encoding_still_tells_its_status(sent_with, address):
    body = SentBody(gzip.compress(gzip.compress(b"no")))
    sent_with(body, "gzip, gzip", status=503)
    [(kind, said)] = chat_with(address)
    assert kind == "error" and "503" in said and body.read == 0


def test_getting_a_model_asks_for_and_takes_only_what_is_not_packed_twice(sent_with, monkeypatch):
    monkeypatch.setattr(routes, "chosen_backend_url", lambda *known: HOME)
    body = SentBody(gzip.compress(gzip.compress(b"{}")))
    asked = sent_with(body, "gzip, gzip")

    async def pull():
        answer = await routes.pull_model({"model": "m"})
        return "".join([line if isinstance(line, str) else line.decode() async for line in answer.body_iterator])
    assert "cannot get the model" in asyncio.run(pull())
    assert asked == ["identity"] and body.read == 0


ASKED_FOR_A_BOMB = [lambda: asyncio.run(tries_a_new_connection()), lambda: asyncio.run(asks_the_embedding()), listed_at_home,
                    lambda: asyncio.run(model_checks._models_in_memory(model_checks.Target(HOME, None, "ollama", "m"))),
                    relayed_to_an_app, *(lambda address=address: chat_with(address) for address in CHAT_ADDRESSES)]


@pytest.mark.parametrize("ask", ASKED_FOR_A_BOMB)
def test_a_small_reply_that_unpacks_to_a_huge_one_never_fills_the_memory(sent_with, monkeypatch, ask):
    for module, name in ((chat_stream, "MAX_LONG_REPLY_BYTES"), (app_key_api, "MAX_STREAMED_REPLY_BYTES")):
        monkeypatch.setattr(module, name, 2 * MIB)
    sent_with(SentBody(gzip.compress(b" " * (100 * MIB))), "gzip")
    tracemalloc.start()
    try:
        ask()
        assert tracemalloc.get_traced_memory()[1] < 20 * MIB
    finally:
        tracemalloc.stop()


def test_a_packed_reply_without_an_end_or_content_is_cut_off(sent_with):
    empty_block = b"\x00\x00\x00\xff\xff"
    body = SentBody(gzip.compress(b"")[:10], *[empty_block * 20_000] * 600)
    sent_with(body, "gzip")
    assert listed_at_home() == (None, connection_health.BAD_ANSWER)
    assert body.read < 20


def test_a_reply_that_is_not_the_gzip_it_claims_to_be_is_an_error(sent_with):
    sent_with(SentBody(b"not gzip"), "gzip")
    assert listed_at_home() == (None, connection_health.BAD_ANSWER)
    [(kind, _)] = chat_with(HOME)
    assert kind == "error"


def test_a_provider_that_packs_its_replies_unasked_is_still_read_as_they_come(sent_with):
    said = "\u00fc" * 200_000
    packed = gzip.compress(json.dumps({"message": {"content": said}, "done": True}, ensure_ascii=False).encode() + b"\n")
    sent_with(SentBody(*(packed[at:at + 7] for at in range(0, len(packed), 7))), "gzip")
    assert ("delta", said) in chat_with(HOME)
    sent_with(SentBody(gzip.compress(b'{"models": [{"name": "house"}]}')), "GZIP")
    models, failure = listed_at_home()
    assert [model["id"] for model in models] == ["house"] and failure == ""


ONE_EVENT = b'data: {"choices": [{"index": 0, "delta": {"content": "%s"}}]}\n\n' % (b"a" * 1000)
MANY_CALLS = b'data: {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "%s"}}]}}]}\n\n' % (
    b"a" * 1000)


def one_call(index, arguments, **names):
    return b'data: %s\n\n' % json.dumps({"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": index, "function": {"arguments": arguments, **names}}]}}]}).encode()


def packed_as_it_comes(pieces):
    packer = zlib.compressobj(wbits=capped_replies.GZIP_ONLY)
    return [packer.compress(piece) + packer.flush(zlib.Z_SYNC_FLUSH) for piece in pieces]


def guarded_for_an_app(monkeypatch, piece, count):
    return guarded_pieces(monkeypatch, [piece] * count)


def guarded_pieces(monkeypatch, pieces, headers=None):
    monkeypatch.setattr(app_key_api, "MAX_REPLY_BYTES", 50_000)
    server = SentBody(*pieces)

    async def read():
        client = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, headers=headers, stream=server)))
        monkeypatch.setattr(app_key_api, "upstream_client", lambda: client)
        monkeypatch.setattr(app_key_api, "unless_stopped", lambda work, request, key: work)
        monkeypatch.setattr(app_key_api, "while_the_account_allows", lambda chunks, key: chunks)
        monkeypatch.setattr(screen_checks.content_screen.ReplyGuard, "add", lambda guard, text: False)
        answer = await app_key_api.forward_stream(SimpleNamespace(base_url=HOME), None, {"model": "m", "messages": []},
                                                  SimpleNamespace(name="k", user_id="u"), None, [])
        return b"".join([chunk async for chunk in answer.body_iterator])
    return asyncio.run(read()), server


def test_a_long_honest_stream_reaches_the_app_whole(monkeypatch):
    got, _ = guarded_for_an_app(monkeypatch, ONE_EVENT, 200)
    assert got == ONE_EVENT * 200


@pytest.mark.parametrize("piece", [MANY_CALLS, b"a" * 1000, b"a" * 1000 + b"\n"], ids=["tool calls", "one line", "no event"])
def test_a_stream_of_which_nothing_can_be_passed_on_is_cut_off_early(monkeypatch, piece):
    got, server = guarded_for_an_app(monkeypatch, piece, 200)
    assert app_key_api.TOO_LONG.encode() in got and b"aaaa" not in got
    assert server.read < 60


SHORT_TEXT = b'data: {"choices": [{"index": 0, "delta": {"content": "ok"}}]}\n\n'
KEPT_FOR_GOOD = {
    "tool calls and text by turns": [one_call(0, "a" * 1000) + SHORT_TEXT] * 200,
    "arguments that are objects": [one_call(0, {"a": "a" * 1000}) + SHORT_TEXT] * 200,
    "many calls without arguments": [one_call(at, "") + SHORT_TEXT for at in range(400)],
    "calls with endless numbers": [one_call(10 ** 4000 + at, "") + SHORT_TEXT for at in range(60)],
    "one endless argument": [one_call(0, "a" * 1000)] * 200,
    "names alone": [one_call(0, "", name="a" * 1000)] * 200,
}


@pytest.mark.parametrize("is_packed", [False, True], ids=["plain", "gzip"])
@pytest.mark.parametrize("pieces", KEPT_FOR_GOOD.values(), ids=KEPT_FOR_GOOD)
def test_what_stays_in_memory_counts_to_the_end_of_the_reply(monkeypatch, pieces, is_packed):
    sent, headers = (packed_as_it_comes(pieces), {"content-encoding": "gzip"}) if is_packed else (pieces, None)
    got, server = guarded_pieces(monkeypatch, sent, headers)
    assert got.endswith(app_key_api.sse(app_key_api.error_body(app_key_api.TOO_LONG, "upstream_error")))
    assert server.read < 110


def test_what_was_passed_on_no_longer_counts(monkeypatch):
    end = b'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}\n\n'
    pieces = [one_call(0, "a" * 100) + ONE_EVENT + end] * 200
    got, _ = guarded_pieces(monkeypatch, pieces)
    assert got == b"".join(pieces)


def test_the_limit_of_a_stream_to_an_app_leaves_room_for_the_largest_window_a_model_can_have():
    assert app_key_api.MAX_STREAMED_REPLY_BYTES == 2_097_152 * 512


PUBLIC = "https://pictures.example.com/cat"
PASSING_ON = "/moved"
SMALL_CAP = 2 * MIB


class OutsideServer:

    def __init__(self, body, headers, status):
        self.body, self.headers, self.status, self.encodings = body, headers, status, []

    def answer(self, request):
        self.encodings.append(request.headers.get("accept-encoding"))
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p"})
        if request.url.path == PASSING_ON:
            return httpx.Response(404)
        if request.url.path == "/events" and request.method == "GET":
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  stream=SentBody(b"event: endpoint\ndata: /events\n\n"))
        return httpx.Response(self.status, headers=self.headers, stream=self.body)


@pytest.fixture(name="outside")
def outside_server(monkeypatch):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(image_search, "_resolves_to_public_address", lambda url: True)
    monkeypatch.setattr(deep_research, "_resolves_to_public_address", lambda url: True)
    monkeypatch.setattr(comfyui_client, "GENERATE_TIMEOUT", 0.05)
    monkeypatch.setattr(comfyui_client, "POLL_INTERVAL", 0.05)
    for module, name in ((image_search, "MAX_IMAGE_BYTES"), (comfyui_client, "MAX_OUTPUT_BYTES"),
                         (comfyui_client, "MAX_CHECKPOINT_BYTES"), (comfyui_client, "MAX_JSON_REPLY_BYTES"),
                         (piper_tts, "MAX_VOICE_BYTES"), (mcp_manager, "MAX_JSON_REPLY_BYTES"),
                         (mcp_manager, "MAX_LONG_REPLY_BYTES")):
        monkeypatch.setattr(module, name, SMALL_CAP, raising=False)

    def set_up(body, status=200, **headers):
        server = OutsideServer(body, {name.replace("_", "-"): value for name, value in headers.items()}, status)
        monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **settings: real_client(
            **{**settings, "transport": httpx.MockTransport(server.answer)}))
        return server
    return set_up


async def looks_for_a_picture(folder):
    await image_search.search("cat")


async def gets_a_picture(folder):
    await image_search.download(PUBLIC)


async def searches_the_web(folder):
    assert await web_search.search("cat") == []


async def reads_a_cited_page(folder):
    async with deep_research._public_client() as client:
        await deep_research._read_page(client, PUBLIC)


async def watches_a_page(folder):
    await change_watch._fetch(PUBLIC)


async def asks_about_a_sign_in(folder):
    async with httpx.AsyncClient() as client:
        await mcp_oauth.bounded_request(client, "GET", PUBLIC, headers={"Accept": "application/json"})


async def connects_to_tools(folder):
    await mcp_manager.McpManager().connect("tools", "", [], transport="http", url=f"{HOME}/mcp")


async def connects_to_older_tools(folder):
    await mcp_manager.McpManager().connect("tools", "", [], transport="sse", url=f"{HOME}/events")


async def looks_for_comfyui(folder):
    assert await comfyui_client.detect(HOME) is False


async def lists_checkpoints(folder):
    assert await comfyui_client.list_checkpoints(HOME) == []


async def waits_for_comfyui(folder):
    await comfyui_client._queue_and_wait(HOME, {})


async def gets_files_from_comfyui(folder):
    async def done(base_url, workflow):
        return {"9": {"images": [{"filename": "a.png"}, {"filename": "b.png"}]}}
    kept, comfyui_client._queue_and_wait = comfyui_client._queue_and_wait, done
    try:
        await comfyui_client.run_custom_workflow(HOME, {"6": {"inputs": {}}}, "6", "text", "a cat")
    finally:
        comfyui_client._queue_and_wait = kept


async def gets_a_checkpoint(folder):
    return [progress async for progress in comfyui_client.pull_checkpoint(PUBLIC, str(folder), "m")]


async def gets_a_voice(folder):
    return [progress async for progress in piper_tts.pull_voice("en_GB-alan", "low", str(folder))]


FOLLOW_A_REDIRECT = [looks_for_a_picture, gets_a_picture, searches_the_web, reads_a_cited_page, watches_a_page,
                     gets_a_checkpoint, gets_a_voice]
KEEP_THE_REPLY = [looks_for_a_picture, gets_a_picture, searches_the_web, asks_about_a_sign_in, connects_to_tools,
                  connects_to_older_tools, looks_for_comfyui, lists_checkpoints, waits_for_comfyui, gets_files_from_comfyui,
                  gets_a_checkpoint, gets_a_voice]
MAY_FAIL = (httpx.HTTPError, RuntimeError, change_watch.CheckFailed, image_search.ImageSearchError, mcp_oauth.McpSignInError,
            mcp_manager.McpConnectionError)
SHOWN_AS = {gets_a_picture: "image/png"}


def ask_outside(question, folder):
    try:
        asyncio.run(asyncio.wait_for(question(folder), 20))
    except MAY_FAIL as error:
        return str(error)


@pytest.mark.parametrize("question", KEEP_THE_REPLY)
def test_an_endless_reply_from_outside_is_cut_off(outside, tmp_path, question):
    body = SentBody(*[b" " * MIB] * 100)
    server = outside(body, content_type=SHOWN_AS.get(question, "application/json"))
    ask_outside(question, tmp_path)
    assert 0 < body.read <= MOST_PIECES_READ and set(server.encodings) == {"identity"}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("question", KEEP_THE_REPLY)
def test_a_reply_from_outside_that_is_packed_twice_is_refused_unread(outside, tmp_path, question):
    body = SentBody(gzip.compress(gzip.compress(b"{}")))
    outside(body, content_type=SHOWN_AS.get(question, "application/json"), content_encoding="gzip, gzip")
    ask_outside(question, tmp_path)
    assert body.read == 0


@pytest.mark.parametrize("question", KEEP_THE_REPLY)
def test_a_small_reply_from_outside_that_unpacks_to_a_huge_one_never_fills_the_memory(outside, tmp_path, question):
    outside(SentBody(gzip.compress(b" " * (100 * MIB))), content_type=SHOWN_AS.get(question, "application/json"),
            content_encoding="gzip")
    tracemalloc.start()
    try:
        ask_outside(question, tmp_path)
        assert tracemalloc.get_traced_memory()[1] < 20 * MIB
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("question", FOLLOW_A_REDIRECT)
def test_the_body_of_a_redirect_is_never_read(outside, tmp_path, question):
    body = SentBody(*[b" " * MIB] * 100)
    server = outside(body, status=302, location=PASSING_ON, content_encoding="gzip, gzip")
    ask_outside(question, tmp_path)
    assert body.read == 0 and len(server.encodings) == 2


def test_a_picture_packed_once_is_still_read_and_one_that_is_too_large_says_so(outside, tmp_path):
    outside(SentBody(gzip.compress(b"a cat")), content_type="image/png", content_encoding="gzip")
    assert asyncio.run(image_search.download(PUBLIC)) == (b"a cat", "image/png")
    outside(SentBody(*[b" " * MIB] * 100), content_type="image/png")
    assert ask_outside(gets_a_picture, tmp_path) == "image is larger than 15 MB"


def test_the_files_of_one_comfyui_run_share_one_limit(outside, tmp_path):
    body = SentBody(b" " * (SMALL_CAP * 3 // 4))
    outside(body, content_type="image/png")
    assert "ComfyUI sent more than" in ask_outside(gets_files_from_comfyui, tmp_path)
    assert body.read == 2


def test_a_long_stream_of_mcp_events_is_not_cut_off(monkeypatch):
    monkeypatch.setattr(mcp_manager, "MAX_JSON_REPLY_BYTES", MIB)
    event = b"data: " + b"a" * 1000 + b"\n\n"

    async def read():
        client = mcp_manager._capped_client()
        client._transport = httpx.MockTransport(lambda request: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=SentBody(*[event] * 3000)))
        async with client, client.stream("GET", HOME) as answer:
            return sum([len(piece) async for piece in answer.aiter_bytes()])
    assert asyncio.run(read()) == 3000 * len(event)


class Listener:

    def __init__(self):
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.asked = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, _ = self.socket.accept()
            except OSError:
                return
            with connection:
                self.asked.append(connection.recv(65536).decode())
                body = json.dumps({"models": []})
                connection.sendall(f"HTTP/1.1 200 OK\r\ncontent-length: {len(body)}\r\n\r\n{body}".encode())


@pytest.fixture
def listener():
    made = Listener()
    yield made
    made.socket.close()


def ask_pinned(url, addresses):
    async def ask():
        async with pinned_addresses.client_for(addresses, timeout=3.0) as client:
            return await client.get(url)
    return asyncio.run(ask())


def test_a_pinned_client_goes_to_its_addresses_whatever_the_name_says_now_and_past_a_dead_one(listener, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    answered = ask_pinned(f"http://moved.example.com:{listener.port}/api/ps", ("127.0.0.2", "127.0.0.1"))
    assert answered.status_code == 200
    assert f"host: moved.example.com:{listener.port}" in listener.asked[0].lower()


def test_a_pinned_client_without_a_living_address_fails():
    with socket.create_server(("127.0.0.1", 0)) as taken:
        free_port = taken.getsockname()[1]
    with pytest.raises(httpx.ConnectError):
        ask_pinned(f"http://moved.example.com:{free_port}/", ("127.0.0.1",))
    with pytest.raises(httpcore.ConnectError):
        asyncio.run(pinned_addresses.PinnedBackend(()).connect_tcp("moved.example.com", 80))


def test_the_questions_of_a_check_go_to_the_pinned_address(listener):
    async def read():
        return [item async for item in chat_stream._stream_from(f"http://moved.example.com:{listener.port}/v1", None, "m", [],
                                                                None, None, max_bytes=MIB, addresses=("127.0.0.1",))]
    asyncio.run(read())
    assert listener.asked and listener.asked[0].startswith("POST /v1/chat/completions")


def test_a_check_asks_the_pinned_address_what_is_loaded(listener):
    target = model_checks.Target(f"http://127.0.0.2:{listener.port}", None, "ollama", "m", addresses=("127.0.0.1",))
    assert asyncio.run(model_checks._models_in_memory(target)) == set()
    assert listener.asked and listener.asked[0].startswith("GET /api/ps")


def test_importing_the_server_never_starts_pip(tmp_path):
    code = ("import shutil, subprocess\n"
            "run = subprocess.run\n"
            "def watched(command, **settings):\n"
            "    if 'pip' in command:\n        raise SystemExit('started pip')\n"
            "    return run(command, **settings)\n"
            "shutil.which = lambda name: None\nsubprocess.run = watched\nimport server\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "DATA_DIR": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-2000:]
