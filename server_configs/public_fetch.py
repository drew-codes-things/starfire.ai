from __future__ import annotations

from collections.abc import Callable

import httpcore
import httpx

from capped_replies import drop_the_body_of_a_redirect
from mcp_oauth import is_public_address, resolve_addresses


class NonPublicAddress(httpcore.ConnectError):
    pass


class AddressNotFound(NonPublicAddress):
    pass


def _nothing_more(address) -> bool:
    return False


class PublicOnlyBackend(httpcore.AsyncNetworkBackend):

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None,
                 is_also_refused: Callable[..., bool] = _nothing_more):
        self._inner = inner or httpcore.AnyIOBackend()
        self._is_also_refused = is_also_refused

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                          socket_options=None) -> httpcore.AsyncNetworkStream:
        addresses = await resolve_addresses(host)
        if not addresses:
            raise AddressNotFound(f"could not find an address for {host}")
        if not all(is_public_address(address) and not self._is_also_refused(address) for address in addresses):
            raise NonPublicAddress(f"blocked request to non-public address: {host}")
        return await self._inner.connect_tcp(str(addresses[0]), port, timeout=timeout, local_address=local_address,
                                             socket_options=socket_options)

    async def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options=None):
        raise NonPublicAddress("local sockets are not reachable from a web fetch")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def transport_over(backend: httpcore.AsyncNetworkBackend) -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport(trust_env=False)
    transport._pool = httpcore.AsyncConnectionPool(ssl_context=httpx.create_ssl_context(), network_backend=backend)
    return transport


def public_only_transport(backend: httpcore.AsyncNetworkBackend | None = None,
                          is_also_refused: Callable[..., bool] = _nothing_more) -> httpx.AsyncHTTPTransport:
    return transport_over(PublicOnlyBackend(backend, is_also_refused))


def public_only_client(is_also_refused: Callable[..., bool] = _nothing_more, **options) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=public_only_transport(is_also_refused=is_also_refused), trust_env=False, **options)
    hooks = client.event_hooks
    client.event_hooks = {**hooks, "response": [drop_the_body_of_a_redirect, *hooks["response"]]}
    return client
