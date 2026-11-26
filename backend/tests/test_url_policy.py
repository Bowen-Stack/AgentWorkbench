"""URL 策略分支回归（SEC-01/02 补充）：无主机、DNS 失败、IPv4-mapped、子域后缀."""

from __future__ import annotations

import socket

import pytest

from agent_workbench.security import url_policy
from agent_workbench.security.url_policy import UrlBlockedError, ensure_url_allowed


async def test_missing_host_blocked() -> None:
    with pytest.raises(UrlBlockedError, match="missing host"):
        await ensure_url_allowed("http:///path")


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
