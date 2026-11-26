"""ToolRegistry（§5.2.4）：角色-工具白名单 + 统一治理（超时/取消/风险等级）.

白名单先于执行：越权调用直接拒绝，不触碰 handler。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from pydantic import ValidationError

from app.core.models import ToolCall
from app.observability.tracing import span
from app.tools.base import Tool


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def tools_for(self, role: str) -> list[Tool]:
        return [t for t in self._tools.values() if role in t.allowed_roles]

    def schemas_for(self, role: str) -> list[dict[str, Any]]:
        return [t.schema() for t in self.tools_for(role)]

    async def call(self, role: str, call: ToolCall) -> ToolCall:
        tool = self._tools.get(call.name)
        if tool is None or role not in tool.allowed_roles:
            call.error = f"tool '{call.name}' not permitted for role '{role}'"
            call.risk_level = tool.risk if tool else None
            return call

        call.risk_level = tool.risk
        try:
            args = tool.args_model.model_validate(call.arguments)
        except ValidationError as exc:
            call.error = f"invalid arguments: {exc}"
            return call

        started = time.perf_counter()
        try:
            with span("tool.call", tool=call.name, role=role):
                call.result = await asyncio.wait_for(tool.run(**args.model_dump()), tool.timeout_s)
        except TimeoutError:
            call.error = f"tool '{call.name}' timed out after {tool.timeout_s}s"
        except asyncio.CancelledError:
            call.error = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001 -- 治理边界：工具异常一律转为协议错误
            call.error = f"{type(exc).__name__}: {exc}"
        call.duration_ms = int((time.perf_counter() - started) * 1000)
        return call
