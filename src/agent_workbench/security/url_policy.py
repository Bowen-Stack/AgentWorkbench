"""统一 URL 策略（§9 L2）：协议白名单 + DNS 解析后拒绝内网 / 保留地址.

浏览器工具入口与 page.route 逐请求校验（含重定向与子资源）共用本策略。
allow_loopback 仅供本地 fixture 测试显式开启，生产路径恒为 False。
"""

from __future__ import annotations

import asyncio
import socket
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import urlparse

_ALLOWED_SCHEMES = frozenset({"http", "https"})

# AW-14：CGNAT 共享地址空间（RFC 6598）——云厂商内部服务（如元数据 API）
# 可能在此段，Python ipaddress.is_private 不覆盖，需显式拦截。
_CGNAT = ip_network("100.64.0.0/10")


class UrlBlockedError(ValueError):
    pass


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


async def ensure_url_allowed(
    url: str, allowlist: frozenset[str] = frozenset(), *, allow_loopback: bool = False
) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise UrlBlockedError(f"scheme not allowed: {parsed.scheme!r}")
    host = parsed.hostname or ""
    if not host:
        raise UrlBlockedError("missing host")
    if allowlist and not any(host == d or host.endswith("." + d) for d in allowlist):
        raise UrlBlockedError(f"domain not in allowlist: {host}")
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror as exc:
        raise UrlBlockedError(f"dns resolution failed for {host!r}") from exc
    for *_, sockaddr in infos:
        addr = _effective(ip_address(sockaddr[0]))
        if allow_loopback and addr.is_loopback:
            continue
        if _is_blocked(addr):
            raise UrlBlockedError(f"private or reserved address: {sockaddr[0]}")
