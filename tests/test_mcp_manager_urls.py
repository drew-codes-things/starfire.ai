import asyncio
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import pytest
from mcp import MCPError
from mcp.types import CallToolResult, TextContent

import mcp_manager
from mcp_manager import McpConnectionError, McpManager
from measured_time import HELD_SECONDS, answers_within, starting_a_program

QUERY_KEY = "PLACEHOLDER-query-key"
URL_PASSWORD = "PLACEHOLDER-url-password"
SECRET_URL = f"https://reader:{URL_PASSWORD}@mcp.example.test/sse?api_key={QUERY_KEY}"
USER_TOKEN = "PLACEHOLDER-user-token"
TOKEN_URL = f"https://{USER_TOKEN}@mcp.example.test/sse"


def test_a_failed_connection_names_the_server_without_its_url_credentials(monkeypatch):
    @asynccontextmanager
    async def refusing_sse_client(url, headers=None, **options):
        raise RuntimeError(f"Client error '401 Unauthorized' for url '{url}'")
        yield

    monkeypatch.setattr(mcp_manager, "sse_client", refusing_sse_client)
    with pytest.raises(McpConnectionError) as raised:
        asyncio.run(McpManager().connect("remote1", "", [], transport="sse", url=SECRET_URL))
    message = str(raised.value)
    assert "mcp.example.test/sse" in message and "401 Unauthorized" in message
    assert QUERY_KEY not in message and URL_PASSWORD not in message


@pytest.mark.parametrize("url, secrets", [(SECRET_URL, (QUERY_KEY, URL_PASSWORD, "reader")),
                                          (TOKEN_URL, (USER_TOKEN,))])
def test_a_dropped_connection_is_logged_without_its_url_credentials(monkeypatch, caplog, url, secrets):
    class FakeSession:
        def __init__(self, read, write):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            return None

        async def list_tools(self):
            return type("Listed", (), {"tools": []})()

    @asynccontextmanager
    async def dropping_sse_client(url, headers=None, **options):
        yield (None, None)
        raise RuntimeError(f"stream from {url} ended")

    monkeypatch.setattr(mcp_manager, "sse_client", dropping_sse_client)
    monkeypatch.setattr(mcp_manager, "ClientSession", FakeSession)

    async def connect_then_drop():
        manager = McpManager()
        await manager.connect("remote1", "", [], transport="sse", url=url)
        await manager.disconnect("remote1")

    with caplog.at_level(logging.WARNING, logger="mcp_manager"):
        asyncio.run(connect_then_drop())
    assert "remote MCP server at https://mcp.example.test/sse closed" in caplog.text
    assert [secret for secret in secrets if secret in caplog.text] == []


SDK_CONNECTION_CLOSED = -32000


class ClosedSession:
    async def call_tool(self, name, arguments):
        raise MCPError(code=SDK_CONNECTION_CLOSED, message="Connection closed")


class RemoteToolError(Exception):
    code = SDK_CONNECTION_CLOSED


class FailingToolSession:
    async def call_tool(self, name, arguments):
        raise RemoteToolError("the tool itself failed")


def test_a_call_that_hits_a_closed_connection_drops_the_session_so_it_can_reconnect():
    async def scenario():
        manager = McpManager()
        manager._sessions["gone"] = ClosedSession()
        manager._tools_cache["gone"] = [{"name": "echo", "description": "", "input_schema": None}]
        with pytest.raises(McpConnectionError, match="closed its connection"):
            await manager.call_tool("mcp__gone__echo", {})
        return manager.is_connected("gone"), manager.get_all_openai_schemas({"gone"})

    assert asyncio.run(scenario()) == (False, [])


def test_a_tool_error_that_is_not_a_closed_connection_keeps_the_session():
    async def scenario():
        manager = McpManager()
        manager._sessions["busy"] = FailingToolSession()
        with pytest.raises(RemoteToolError):
            await manager.call_tool("mcp__busy__echo", {})
        return manager.is_connected("busy")

    assert asyncio.run(scenario()) is True


def test_a_remote_session_whose_transport_ended_is_no_longer_connected():
    async def scenario():
        manager = McpManager()
        ended = asyncio.create_task(asyncio.sleep(0))
        await ended
        manager._sessions["remote"] = object()
        manager._tools_cache["remote"] = [{"name": "echo", "description": "", "input_schema": None}]
        manager._serving_tasks["remote"] = (ended, asyncio.Event())
        return manager.is_connected("remote"), manager.list_tools("remote")

    assert asyncio.run(scenario()) == (False, [])


class AnsweringSession:
    def __init__(self, result):
        self.result = result

    async def call_tool(self, name, arguments):
        return self.result


def tool_answer(result) -> str:
    async def scenario():
        manager = McpManager()
        manager._sessions["disk"] = AnsweringSession(result)
        return await manager.call_tool("mcp__disk__write", {"path": "notes.txt"})

    return asyncio.run(scenario())


def test_a_tool_result_flagged_as_an_error_reaches_the_model_and_page_as_an_error():
    failed = CallToolResult(content=[TextContent(type="text", text="disk quota exceeded")], is_error=True)
    assert tool_answer(failed) == "error: disk quota exceeded"


def test_an_older_library_result_spelled_is_error_in_camel_case_is_still_an_error():
    older = SimpleNamespace(content=[SimpleNamespace(text="disk quota exceeded")], isError=True)
    assert tool_answer(older) == "error: disk quota exceeded"


def test_an_ordinary_tool_result_is_passed_on_as_it_is():
    worked = CallToolResult(content=[TextContent(type="text", text="saved")], is_error=False)
    assert tool_answer(worked) == "saved"


STDIO_CHILD = os.path.join(ROOT, "tests", "mcp_stdio_child.py")
CHILD_EXIT_SECONDS = 10


def child_is_running(pid_path) -> bool:
    with open(pid_path, encoding="utf-8") as handle:
        pid = int(handle.read())
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:
            return stat.read().split()[2] != "Z"
    except FileNotFoundError:
        return False


def test_a_stdio_server_opened_in_one_task_closes_cleanly_from_another(tmp_path, caplog):
    pid_path = tmp_path / "child.pid"

    async def scenario():
        manager = McpManager()
        tools = await asyncio.create_task(manager.connect("local", sys.executable, [STDIO_CHILD, str(pid_path)]))
        answer = await asyncio.create_task(manager.call_tool("mcp__local__ping", {}))
        await asyncio.create_task(manager.disconnect("local"))
        return [tool["name"] for tool in tools], answer, manager.is_connected("local")

    with caplog.at_level(logging.DEBUG, logger="mcp_manager"):
        assert asyncio.run(asyncio.wait_for(scenario(), timeout=60)) == (["ping"], "pong", False)
    assert "error closing" not in caplog.text and "cancel scope" not in caplog.text
    waited = 0.0
    while child_is_running(pid_path) and waited < CHILD_EXIT_SECONDS:
        time.sleep(0.1)
        waited += 0.1
    assert not child_is_running(pid_path)


def test_a_stdio_server_that_cannot_start_names_its_command(tmp_path):
    missing = str(tmp_path / "no-such-program")
    with pytest.raises(McpConnectionError, match=f"failed to start '{missing}'"):
        asyncio.run(McpManager().connect("broken", missing, []))


def test_a_stdio_server_that_never_answers_says_it_timed_out(monkeypatch):
    monkeypatch.setattr(mcp_manager, "CONNECT_TIMEOUT_S", 1)
    silent = [sys.executable, "-c", "import time; time.sleep(60)"]
    with answers_within(15, work=starting_a_program), pytest.raises(McpConnectionError) as raised:
        asyncio.run(asyncio.wait_for(McpManager().connect("silent", silent[0], silent[1:]), timeout=HELD_SECONDS))
    assert str(raised.value) == f"failed to start '{sys.executable}': timed out"
