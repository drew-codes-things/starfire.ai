import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chat_stream
import routes
import test_auto_model_routes
from config import config
from test_auto_model_routes import ARTY, login

app = test_auto_model_routes.app
endpoint = test_auto_model_routes.endpoint
model_server = test_auto_model_routes.model_server

ASKED_AT = 1_796_000_000
ANSWERED_AT = 1_796_000_005
NOW = 1_796_259_200
TIMED_CHAT = [{"role": "user", "content": "book Luigi's for tomorrow at 7pm", "time": ASKED_AT},
              {"role": "assistant", "content": "Shall I book it?", "time": ANSWERED_AT},
              {"role": "user", "content": "yes", "time": NOW}]


@pytest.fixture
def streams(monkeypatch):
    seen = []

    async def fake_stream(base_url, api_key, model, messages, system, options, **extra):
        seen.append(messages)
        yield chat_stream._sse_line({"delta": "ok"})
        yield chat_stream._sse_line({"done": True})

    monkeypatch.setattr(routes, "stream_chat", fake_stream)
    return seen


def send(client, endpoint):
    body = {"endpoint_id": endpoint.id, "model": ARTY, "messages": TIMED_CHAT}
    response = client.post("/api/chat_stream", json=body)
    assert response.status_code == 200, response.text


OTHER_BASE_URL = "http://other-host.test:8081/v1"


def times_heard(app, endpoint, streams, monkeypatch, base_url):
    monkeypatch.setattr(config, "arty_base_url", base_url)
    send(login(app, "admin@example.com"), endpoint)
    return [message.get("time") for message in streams[-1]]


def test_only_the_arty_connection_hears_when_each_message_was_sent(app, endpoint, model_server, streams, monkeypatch):
    heard = {"arty": times_heard(app, endpoint, streams, monkeypatch, endpoint.base_url),
             "other": times_heard(app, endpoint, streams, monkeypatch, OTHER_BASE_URL)}
    assert heard == {"arty": [ASKED_AT, ANSWERED_AT, NOW], "other": [None, None, None]}


def test_any_other_connection_never_gets_the_times(app, endpoint, model_server, streams, monkeypatch):
    monkeypatch.setattr(config, "arty_base_url", OTHER_BASE_URL)
    send(login(app, "admin@example.com"), endpoint)
    assert streams[0] == [{key: value for key, value in message.items() if key != "time"} for message in TIMED_CHAT]
