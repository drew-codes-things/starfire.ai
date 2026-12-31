from __future__ import annotations

from collections.abc import Sequence

import httpcore
import httpx

from public_fetch import transport_over


class PinnedBackend(httpcore.AsyncNetworkBackend):

    def __init__(self, addresses: Sequence[str], inner: httpcore.AsyncNetworkBackend | None = None):
        self._addresses = tuple(addresses)
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                          socket_options=None) -> httpcore.AsyncNetworkStream:
        failure: Exception = httpcore.ConnectError(f"no address is known for {host}")
        for address in self._addresses:
            try:
                return await self._inner.connect_tcp(address, port, timeout=timeout, local_address=local_address,
                                                     socket_options=socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                failure = error
        raise failure

    async def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options=None):
        raise httpcore.ConnectError("a pinned client only reaches its own addresses")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def client_for(addresses: Sequence[str], **options) -> httpx.AsyncClient:
    if not addresses:
        return httpx.AsyncClient(**options)
    return httpx.AsyncClient(transport=transport_over(PinnedBackend(addresses)), trust_env=False, **options)
