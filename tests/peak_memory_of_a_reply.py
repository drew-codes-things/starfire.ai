import asyncio
import json
import os
import resource
import sys
import zlib
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import httpx

import app_key_api
import arty_devices
import chat_stream
import comfyui_client
import mcp_manager
import media_generation
import screen_look

MIB = 1024 * 1024
HOME = "http://127.0.0.1:9"
MOST_MEMORY = 3 * 1024 * MIB
SECONDS = 60
EMPTY_LISTS = b"[],"
SMALL_OBJECTS = b'{"a":0},'
EMPTY_TEXTS = b'{"type":"text","text":""},'
CALL = b'data: {"choices":[{"index":0,"delta":{"tool_calls":[%s]}}]}\n\n'
ARGUMENTS = CALL % (b'{"index":0,"function":{"name":"f","arguments":"%s"}}' % (b"a" * 20))
FINISHED = b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}\n\n'


def filled(start, unit, end, size):
    piece = unit * (MIB // len(unit))
    yield start
    for _ in range(size // len(piece)):
        yield piece
    yield end


def many_calls():
    for first in range(0, 3_000_000, 20_000):
        yield CALL % b",".join(b'{"index":%d}' % index for index in range(first, first + 20_000))


def calls_full_of_values():
    for index in range(18):
        yield CALL % (b'{"index":%d,"function":{"name":"f","arguments":"[%s0]"}}' % (index, EMPTY_LISTS * 130_000))
    yield FINISHED


class Packed(httpx.AsyncByteStream):

    def __init__(self, pieces):
        self.pieces = pieces

    async def __aiter__(self):
        packer = zlib.compressobj(wbits=zlib.MAX_WBITS | 16)
        for piece in self.pieces:
            yield packer.compress(piece)
        yield packer.flush()


async def connect_to_tools():
    await mcp_manager.McpManager().connect("tools", "", [], transport="http", url=f"{HOME}/mcp")


def a_file(index):
    return {"name": f"f{index}.txt", "path": f"/home/u/docs/f{index}.txt", "size": index,
            "modified": "2026-01-01T00:00:00Z", "isDir": False}


def many_files():
    yield b'{"content":[{"type":"text","text":"30000 files"}],"structuredContent":{"files":['
    for first in range(0, 30_000, 1000):
        yield b"".join(json.dumps(a_file(index)).encode() + b", " for index in range(first, first + 1000))
    yield json.dumps(a_file(30_000)).encode() + b"]}}"


def result_with(unit, size):
    return filled(b'{"content":[{"type":"text","text":"ok"}],"structuredContent":{"x":[', unit, b"0]}}", size)


def result_of_text(first, size):
    return filled(b'{"content":[{"type":"text","text":"' + first, b"line of a log, ", b'"}]}', size)


TOOL_RESULTS = {
    "30000 files": many_files,
    "10 MB of text": lambda: result_of_text(b"", 10 * MIB),
    "most text": lambda: result_of_text(b"", 38 * MIB),
    "most text beside a wide character": lambda: result_of_text("\U0001f600".encode(), 21 * MIB),
    "most long numbers": lambda: result_with(b"1" * 20 + b",", 10 * MIB),
    "most numbers": lambda: result_with(b"1.5,", 5 * MIB),
    "most lists": lambda: result_with(b"[[]],", MIB),
}
TOOL = {"name": "list", "description": "", "inputSchema": {"type": "object"}}


def tool_server(result):
    told = {"initialize": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "s", "version": "1"}}, "tools/list": {"tools": [TOOL]}}

    async def pieces(call_id, method):
        yield b'{"jsonrpc":"2.0","id":%d,"result":' % call_id
        for piece in result() if method == "tools/call" else [json.dumps(told[method]).encode()]:
            yield piece
        yield b"}"

    def answer(request):
        asked = json.loads(request.content) if request.method == "POST" else {}
        if "id" not in asked:
            return httpx.Response(202 if asked else 405)
        return httpx.Response(200, headers={"content-type": JSON}, content=pieces(asked["id"], asked["method"]))
    return answer


async def call_a_tool():
    tools = mcp_manager.McpManager()
    await tools.connect("files", "", [], transport="http", url=f"{HOME}/mcp")
    await tools.call_tool("mcp__files__list", {})


async def wait_for_comfyui():
    await comfyui_client._queue_and_wait(HOME, {})


async def chat_with(address):
    said = [item async for item in chat_stream._stream_from(address, None, "m", [], None, None)]
    assert said == [("error", chat_stream.ENDLESS_REPLY)], str(said)[:200]


async def chat_with_ollama():
    await chat_with("http://127.0.0.1:11434")


async def chat_with_anthropic():
    await chat_with("https://api.anthropic.com")


async def chat_with_openai():
    await chat_with("https://models.example.com/v1")


async def answer_an_app():
    key = SimpleNamespace(name="k", user_id="u")
    app_key_api.unless_stopped = lambda work, request, key: work
    app_key_api.while_the_account_allows = lambda chunks, key: chunks
    answer = await app_key_api.forward_stream(SimpleNamespace(base_url=HOME), None, {"model": "m", "messages": []}, key,
                                              None, [])
    said = b"".join([chunk async for chunk in answer.body_iterator])
    assert said == app_key_api.sse(app_key_api.error_body(app_key_api.TOO_LONG, "upstream_error")), said[:200]


async def answer_an_app_at_once():
    await app_key_api.forward_whole(SimpleNamespace(base_url=HOME), None, {"model": "m", "messages": []},
                                    SimpleNamespace(name="k", user_id="u"))


async def draw():
    await media_generation.generate_image("a cat", HOME, "k")


async def ask_arty():
    arty_devices.brain_key, arty_devices.brain_address = lambda: "k", lambda: HOME
    await arty_devices.ask_brain("GET", "/v1/devices")


async def ask_what_a_model_can_do():
    assert await screen_look.ollama_capabilities(HOME, None, "m") is None


JSON = "application/json"
EVENTS = "text/event-stream"


def whole(unit):
    return lambda size: filled(b'{"jsonrpc":"2.0","id":0,"result":{"content":[', unit, b"0]}}", size)


def one_line(unit):
    return lambda size: filled(b'{"x":[', unit, b"0]}\n", size)


def one_event(unit):
    return lambda size: filled(b'data: {"x":[', unit, b"0]}\n\n", size)


def largest_event():
    yield b'data: {"jsonrpc":"2.0","id":0,"result":{"content":['
    yield EMPTY_LISTS * 330_000
    yield b"0]}}\n\n"


CASES = {
    "mcp events": (connect_to_tools, EVENTS, lambda size: largest_event()),
    "mcp lists": (connect_to_tools, JSON, whole(EMPTY_LISTS)),
    "mcp objects": (connect_to_tools, JSON, whole(SMALL_OBJECTS)),
    "mcp texts": (connect_to_tools, JSON, whole(EMPTY_TEXTS)),
    "comfyui": (wait_for_comfyui, JSON, whole(EMPTY_LISTS)),
    "ollama chat": (chat_with_ollama, JSON, one_line(EMPTY_LISTS)),
    "anthropic chat": (chat_with_anthropic, EVENTS, one_event(SMALL_OBJECTS)),
    "openai chat": (chat_with_openai, EVENTS, one_event(EMPTY_LISTS)),
    "app stream": (answer_an_app, EVENTS, one_event(EMPTY_LISTS)),
    "whole app reply": (answer_an_app_at_once, JSON, whole(EMPTY_LISTS)),
    "picture": (draw, JSON, whole(EMPTY_LISTS)),
    "arty": (ask_arty, JSON, whole(EMPTY_LISTS)),
    "model": (ask_what_a_model_can_do, JSON, whole(SMALL_OBJECTS)),
    "endless arguments": (chat_with_openai, EVENTS, lambda size: filled(b"", ARGUMENTS, b"", size)),
    "many calls": (chat_with_openai, EVENTS, lambda size: many_calls()),
    "calls full of values": (chat_with_openai, EVENTS, lambda size: calls_full_of_values()),
}


def answered_with(content_type, pieces):
    def answer(request):
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p"})
        return httpx.Response(200, headers={"content-type": content_type, "content-encoding": "gzip"}, stream=Packed(pieces))
    return answer


def peak_mib():
    with open("/proc/self/status", encoding="ascii") as status:
        [peak] = [line.split()[1] for line in status if line.startswith("VmHWM:")]
    return int(peak) // 1024


async def ask_with_a_time_limit(ask):
    try:
        await asyncio.wait_for(ask(), SECONDS)
    except (httpx.HTTPError, RuntimeError, ValueError, mcp_manager.McpConnectionError, app_key_api.HTTPException,
            app_key_api.ApiRefusal) as error:
        return type(error).__name__
    return "answered"


def asked_and_answered(name, size_in_mib):
    if name in TOOL_RESULTS:
        return call_a_tool, tool_server(TOOL_RESULTS[name])
    ask, content_type, pieces = CASES[name]
    return ask, answered_with(content_type, pieces(int(size_in_mib) * MIB))


def main(name, size_in_mib=0):
    ask, answer = asked_and_answered(name, size_in_mib)
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(answer)
    httpx.AsyncClient = lambda *args, **settings: real_client(**{**settings, "transport": transport})
    comfyui_client.GENERATE_TIMEOUT = 1
    resource.setrlimit(resource.RLIMIT_AS, (MOST_MEMORY, MOST_MEMORY))
    outcome = asyncio.run(ask_with_a_time_limit(ask))
    print(peak_mib(), outcome)


if __name__ == "__main__":
    main(*sys.argv[1:])
