import ast
import asyncio
import logging
import os
import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

import arty_devices
import comfyui_client
import embeddings
import logging_setup
import model_endpoints
import routes
from connection_health import ConnectionHealth

SECRET_URL = "https://someone:hunter2@models.example.com:8443/v1?api_key=sk-test-123&x=1#token=abc"
SHOWN_URL = "https://models.example.com:8443/v1"
SECRET_PARTS = ("someone", "hunter2", "sk-test-123", "api_key", "token=abc")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
ADDRESS_NAME = re.compile(r"(url|root|address|host|endpoint)$", re.IGNORECASE)
REDACTORS = {"logged_address", "with_logged_addresses", "_logged_connection_name"}
NOT_SERVER_ADDRESSES = {"app_key_api.py": {"address"}, "auth_routes.py": {"address"}, "passkey_routes.py": {"address"}, "email_client.py": {"smtp_host"}}
REAL_ASYNC_CLIENT = httpx.AsyncClient


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"could not reach {request.url}", request=request)


@pytest.fixture
def unreachable(monkeypatch):
    def client_that_cannot_connect(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_refuse)
        return REAL_ASYNC_CLIENT(*args, **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", client_that_cannot_connect)


@pytest.fixture
def logs(caplog):
    for name in (None, *logging_setup.app_logger_names()):
        caplog.set_level(logging.DEBUG, logger=name)
    return caplog


def assert_only_the_redacted_address_was_logged(logs):
    text = logs.text
    assert SHOWN_URL in text
    assert not [part for part in SECRET_PARTS if part in text], text


@pytest.mark.parametrize("url, shown", [
    (SECRET_URL, SHOWN_URL),
    ("http://ghp_tokenonly@git.example.com/api", "http://git.example.com/api"),
    ("http://LOCALHOST:11434", "http://localhost:11434"),
    ("http://[::1]:8080/v1/?key=abc", "http://[::1]:8080/v1/"),
    ("https://models.example.com", "https://models.example.com"),
])
def test_a_logged_address_keeps_only_scheme_host_port_and_path(url, shown):
    assert logging_setup.logged_address(url) == shown


@pytest.mark.parametrize("url", ["", "not a url", "http://host:notaport/", None, "http://[broken/"])
def test_an_address_that_cannot_be_read_is_not_logged_at_all(url):
    assert logging_setup.logged_address(url) == logging_setup.UNREADABLE_ADDRESS


@pytest.mark.parametrize("text, shown", [
    ("failed 'https://u:pa'ss@h.example/p?k=SECRETKEY' now", "failed 'https://h.example/p now"),
    ('failed "https://u:pa"ss@h.example/p?k=SECRETKEY" now', 'failed "https://h.example/p now'),
    ("failed https://u:pa ss@h.example/p?k=SECRETKEY now", "failed https://h.example/p now"),
    ("failed https://u:pa'ss@h.example:8443?k=SECRETKEY#frag now", "failed https://h.example:8443 now"),
    ("https://h.example/p?k=SECRET'KEY then", "https://h.example/p then"),
])
def test_a_password_or_key_with_quotes_or_spaces_never_shows_any_part(text, shown):
    assert logging_setup.with_logged_addresses(text) == shown


class StopPolling(Exception):
    pass


def _queued_then_unreachable(request: httpx.Request) -> httpx.Response:
    if "/history/" in str(request.url):
        raise httpx.ConnectError(f"could not reach {request.url}", request=request)
    return httpx.Response(200, json={"prompt_id": "prompt-1"})


def test_an_unreachable_comfyui_history_is_logged_without_its_credentials(logs, monkeypatch):
    def client_whose_history_fails(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_queued_then_unreachable)
        return REAL_ASYNC_CLIENT(*args, **kwargs)

    async def stop_after_the_first_retry(seconds):
        raise StopPolling

    monkeypatch.setattr(httpx, "AsyncClient", client_whose_history_fails)
    monkeypatch.setattr(comfyui_client.asyncio, "sleep", stop_after_the_first_retry)
    with pytest.raises(StopPolling):
        asyncio.run(comfyui_client._queue_and_wait(SECRET_URL, {}))
    [logged] = [record.getMessage() for record in logs.records if record.name == "comfyui_client"]
    assert logged == f"could not read ComfyUI history for prompt-1, trying again: could not reach {SHOWN_URL}"


def test_an_unreachable_arty_brain_is_logged_without_its_credentials(unreachable, logs, monkeypatch):
    monkeypatch.setattr(arty_devices, "brain_address", lambda: SECRET_URL)
    monkeypatch.setattr(arty_devices, "brain_key", lambda: "PLACEHOLDER-brain-key")
    with pytest.raises(HTTPException):
        asyncio.run(arty_devices.ask_brain("GET", "/devices"))
    assert "didn't answer GET /devices" in logs.text
    assert_only_the_redacted_address_was_logged(logs)


def test_addresses_inside_error_text_are_redacted():
    text = f"Client error '401' for url '{SHOWN_URL}/models' and again at {SECRET_URL} later"
    shown = logging_setup.with_logged_addresses(text)
    assert shown == f"Client error '401' for url '{SHOWN_URL}/models' and again at {SHOWN_URL} later"


def test_a_connection_that_changes_state_is_logged_without_its_credentials(logs):
    health = ConnectionHealth(lambda: [], lambda *args: None)
    endpoint = SimpleNamespace(id="e1", label="", base_url=SECRET_URL)
    health._record(endpoint, True, "", [])
    health._record(endpoint, False, "refused", None)
    assert "is now unavailable (refused)" in logs.text
    assert_only_the_redacted_address_was_logged(logs)


def test_warming_an_unreachable_model_server_logs_the_redacted_address(unreachable, logs, monkeypatch):
    endpoint = SimpleNamespace(id="e1", label="", provider="ollama", base_url=SECRET_URL)
    monkeypatch.setattr(routes, "endpoints", SimpleNamespace(get=lambda endpoint_id: endpoint))
    assert asyncio.run(routes.warm({"endpoint_id": "e1", "model": "small"})) == {"ok": True}
    assert "couldn't ask" in logs.text
    assert_only_the_redacted_address_was_logged(logs)


def test_warming_an_unreachable_brain_logs_the_redacted_address(unreachable, logs):
    endpoint = SimpleNamespace(id="e1", label="", provider="openai", base_url=SECRET_URL)
    asyncio.run(routes._warm_brain_model(endpoint, "brain"))
    assert "couldn't ask" in logs.text
    assert_only_the_redacted_address_was_logged(logs)


def test_an_unreachable_embedding_server_is_logged_without_its_credentials(unreachable, logs):
    assert asyncio.run(embeddings.embed("hello", SECRET_URL)) is None
    assert_only_the_redacted_address_was_logged(logs)


def test_an_unreachable_image_server_is_logged_without_its_credentials(unreachable, logs):
    assert asyncio.run(comfyui_client.detect(SECRET_URL)) is False
    assert asyncio.run(comfyui_client.list_checkpoints(SECRET_URL)) == []
    assert_only_the_redacted_address_was_logged(logs)


async def _probe_with_one_client() -> tuple:
    async with httpx.AsyncClient() as client:
        return (await model_endpoints._greets_as_arty_engine(client, SECRET_URL),
                await model_endpoints._api_spoken_by(client, SECRET_URL))


def test_probing_a_model_server_logs_the_redacted_address(unreachable, logs):
    assert asyncio.run(model_endpoints.identify_backend(SECRET_URL)) is None
    assert asyncio.run(_probe_with_one_client()) == (False, None)
    assert_only_the_redacted_address_was_logged(logs)


def test_renaming_a_detected_server_logs_the_redacted_address(tmp_path, logs):
    store = model_endpoints.ModelEndpointStore(str(tmp_path))
    detected = model_endpoints._auto_detected_label(model_endpoints.OLLAMA)
    endpoint = store.add(SECRET_URL, "ollama", label=detected)
    model_endpoints._relabel_if_auto_detected(store, endpoint, model_endpoints.ARTY_ENGINE)
    assert "renamed the endpoint" in logs.text
    assert_only_the_redacted_address_was_logged(logs)


def _unredacted_names(node):
    if isinstance(node, ast.Call):
        called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if called in REDACTORS:
            return
        for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
            yield from _unredacted_names(argument)
    elif isinstance(node, ast.Attribute):
        if ADDRESS_NAME.search(node.attr):
            yield ast.unparse(node)
    elif isinstance(node, ast.Name):
        if ADDRESS_NAME.search(node.id):
            yield node.id
    else:
        for child in ast.iter_child_nodes(node):
            yield from _unredacted_names(child)


def _writes_a_log_line(call: ast.Call) -> bool:
    function = call.func
    is_log_method = isinstance(function, ast.Attribute) and function.attr in LOG_METHODS
    return is_log_method or (isinstance(function, ast.Name) and function.id == "print")


def _app_sources() -> list[str]:
    app_dir = os.path.join(REPO, "server_configs")
    modules = [os.path.join(app_dir, name) for name in os.listdir(app_dir) if name.endswith(".py")]
    scripts = [os.path.join(REPO, name) for name in os.listdir(REPO) if name.endswith(".py")]
    return sorted(modules + scripts)


def test_no_log_line_or_printed_message_carries_a_raw_address():
    found = []
    for path in _app_sources():
        with open(path, encoding="utf-8") as source:
            tree = ast.parse(source.read())
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call) and _writes_a_log_line(node)):
            allowed = NOT_SERVER_ADDRESSES.get(os.path.basename(path), set())
            found += [f"{os.path.relpath(path, REPO)}:{call.lineno} {name}"
                      for argument in call.args for name in _unredacted_names(argument) if name not in allowed]
    assert found == []
