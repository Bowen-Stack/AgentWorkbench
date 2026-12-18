"""Loopback-only HTTP/CONNECT proxy that pins every browser connection.

Chromium sends all HTTP requests and HTTPS CONNECT tunnels through this proxy. The
proxy validates DNS answers and opens the upstream socket to a validated numeric IP.
This closes the URL-check/browser-DNS TOCTOU gap, including redirects and subresources.
No listener is exposed outside the local machine.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from urllib.parse import urlsplit

import structlog

from agent_workbench.security.url_policy import (
    DEFAULT_ALLOWED_PORTS,
    UrlBlockedError,
    open_pinned_connection,
)

logger = structlog.get_logger()
_MAX_HEADER_BYTES = 32_768


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65_536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()


class PinnedEgressProxy:
    def __init__(
        self,
        allowlist: frozenset[str],
        allow_loopback: bool,
        *,
        allowed_ports: frozenset[int] | None = DEFAULT_ALLOWED_PORTS,
    ) -> None:
        self._allowlist = allowlist
        self._allow_loopback = allow_loopback
        # 默认只放行 80/443（）；测试用 loopback fixture 可显式传 None/自定义端口。
        self._allowed_ports = allowed_ports
        self._server: asyncio.Server | None = None

    async def start(self) -> str:
        if self._server is None:
            self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        socket = self._server.sockets[0].getsockname()
        return f"http://127.0.0.1:{socket[1]}"

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _open(self, url: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer, _ = await open_pinned_connection(
            url,
            self._allowlist,
            allow_loopback=self._allow_loopback,
            allowed_ports=self._allowed_ports,
        )
        return reader, writer

    async def _handle(
        self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ) -> None:
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            head = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), timeout=15)
            if len(head) > _MAX_HEADER_BYTES:
                raise ValueError("proxy request headers too large")
            lines = head.decode("iso-8859-1").split("\r\n")
            method, destination, _version = lines[0].split(" ", 2)
            if method.upper() == "CONNECT":
                url = f"https://{destination}/"
                upstream_reader, upstream_writer = await self._open(url)
                client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await client_writer.drain()
            else:
                if not destination.lower().startswith("http://"):
                    raise UrlBlockedError("plain proxy requests require an absolute http URL")
                upstream_reader, upstream_writer = await self._open(destination)
                # Chromium sends the absolute proxy-form URI; upstream servers expect origin-form.
                target = urlsplit(destination)
                origin_target = target.path or "/"
                if target.query:
                    origin_target += f"?{target.query}"
                request_line = f"{method} {origin_target} HTTP/1.1"
                filtered = [request_line] + [
                    line
                    for line in lines[1:]
                    if line and not line.lower().startswith("proxy-connection:")
                ]
                upstream_writer.write("\r\n".join(filtered).encode("iso-8859-1") + b"\r\n\r\n")
                await upstream_writer.drain()
            await asyncio.gather(
                _relay(client_reader, upstream_writer),
                _relay(upstream_reader, client_writer),
            )
        except (
            TimeoutError,
            UrlBlockedError,
            ValueError,
            ConnectionError,
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ) as exc:
            logger.warning("browser egress request rejected", error_type=type(exc).__name__)
            if not client_writer.is_closing():
                client_writer.write(
                    b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
                )
                with suppress(ConnectionError, OSError):
                    await client_writer.drain()
        finally:
            client_writer.close()
            if upstream_writer is not None:
                upstream_writer.close()
            with suppress(ConnectionError, OSError):
                await client_writer.wait_closed()
            if upstream_writer is not None:
                with suppress(ConnectionError, OSError):
                    await upstream_writer.wait_closed()
