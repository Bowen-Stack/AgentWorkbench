"""HTTP 响应安全头（SEC-14）：报告接口 CSP，禁止外链图片追踪像素.

报告 markdown 由前端 ReactMarkdown 渲染（frontend 负责 img 组件白名单 /
rel=noopener 的后续治理）；后端在 /api/v1/tasks/{id}/report 响应上加
Content-Security-Policy，img-src 只允许同源与 data:，作为纵深防御。
纯 ASGI 实现，security 层不引入 fastapi 依赖。
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, cast

REPORT_CSP = "default-src 'none'; img-src 'self' data:; frame-ancestors 'none'"
_REPORT_PATH = re.compile(r"^/api/v1/tasks/[^/]+/report/?$")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class ReportCSPMiddleware:
    """给报告 API 响应附加 CSP；其余路径原样透传."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _REPORT_PATH.match(scope.get("path", "")):
            await self._app(scope, receive, send)
            return

        async def send_with_csp(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"content-security-policy", REPORT_CSP.encode("ascii")))
                message["headers"] = headers
            await send(message)

        await self._app(scope, receive, send_with_csp)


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
