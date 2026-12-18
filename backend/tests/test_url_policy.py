"""URL 策略分支回归（补充）：无主机、DNS 失败、IPv4-mapped、子域后缀."""

from __future__ import annotations

import asyncio
import socket
from urllib.parse import urlparse

import pytest

from agent_workbench.security import url_policy
from agent_workbench.security.url_policy import (
    DEFAULT_ALLOWED_PORTS,
    UrlBlockedError,
    ensure_url_allowed,
    open_pinned_connection,
    parse_allowed_ports,
)
from agent_workbench.tools.browser.proxy import PinnedEgressProxy
from tests.helpers import fixture_server


async def test_missing_host_blocked() -> None:
    with pytest.raises(UrlBlockedError, match="missing host"):
        await ensure_url_allowed("http:///path")


async def test_userinfo_blocked() -> None:
    with pytest.raises(UrlBlockedError, match="userinfo is not allowed"):
        await ensure_url_allowed("http://user@example.com/")


async def test_invalid_port_blocked() -> None:
    with pytest.raises(UrlBlockedError, match="invalid port"):
        await ensure_url_allowed("http://example.com:not-a-port/")


async def test_empty_dns_answer_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(url_policy.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(UrlBlockedError, match="dns returned no addresses"):
        await ensure_url_allowed("http://empty.example/")


async def test_dns_failure_blocked() -> None:
    with pytest.raises(UrlBlockedError, match="dns resolution failed"):
        await ensure_url_allowed("http://nonexistent-host.invalid/")


async def test_ipv4_mapped_loopback_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        url_policy.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:127.0.0.1", 0))],
    )
    with pytest.raises(UrlBlockedError, match="private or reserved"):
        await ensure_url_allowed("http://mapped.example/")
    await ensure_url_allowed("http://mapped.example/", allow_loopback=True)


async def test_allowlist_subdomain_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        url_policy.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    await ensure_url_allowed("https://sub.example.com/x", frozenset({"example.com"}))
    with pytest.raises(UrlBlockedError, match="not in allowlist"):
        await ensure_url_allowed("https://evil.example.org/x", frozenset({"example.com"}))


async def test_second_dns_answer_cannot_rebind_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-G-002：检查时公网地址、连接时 127.0.0.1 的重绑定必须失败/不发生."""
    answers = [
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    ]
    calls: list[object] = []
    connected: list[str] = []

    def fake_getaddrinfo(*args, **kwargs):
        calls.append(args)
        return answers[len(calls) - 1]

    async def fake_open_connection(host: str, port: int):
        connected.append(host)
        return object(), object()

    monkeypatch.setattr(url_policy.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(url_policy.asyncio, "open_connection", fake_open_connection)
    _reader, _writer, target = await open_pinned_connection("https://rebind.example/")
    assert target.port == 443
    assert str(target.addresses[0]) == "93.184.216.34"
    # 只允许一次解析，且实际连接固定在该次校验过的地址上
    assert len(calls) == 1
    assert connected == ["93.184.216.34"]


async def test_pinned_connection_fails_after_all_validated_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        url_policy.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    async def refuse_connection(host: str, port: int):
        raise OSError("connection refused")

    monkeypatch.setattr(url_policy.asyncio, "open_connection", refuse_connection)
    with pytest.raises(OSError, match="could not connect to validated addresses"):
        await open_pinned_connection("http://unreachable.example/")


async def test_pinned_proxy_forwards_and_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """代理真实转发明文请求；未豁免时私网目标在连接层被拒绝."""
    with fixture_server({"/page": "<html><body>proxy-ok</body></html>"}) as base:
        proxy = PinnedEgressProxy(
            frozenset(), allow_loopback=True, allowed_ports=frozenset({urlparse(base).port})
        )
        proxy_url = await proxy.start()
        port = urlparse(proxy_url).port
        assert port is not None
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            request = (
                f"GET {base}/page HTTP/1.1\r\nHost: 127.0.0.1:{urlparse(base).port}\r\n"
                "Connection: close\r\n\r\n"
            )
            writer.write(request.encode())
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            assert b" 200 " in head.split(b"\r\n", 1)[0]
            length = next(
                int(line.split(b":", 1)[1])
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            )
            body = await reader.readexactly(length)
            assert b"proxy-ok" in body
            writer.close()
        finally:
            await proxy.close()

        blocked = PinnedEgressProxy(frozenset(), allow_loopback=False)
        blocked_url = await blocked.start()
        blocked_port = urlparse(blocked_url).port
        assert blocked_port is not None
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", blocked_port)
            writer.write(b"GET http://127.0.0.1:1/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            assert head.startswith(b"HTTP/1.1 502")
            writer.close()
        finally:
            await blocked.close()


# ---- 浏览器出网端口白名单 ----


async def test_non_standard_port_blocked_before_dns() -> None:
    """默认白名单不含 8443：在 DNS 之前拒绝（不触发解析，也不发起连接）."""
    with pytest.raises(UrlBlockedError, match="port not allowed: 8443"):
        await ensure_url_allowed("https://example.com:8443/x", allowed_ports=DEFAULT_ALLOWED_PORTS)


async def test_default_ports_80_and_443_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        url_policy.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    await ensure_url_allowed("http://example.com/x", allowed_ports=DEFAULT_ALLOWED_PORTS)
    await ensure_url_allowed("https://example.com/x", allowed_ports=DEFAULT_ALLOWED_PORTS)
    with pytest.raises(UrlBlockedError, match="port not allowed: 8080"):
        await ensure_url_allowed(
            "http://example.com:8080/x", allowed_ports=DEFAULT_ALLOWED_PORTS
        )


async def test_custom_allowed_ports_parser_and_validation() -> None:
    assert parse_allowed_ports("80, 443 ,8443") == frozenset({80, 443, 8443})
    with pytest.raises(ValueError, match="invalid port"):
        parse_allowed_ports("80,abc")
    with pytest.raises(ValueError, match="out of range"):
        parse_allowed_ports("0,443")
    with pytest.raises(ValueError, match="must not be empty"):
        parse_allowed_ports(" , ")


async def test_pinned_proxy_rejects_connect_to_non_whitelisted_port() -> None:
    """默认代理配置只放行 80/443；CONNECT 8443 直接 502，不解析域名、不建连."""
    proxy = PinnedEgressProxy(frozenset(), allow_loopback=False)
    proxy_url = await proxy.start()
    port = urlparse(proxy_url).port
    assert port is not None
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"CONNECT example.com:8443 HTTP/1.1\r\nHost: example.com:8443\r\n\r\n")
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        assert head.startswith(b"HTTP/1.1 502")
        writer.close()
    finally:
        await proxy.close()
