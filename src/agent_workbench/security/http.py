"""HTTP 响应安全头（SEC-14）：报告接口 CSP，禁止外链图片追踪像素.

报告 markdown 由前端 ReactMarkdown 渲染（frontend 负责 img 组件白名单 /
rel=noopener 的后续治理）；后端在 /api/v1/tasks/{id}/report 响应上加
Content-Security-Policy，img-src 只允许同源与 data:，作为纵深防御。
纯 ASGI 实现，security 层不引入 fastapi 依赖。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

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
