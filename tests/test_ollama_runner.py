import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest

import chat_stream
import config as config_module
from config import AppConfig, config

BRAIN_WINDOW = 24576
OLLAMA_URL = "http://127.0.0.1:11434"
OPENAI_URL = "http://brain:8081/v1"


@pytest.fixture
def sent(monkeypatch):
    captured = {}

    async def fake_iter(client, url, headers, payload, max_bytes=None):
        captured.update(payload)
        yield ("delta", "ok")

    monkeypatch.setattr(chat_stream, "_iter_ollama", fake_iter)
    monkeypatch.setattr(chat_stream, "_iter_openai", fake_iter)
    monkeypatch.setattr(config, "task_num_ctx", BRAIN_WINDOW)
    return captured


def send(base_url: str, options: dict | None):
    async def collect():
        return [item async for item in chat_stream.stream_chat_once(
            base_url, None, "qwen3:14b", [{"role": "user", "content": "hi"}], None, options)]

    return asyncio.run(collect())


def test_the_runner_window_defaults_to_the_brains(monkeypatch):
    monkeypatch.delenv("TASK_NUM_CTX", raising=False)
    assert AppConfig(_env_file=None).task_num_ctx == BRAIN_WINDOW


def test_an_ollama_chat_asks_for_the_brains_window_without_context_shift(sent):
    send(OLLAMA_URL, None)
    assert sent["options"] == {"num_ctx": BRAIN_WINDOW}
    assert sent["shift"] is False


def test_an_ollama_chat_keeps_its_other_options(sent):
    send(OLLAMA_URL, {"temperature": 0.3, "num_predict": 200})
    assert sent["options"] == {"temperature": 0.3, "num_predict": 200, "num_ctx": BRAIN_WINDOW}
    assert sent["shift"] is False


def test_a_context_length_chosen_for_the_chat_is_kept(sent):
    send(OLLAMA_URL, {"num_ctx": 4096})
    assert sent["options"] == {"num_ctx": 4096}
    assert sent["shift"] is False


def test_a_zero_window_leaves_the_size_to_ollama_but_still_turns_shift_off(sent, monkeypatch):
    monkeypatch.setattr(config, "task_num_ctx", 0)
    send(OLLAMA_URL, None)
    assert "options" not in sent
    assert sent["shift"] is False


def test_other_providers_are_not_sent_ollama_runner_fields(sent):
    send(OPENAI_URL, {"num_ctx": 4096})
    assert "shift" not in sent
    assert "num_ctx" not in sent


def test_the_main_model_always_gets_the_fixed_window_whatever_the_chat_asks(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "qwen3:14b")
    send(OLLAMA_URL, {"num_ctx": 4096, "temperature": 0.3})
    assert sent["options"] == {"num_ctx": BRAIN_WINDOW, "temperature": 0.3}


def test_other_models_keep_the_context_length_chosen_for_the_chat(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "big:35b")
    send(OLLAMA_URL, {"num_ctx": 4096})
    assert sent["options"] == {"num_ctx": 4096}


BIG_WINDOW = 65536


def test_no_per_model_windows_by_default(monkeypatch):
    monkeypatch.delenv("TASK_NUM_CTX_BY_MODEL", raising=False)
    assert AppConfig(_env_file=None).num_ctx_for("qwen3:14b") == BRAIN_WINDOW


def test_a_model_with_its_own_window_asks_for_it_and_others_keep_the_default(sent, monkeypatch):
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"qwen3:14b": {BIG_WINDOW}}}')
    assert config.num_ctx_for("big:35b") == BRAIN_WINDOW
    send(OLLAMA_URL, None)
    assert sent["options"] == {"num_ctx": BIG_WINDOW}
    send(OLLAMA_URL, {"num_ctx": 4096})
    assert sent["options"] == {"num_ctx": 4096}


def test_the_latest_tag_does_not_change_which_window_applies(monkeypatch):
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"big:latest": {BIG_WINDOW}}}')
    assert config.num_ctx_for("big") == BIG_WINDOW
    assert config.num_ctx_for("big:latest") == BIG_WINDOW


def test_the_main_model_is_fixed_to_its_own_window(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "qwen3:14b")
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"qwen3:14b": {BIG_WINDOW}}}')
    send(OLLAMA_URL, {"num_ctx": 4096})
    assert sent["options"] == {"num_ctx": BIG_WINDOW}


def test_the_main_models_window_is_not_fixed_on_other_models(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "big:35b")
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"big:35b": {BIG_WINDOW}}}')
    assert chat_stream.fixed_context_for(OLLAMA_URL, "big:35b") == BIG_WINDOW
    assert chat_stream.fixed_context_for(OLLAMA_URL, "qwen3:14b") == 0
    send(OLLAMA_URL, None)
    assert sent["options"] == {"num_ctx": BRAIN_WINDOW}


@pytest.mark.parametrize("raw", ["not json", "[1]", '{"a": "big"}', '{"a": 0}', '{"a": -5}', '{"a": true}', '{"a": 1.5}'])
def test_a_bad_window_map_falls_back_to_the_single_window(monkeypatch, raw):
    monkeypatch.setattr(config, "task_num_ctx_by_model", raw)
    assert config.num_ctx_for("a") == BRAIN_WINDOW


def test_a_negative_window_with_no_map_is_not_fixed_on_the_main_model(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "qwen3:14b")
    monkeypatch.setattr(config, "task_num_ctx", -1)
    assert chat_stream.fixed_context_for(OLLAMA_URL, "qwen3:14b") == 0
    send(OLLAMA_URL, {"num_ctx": 4096})
    assert sent["options"] == {"num_ctx": 4096}


def test_a_zero_window_still_lets_the_main_model_have_its_own_entry(sent, monkeypatch):
    monkeypatch.setattr(config, "task_model", "qwen3:14b")
    monkeypatch.setattr(config, "task_num_ctx", 0)
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"qwen3:14b": {BIG_WINDOW}}}')
    send(OLLAMA_URL, None)
    assert sent["options"] == {"num_ctx": BIG_WINDOW}


def test_a_map_with_one_good_and_one_bad_entry_keeps_the_good_one(monkeypatch):
    monkeypatch.setattr(config, "task_num_ctx_by_model", f'{{"good": {BIG_WINDOW}, "bad": "65536"}}')
    assert config.num_ctx_for("good") == BIG_WINDOW
    assert config.num_ctx_for("bad") == BRAIN_WINDOW


def test_the_same_model_named_twice_keeps_the_first_and_warns_once(monkeypatch, caplog):
    raw = f'{{"twice": 1000, "twice:latest": {BIG_WINDOW}, "other": "x"}}'
    monkeypatch.setattr(config, "task_num_ctx_by_model", raw)
    config_module._parse_num_ctx_map.cache_clear()
    with caplog.at_level("WARNING"):
        for _ in range(3):
            assert config.num_ctx_for("twice") == 1000
    warnings = [record.getMessage() for record in caplog.records if "TASK_NUM_CTX_BY_MODEL" in record.getMessage()]
    assert len(warnings) == 1 and "twice:latest" in warnings[0] and "other" in warnings[0]


def test_a_map_that_is_not_json_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(config, "task_num_ctx_by_model", "{not json at all")
    config_module._parse_num_ctx_map.cache_clear()
    with caplog.at_level("WARNING"):
        for _ in range(3):
            config.num_ctx_for("x")
    assert len([r for r in caplog.records if "is not JSON" in r.getMessage()]) == 1
