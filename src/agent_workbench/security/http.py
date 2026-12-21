"""HTTP 响应安全头：全局反点击劫持 + 报告接口严格 CSP.

SPA 与 API 响应统一加 `frame-ancestors 'none'` + `X-Frame-Options: DENY`；报告
markdown 走更严格的 `default-src 'none'` CSP 禁外链图片追踪像素。纯 ASGI 实现，
security 层不引入 fastapi 依赖。
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from typing import Any, cast

_REPORT_PATH = re.compile(r"^/api/v1/tasks/[^/]+/report/?$")
_TASK_MUTATION_PATH = re.compile(r"^/api/v1/tasks(?:/[^/]+/(?:start|resume))?/?$")
_AGENT_DRY_RUN_PATH = re.compile(r"^/api/v1/agents/[^/]+/dry-run/?$")
_AUTH_PATH = re.compile(r"^/api/v1/auth/(?:register|login)/?$")
_LOGIN_PATH = re.compile(r"^/api/v1/auth/login/?$")
_REGISTER_PATH = re.compile(r"^/api/v1/auth/register/?$")
# 限流分桶表超过该规模时清理过期桶，防止大量源地址撑爆内存
_MAX_RATE_LIMIT_BUCKETS = 1024

REPORT_CSP = "default-src 'none'; img-src 'self' data:; frame-ancestors 'none'"
APP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
REFERRER_POLICY = "no-referrer"
PERMISSIONS_POLICY = "geolocation=(), microphone=(), camera=()"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class SecurityHeadersMiddleware:
    """全部 HTTP 响应加反点击劫持头；报告路径保持严格 CSP."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        policy = REPORT_CSP if _REPORT_PATH.match(scope.get("path", "")) else APP_CSP

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                managed = {
                    b"content-security-policy",
                    b"x-frame-options",
                    b"x-content-type-options",
                    b"referrer-policy",
                    b"permissions-policy",
                }
                headers = [(name, value) for name, value in headers if name.lower() not in managed]
                headers.extend(
                    [
                        (b"content-security-policy", policy.encode("ascii")),
                        (b"x-frame-options", b"DENY"),
                        (b"x-content-type-options", b"nosniff"),
                        (b"referrer-policy", REFERRER_POLICY.encode("ascii")),
                        (b"permissions-policy", PERMISSIONS_POLICY.encode("ascii")),
                    ]
                )
                message["headers"] = headers
            await send(message)

        await self._app(scope, receive, send_with_security_headers)


class BodySizeLimitMiddleware:
    """请求体大小限制（SEC）：content-length 超限或实际读取超限即 413.

    L14：content-length 缺失（chunked 传输）时同样按实际累计字节数限流，
    避免攻击者用 chunked 传输绕过 4MB 上限；纯 ASGI 实现，security 层不依赖 fastapi。
    """

    def __init__(
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        max_bytes: int,
    ) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        content_length = _header(scope, b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > self._max_bytes:
                    await _send_413(send)
                    return
            except ValueError:
                pass  # 非法 content-length 交下游处理

        # L14：包裹 receive 累计实际 body 字节数，chunked 传输也能限流；
        # 超限时返回 http.disconnect，让下游视同客户端中断。
        received_bytes = 0

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self._max_bytes:
                    return {"type": "http.disconnect"}
            return message

        await self._app(scope, limited_receive, send)


class RateLimitMiddleware:
    """固定窗口限流：按客户端地址限制任务创建 / 启动 / 恢复频率（429 + Retry-After）.

    只拦会写库或派生 runner 的 POST 端点，读接口、SSE 与探针不受影响。计数为
    单进程内存态。默认不信任 X-Forwarded-For（按 TCP 对端地址分桶）；只有当
    对端来自 `trusted_proxies` 配置的可信反向代理 IP/CIDR 时，才从
    X-Forwarded-For 右侧提取第一个非可信代理地址作为真实客户端地址。
    多副本部署时每个副本独立计数，应在网关层再设一层全局限流。
    """

    def __init__(  # noqa: PLR0913 -- 限流参数（任务/认证两套窗口）
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        *,
        max_requests: int,
        window_s: float = 60.0,
        trusted_proxies: str | Iterable[str] = (),
        auth_max_requests: int = 0,
        auth_window_s: float = 60.0,
    ) -> None:
        self._app = app
        self._max_requests = max_requests
        self._window_s = window_s
        self._auth_max_requests = auth_max_requests
        self._auth_window_s = auth_window_s
        self._trusted = _parse_trusted_proxies(trusted_proxies)
        self._buckets: dict[str, tuple[float, int]] = {}

    def client_address(self, scope: Scope) -> str:
        """解析用于限流分桶的客户端地址（默认只看 TCP 对端，不信任代理头）."""
        client = scope.get("client")
        peer = str(client[0]) if client else "unknown"
        if not self._trusted or not _is_trusted(peer, self._trusted):
            return peer
        forwarded = _header(scope, b"x-forwarded-for")
        if forwarded:
            chain = [
                part.strip() for part in forwarded.decode("latin-1").split(",") if part.strip()
            ]
            for candidate in reversed(chain):
                if not _is_trusted(candidate, self._trusted):
                    return _normalize_ip(candidate) or candidate
            if chain:
                return _normalize_ip(chain[0]) or chain[0]
        real_ip = _header(scope, b"x-real-ip")
        if real_ip:
            value = real_ip.decode("latin-1").strip()
            if value:
                return _normalize_ip(value) or value
        return peer

    def _hit(
        self,
        key: str,
        now: float,
        *,
        max_requests: int | None = None,
        window_s: float | None = None,
    ) -> tuple[bool, int]:
        limit = self._max_requests if max_requests is None else max_requests
        window = self._window_s if window_s is None else window_s
        window_start, count = self._buckets.get(key, (now, 0))
        if now - window_start >= window:
            window_start, count = now, 0
        if count >= limit:
            retry_after = max(1, int(window - (now - window_start)) + 1)
            return False, retry_after
        self._buckets[key] = (window_start, count + 1)
        if len(self._buckets) > _MAX_RATE_LIMIT_BUCKETS:
            longest = max(self._window_s, self._auth_window_s)
            self._buckets = {k: v for k, v in self._buckets.items() if now - v[0] < longest}
        return True, 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("method") == "POST":
            path = str(scope.get("path", ""))
            now = time.monotonic()
            if self._auth_max_requests > 0 and _AUTH_PATH.match(path):
                # 登录/注册各自独立分桶，且只作「来源 IP 高水位」DoS 防护
                # （阈值远高于账号维度失败计数）。此前两者共用一个桶、10 次就锁死，
                # 任一匿名请求都会消耗配额，正确密码也被 429。
                kind = "login" if _LOGIN_PATH.match(path) else "register"
                key = f"auth:{kind}:{self.client_address(scope)}"
                allowed, retry_after = self._hit(
                    key,
                    now,
                    max_requests=self._auth_max_requests,
                    window_s=self._auth_window_s,
                )
                if not allowed:
                    await _send_429(send, retry_after)
                    return
            elif _TASK_MUTATION_PATH.match(path) or _AGENT_DRY_RUN_PATH.match(path):
                # 开启用户体系时认证中间件写入 user:<id>，限流按用户计数；
                # 单用户模式保持按客户端地址计数。
                state = scope.get("state") or {}
                key = str(state.get("rate_limit_key") or self.client_address(scope))
                allowed, retry_after = self._hit(key, now)
                if not allowed:
                    await _send_429(send, retry_after)
                    return
        await self._app(scope, receive, send)


def _parse_trusted_proxies(
    raw: str | Iterable[str],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in raw if str(part).strip()]
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in items:
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError as exc:
            raise ValueError(f"invalid trusted proxy entry: {item!r}") from exc
    return tuple(networks)


def _normalize_ip(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    # 容忍 [IPv6]:port / IPv4:port 形式
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    elif text.count(":") == 1 and "." in text:
        text = text.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(text.split("%", 1)[0]))
    except ValueError:
        return None


def _is_trusted(value: str, networks: tuple[Any, ...]) -> bool:
    normalized = _normalize_ip(value)
    if normalized is None or not networks:
        return False
    address = ipaddress.ip_address(normalized)
    return any(address in network for network in networks)


def _header(scope: Scope, name: bytes) -> bytes | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return cast(bytes, value)
    return None


async def _send_413(send: Send) -> None:
    body = json.dumps({"detail": "request body too large"}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _send_429(send: Send, retry_after: int) -> None:
    body = json.dumps({"detail": "rate limit exceeded; retry later"}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 429,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"retry-after", str(retry_after).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
