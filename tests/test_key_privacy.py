import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import chat_stream
import logging_setup
import media_generation
from api_key_manager import APIKeyManager
from config import config

KEY_START, KEY_END = "sk-first-half", "second-half"
HELLO = [{"role": "user", "content": "hello"}]


@pytest.fixture(autouse=True)
def log_records_as_the_server_makes_them(monkeypatch):
    monkeypatch.setattr(logging, "_logRecordFactory", logging.LogRecord)
    logging_setup.redact_addresses_in_every_log_record()


async def answer_nothing(reader, writer):
    writer.close()


@asynccontextmanager
async def model_server_address():
    async with await asyncio.start_server(answer_nothing, "127.0.0.1", 0) as server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"


async def errors_of_a_chat_with(key):
    async with model_server_address() as address:
        return [item async for kind, item in chat_stream.stream_chat_once(address, key, "some-model", HELLO, None, None)
                if kind == "error"]


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\0", "\u00fc"])
def test_a_key_that_cannot_be_sent_reaches_neither_the_log_nor_the_chat(caplog, separator):
    caplog.set_level(logging.DEBUG)
    [failure] = asyncio.run(errors_of_a_chat_with(f"{KEY_START}{separator}{KEY_END}"))
    assert failure == ("cannot reach the model server: a key or header saved for it holds a character that cannot be "
                       "sent, such as a line break")
    assert "a model server failed" in caplog.text
    assert KEY_START not in caplog.text and KEY_END not in caplog.text


@pytest.mark.parametrize("log_line", [
    lambda log, error: log.warning("could not ask: %s", error),
    lambda log, error: log.warning("could not ask: %r", error),
    lambda log, error: log.error("could not ask", exc_info=error),
])
def test_every_log_line_leaves_out_a_header_that_cannot_be_sent(caplog, log_line):
    error = httpx.LocalProtocolError(f"Illegal header value {f'Bearer {KEY_START}' + chr(10) + KEY_END!r}")
    log_line(logging.getLogger("routes"), error)
    assert "could not ask" in caplog.text
    assert KEY_START not in caplog.text and KEY_END not in caplog.text


def test_a_saved_key_the_model_server_repeats_is_not_logged(caplog, tmp_path):
    APIKeyManager(config.data_dir).save("connection", KEY_START)
    with caplog.at_level(logging.INFO):
        chat_stream.failed_connection(httpx.RemoteProtocolError(f"illegal status line: {KEY_START}"))
    assert "RemoteProtocolError: illegal status line" in caplog.text and KEY_START not in caplog.text


def test_a_main_model_that_repeats_a_saved_key_does_not_log_it(caplog, monkeypatch):
    async def refusing(*_):
        yield "error", f"Ollama 500: wrong key {KEY_START}"

    APIKeyManager(config.data_dir).save("connection", KEY_START)
    monkeypatch.setattr(chat_stream, "is_the_main_on_its_engine", lambda *_: True)
    monkeypatch.setattr(chat_stream, "_stream_from", refusing)
    asyncio.run(errors_of_a_chat_with(None))
    assert "failed before writing anything" in caplog.text and KEY_START not in caplog.text


@pytest.mark.parametrize("ask", [media_generation.generate_image, media_generation.generate_audio])
def test_a_picture_or_speech_that_fails_does_not_tell_the_key(ask):
    async def asking():
        async with model_server_address() as address:
            await ask("a cat", address, f"{KEY_START}\n{KEY_END}")

    with pytest.raises(RuntimeError, match="request failed: Illegal header value") as raised:
        asyncio.run(asking())
    assert KEY_START not in str(raised.value) and KEY_END not in str(raised.value)
