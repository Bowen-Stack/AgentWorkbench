"""URL policy with connection pinning for the browser egress proxy.

Resolution happens once per connection. Every returned address is validated and the
proxy passes the selected numeric address to ``asyncio.open_connection``; Chromium
never performs an independent DNS lookup for the destination. TLS remains end-to-end,
so the original hostname is still used by Chromium for SNI and certificate checks.
"""

from __future__ import annotations

import asyncio
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import urlparse

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_CGNAT = ip_network("100.64.0.0/10")
# 浏览器出网默认只放行标准 Web 端口，避免「任意公网端口」成为隐蔽外联/扫描通道；
# 需要其他端口时经 AW_BROWSER_ALLOWED_PORTS 显式配置（逗号分隔）。
DEFAULT_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443})
_PORT_MIN = 1
_PORT_MAX = 65535


def parse_allowed_ports(raw: str) -> frozenset[int]:
    """解析逗号分隔的端口白名单；非法值直接报错（启动期 fail-fast，不静默放宽）。"""
    ports: set[int] = set()
    for raw_item in raw.split(","):
        item = raw_item.strip()
        if not item:
            continue
        try:
            port = int(item)
        except ValueError as exc:
            raise ValueError(f"invalid port in allowed ports: {item!r}") from exc
        if not _PORT_MIN <= port <= _PORT_MAX:
            raise ValueError(f"port out of range: {port}")
        ports.add(port)
    if not ports:
        raise ValueError("allowed ports must not be empty")
    return frozenset(ports)


class UrlBlockedError(ValueError):
    """The URL violates the browser network egress policy."""


@dataclass(frozen=True)
class ResolvedURL:
    host: str
    port: int
    addresses: tuple[IPv4Address | IPv6Address, ...]


def _effective(addr: IPv4Address | IPv6Address) -> IPv4Address | IPv6Address:
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _is_blocked(addr: IPv4Address | IPv6Address) -> bool:
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
        or addr in _CGNAT
    )


async def resolve_url_allowed(
    url: str,
    allowlist: frozenset[str] = frozenset(),
    *,
    allow_loopback: bool = False,
    allowed_ports: frozenset[int] | None = None,
) -> ResolvedURL:
    """Validate a URL and return the exact addresses a transport may connect to."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise UrlBlockedError(f"scheme not allowed: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise UrlBlockedError("userinfo is not allowed")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise UrlBlockedError("missing host")
    if allowlist and not any(host == d or host.endswith("." + d) for d in allowlist):
        raise UrlBlockedError(f"domain not in allowlist: {host}")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise UrlBlockedError("invalid port") from exc
    if allowed_ports is not None and port not in allowed_ports:
        # 端口校验放在 DNS 之前：既省一次解析，也不让「任意端口」触发外联探测。
        raise UrlBlockedError(f"port not allowed: {port}")
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UrlBlockedError(f"dns resolution failed for {host!r}") from exc
    addresses: list[IPv4Address | IPv6Address] = []
    for *_, sockaddr in infos:
        addr = _effective(ip_address(sockaddr[0]))
        if allow_loopback and addr.is_loopback:
            pass
        elif _is_blocked(addr):
            raise UrlBlockedError(f"private or reserved address: {sockaddr[0]}")
        if addr not in addresses:
            addresses.append(addr)
    if not addresses:
        raise UrlBlockedError(f"dns returned no addresses for {host!r}")
    return ResolvedURL(host, port, tuple(addresses))


async def ensure_url_allowed(
    url: str,
    allowlist: frozenset[str] = frozenset(),
    *,
    allow_loopback: bool = False,
    allowed_ports: frozenset[int] | None = None,
) -> None:
    """Compatibility validation helper; transports must use ``open_pinned_connection``."""
    await resolve_url_allowed(
        url, allowlist, allow_loopback=allow_loopback, allowed_ports=allowed_ports
    )


async def open_pinned_connection(
    url: str,
    allowlist: frozenset[str] = frozenset(),
    *,
    allow_loopback: bool = False,
    allowed_ports: frozenset[int] | None = None,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, ResolvedURL]:
    """Resolve, validate, and connect without a second resolver invocation."""
    target = await resolve_url_allowed(
        url, allowlist, allow_loopback=allow_loopback, allowed_ports=allowed_ports
    )
    last_error: OSError | None = None
    for address in target.addresses:
        try:
            reader, writer = await asyncio.open_connection(str(address), target.port)
            return reader, writer, target
        except OSError as exc:
            last_error = exc
    raise OSError(f"could not connect to validated addresses for {target.host}") from last_error
