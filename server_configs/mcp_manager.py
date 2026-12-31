import asyncio
import json
import logging
from contextlib import AsyncExitStack

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from capped_replies import (IDENTITY_ENCODING, MAX_JSON_REPLY_BYTES, MAX_LONG_REPLY_BYTES, CountedEvents, CountedStream,
                            ReplyTooLarge, cap_the_body)
from connection_words import connection_reason
from logging_setup import logged_address, with_logged_addresses
from mcp_servers_store import with_url_credentials_hidden, without_url_credentials

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 45
TOOL_CALL_TIMEOUT_S = 60
CLOSE_TIMEOUT_S = 10
HTTP_TIMEOUT = httpx.Timeout(30.0, read=300.0)
REMOTE_TRANSPORTS = ("http", "sse")
SIGNED_IN_TRANSPORT = "http"
JSONRPC_CONNECTION_CLOSED = -32000
CONNECTION_CLOSED_MESSAGE = "Connection closed"
EVENT_STREAM = "text/event-stream"
JSONRPC_INTERNAL_ERROR = -32603
TOO_BIG = "the answer of the MCP server was too big for starfire to read"
MEMORY_FOR_MCP_VALUES = 60 * 1024 * 1024
COMMAND_NOT_FOUND = "this command was not found on the server"
CLOSED_STREAM_ERRORS = (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream)


class McpConnectionError(Exception):
    pass


def _first_cause(error: BaseException) -> BaseException:
    seen = error
    while isinstance(seen, BaseExceptionGroup) and seen.exceptions:
        seen = seen.exceptions[0]
    return seen


def _root_cause(error: BaseException) -> str:
    seen = _first_cause(error)
    return str(seen) or type(seen).__name__


def _failure_reason(error: BaseException) -> str:
    cause = _first_cause(error)
    if isinstance(cause, TimeoutError):
        return "timed out"
    if isinstance(cause, FileNotFoundError):
        return COMMAND_NOT_FOUND
    if isinstance(cause, httpx.TransportError):
        return connection_reason(cause)
    return _root_cause(cause)


def _error_code(error: BaseException):
    code = getattr(error, "code", None)
    return code if code is not None else getattr(getattr(error, "error", None), "code", None)


def _is_closed_connection(error: BaseException) -> bool:
    if isinstance(error, CLOSED_STREAM_ERRORS):
        return True
    message = getattr(getattr(error, "error", None), "message", None) or str(error)
    return _error_code(error) == JSONRPC_CONNECTION_CLOSED and message == CONNECTION_CLOSED_MESSAGE


def _is_error_result(result) -> bool:
    return bool(getattr(result, "is_error", False) or getattr(result, "isError", False))


def _id_of_the_call(answer: httpx.Response):
    try:
        asked = json.loads(answer.request.content)
    except (ValueError, RuntimeError):
        return None
    return asked.get("id") if isinstance(asked, dict) else None


class _FailsOneCallWhenTooBig(httpx.AsyncByteStream):

    def __init__(self, counted: CountedStream, call_id, as_an_event: bool):
        self.counted, self.call_id, self.as_an_event = counted, call_id, as_an_event

    async def __aiter__(self):
        try:
            async for piece in self.counted:
                yield piece
        except ReplyTooLarge as error:
            logger.warning("%s: %s", TOO_BIG, error)
            refusal = json.dumps({"jsonrpc": "2.0", "id": self.call_id,
                                  "error": {"code": JSONRPC_INTERNAL_ERROR, "message": TOO_BIG}})
            yield (f"data: {refusal}\n\n" if self.as_an_event else refusal).encode()

    async def aclose(self) -> None:
        await self.counted.aclose()


async def _cap_what_is_kept_whole(answer: httpx.Response) -> None:
    is_an_event_stream = answer.headers.get("content-type", "").lower().startswith(EVENT_STREAM) and answer.is_success
    counted, max_bytes = (CountedEvents, MAX_JSON_REPLY_BYTES) if is_an_event_stream else (CountedStream, MAX_LONG_REPLY_BYTES)
    cap_the_body(answer, counted, max_bytes, MEMORY_FOR_MCP_VALUES)
    call_id = _id_of_the_call(answer)
    if call_id is not None:
        answer.stream = _FailsOneCallWhenTooBig(answer.stream, call_id, is_an_event_stream)


def _capped_client(headers: dict[str, str] | None = None, timeout=None, auth: httpx.Auth | None = None) -> httpx.AsyncClient:
    limits = httpx.Timeout(**timeout.as_dict()) if timeout else HTTP_TIMEOUT
    return httpx.AsyncClient(headers={**(headers or {}), "Accept-Encoding": IDENTITY_ENCODING}, auth=auth, timeout=limits,
                             follow_redirects=True, event_hooks={"response": [_cap_what_is_kept_whole]})


def _tool_list(result) -> list[dict]:
    return [
        {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
        for t in result.tools
    ]


class McpManager:
    def __init__(self):
        self._sessions: dict[str, ClientSession] = {}
        self._serving_tasks: dict[str, tuple[asyncio.Task, asyncio.Event]] = {}
        self._tools_cache: dict[str, list[dict]] = {}
        self._lock = asyncio.Lock()

    async def connect_server(self, server, auth: httpx.Auth | None = None) -> list[dict]:
        return await self.connect(server.id, server.command, server.args, server.env or None,
                                  transport=getattr(server, "transport", "stdio") or "stdio",
                                  url=getattr(server, "url", "") or "",
                                  headers=getattr(server, "headers", None) or None, auth=auth)

    async def connect(self, server_id: str, command: str, args: list[str],
                       env: dict[str, str] | None = None, transport: str = "stdio", url: str = "",
                       headers: dict[str, str] | None = None, auth: httpx.Auth | None = None) -> list[dict]:
        async with self._lock:
            self._forget_ended_sessions()
            if server_id in self._sessions:
                return self._tools_cache.get(server_id, [])
            if auth is not None and transport != SIGNED_IN_TRANSPORT:
                raise McpConnectionError("browser sign-in works with streamable HTTP MCP servers only")
            if transport in REMOTE_TRANSPORTS:
                session, tools = await self._connect_remote(server_id, transport, url, headers, auth)
            else:
                session, tools = await self._connect_stdio(server_id, command, args, env)
            self._sessions[server_id] = session
            self._tools_cache[server_id] = tools
            return tools

    async def _connect_stdio(self, server_id: str, command: str, args: list[str],
                             env: dict[str, str] | None) -> tuple[ClientSession, list[dict]]:
        params = StdioServerParameters(command=command, args=args, env=env)

        async def open_streams(stack: AsyncExitStack):
            return await stack.enter_async_context(stdio_client(params))

        try:
            return await self._start_serving(server_id, open_streams, f"MCP server {server_id}")
        except Exception as e:
            raise McpConnectionError(f"failed to start '{command}': {_failure_reason(e)}") from e

    async def _connect_remote(self, server_id: str, transport: str, url: str, headers: dict[str, str] | None,
                              auth: httpx.Auth | None) -> tuple[ClientSession, list[dict]]:
        if not url:
            raise McpConnectionError(f"an {transport.upper()} MCP server needs a URL")

        async def open_streams(stack: AsyncExitStack):
            if transport == "http":
                client = _capped_client(headers, auth=auth)
                await stack.enter_async_context(client)
                return await stack.enter_async_context(streamable_http_client(url, http_client=client))
            return await stack.enter_async_context(sse_client(url, headers=headers or None,
                                                              httpx_client_factory=_capped_client))

        try:
            return await self._start_serving(server_id, open_streams,
                                             f"remote MCP server at {logged_address(url)}")
        except Exception as e:
            raise McpConnectionError(f"failed to connect to '{without_url_credentials(url)}': "
                                     f"{with_url_credentials_hidden(_failure_reason(e))}") from e

    async def _start_serving(self, server_id: str, open_streams, name: str) -> tuple[ClientSession, list[dict]]:
        ready: asyncio.Future = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()
        task = asyncio.create_task(self._serve(open_streams, name, ready, stop))
        try:
            session, tools = await asyncio.wait_for(ready, timeout=CONNECT_TIMEOUT_S + 5)
        except asyncio.TimeoutError:
            stop.set()
            task.cancel()
            raise
        except Exception:
            stop.set()
            raise
        self._serving_tasks[server_id] = (task, stop)
        return session, tools

    async def _serve(self, open_streams, name: str, ready: asyncio.Future, stop: asyncio.Event) -> None:
        try:
            async with AsyncExitStack() as stack:
                streams = await open_streams(stack)
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
                await asyncio.wait_for(session.initialize(), timeout=CONNECT_TIMEOUT_S)
                tools = _tool_list(await asyncio.wait_for(session.list_tools(), timeout=CONNECT_TIMEOUT_S))
                if not ready.done():
                    ready.set_result((session, tools))
                await stop.wait()
        except BaseException as e:
            if not ready.done():
                ready.set_exception(e if isinstance(e, Exception) else McpConnectionError(_root_cause(e)))
            elif not isinstance(e, asyncio.CancelledError):
                logger.warning("%s closed: %s", name, with_logged_addresses(_root_cause(e)))

    def _pop_entries(self, server_id: str):
        serving = self._serving_tasks.pop(server_id, None)
        self._sessions.pop(server_id, None)
        self._tools_cache.pop(server_id, None)
        return serving

    def _forget_ended_sessions(self) -> None:
        ended = [server_id for server_id, (task, _stop) in self._serving_tasks.items() if task.done()]
        for server_id in ended:
            logger.info("MCP server %s is no longer connected, it reconnects when next needed", server_id)
            self._pop_entries(server_id)

    async def _drop_closed_session(self, server_id: str, session: ClientSession) -> None:
        async with self._lock:
            if self._sessions.get(server_id) is not session:
                return
            serving = self._pop_entries(server_id)
        logger.info("MCP server %s closed its connection, it reconnects when next needed", server_id)
        await self._close(server_id, serving)

    async def disconnect(self, server_id: str) -> None:
        async with self._lock:
            serving = self._pop_entries(server_id)
        await self._close(server_id, serving)

    async def _close(self, server_id: str, serving) -> None:
        if not serving:
            return
        task, stop = serving
        stop.set()
        try:
            await asyncio.wait_for(task, timeout=CLOSE_TIMEOUT_S)
        except (asyncio.TimeoutError, Exception) as e:
            task.cancel()
            logger.warning("error closing MCP server %s: %s", server_id, _root_cause(e))

    def is_connected(self, server_id: str) -> bool:
        self._forget_ended_sessions()
        return server_id in self._sessions

    def list_tools(self, server_id: str) -> list[dict]:
        self._forget_ended_sessions()
        return self._tools_cache.get(server_id, [])

    def get_all_openai_schemas(self, enabled_ids: set[str]) -> list[dict]:
        self._forget_ended_sessions()
        schemas = []
        for server_id, tools in self._tools_cache.items():
            if server_id not in enabled_ids:
                continue
            for tool in tools:
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": f"mcp__{server_id}__{tool['name']}",
                        "description": tool["description"],
                        "parameters": tool["input_schema"] or {"type": "object", "properties": {}},
                    },
                })
        return schemas

    async def call_tool(self, qualified_name: str, arguments: dict) -> str:
        if not qualified_name.startswith("mcp__"):
            raise McpConnectionError(f"not an MCP tool: {qualified_name}")
        try:
            _, server_id, tool_name = qualified_name.split("__", 2)
        except ValueError:
            raise McpConnectionError(f"malformed MCP tool name: {qualified_name}")

        self._forget_ended_sessions()
        session = self._sessions.get(server_id)
        if not session:
            raise McpConnectionError(f"MCP server not connected: {server_id}")

        try:
            result = await asyncio.wait_for(session.call_tool(tool_name, arguments), timeout=TOOL_CALL_TIMEOUT_S)
        except Exception as error:
            if not _is_closed_connection(error):
                raise
            await self._drop_closed_session(server_id, session)
            raise McpConnectionError(f"MCP server {server_id} closed its connection; "
                                     "it reconnects on the next chat") from error
        parts = []
        for block in getattr(result, "content", []) or []:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        text = "\n".join(parts) or "(tool returned no content)"
        if _is_error_result(result):
            text = f"error: {text}"
        return text


mcp_manager = McpManager()
