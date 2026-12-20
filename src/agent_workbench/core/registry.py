"""ToolRegistry：角色-工具白名单 + 统一治理（超时/取消/风险等级）.

白名单先于执行：越权调用直接拒绝，不触碰 handler。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import ValidationError

from agent_workbench.core.models import ToolCall, ToolErrorCode
from agent_workbench.core.tool import Tool
from agent_workbench.observability.tracing import span

logger = structlog.get_logger()


@dataclass(frozen=True)
class ToolContext:
    """执行上下文：任务身份由注册表注入，模型不提供 task_id."""

    task_id: str
    role: str


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all_tools(self) -> list[Tool]:
        return list(self._tools.values())

    def is_permitted(
        self, role: str, tool: Tool | None, allowlist: frozenset[str] | None = None
    ) -> bool:
        """权限判定：默认角色白名单；显式 allowlist（自定义 Agent）只放行已选且开放的工具."""
        if tool is None:
            return False
        if allowlist is not None:
            return tool.custom_accessible and tool.name in allowlist
        return role in tool.allowed_roles

    def tools_for(self, role: str, allowlist: frozenset[str] | None = None) -> list[Tool]:
        if allowlist is not None:
            return [
                tool
                for tool in self._tools.values()
                if tool.custom_accessible and tool.name in allowlist
            ]
        return [t for t in self._tools.values() if role in t.allowed_roles]

    def schemas_for(
        self, role: str, allowlist: frozenset[str] | None = None
    ) -> list[dict[str, Any]]:
        return [t.schema() for t in self.tools_for(role, allowlist)]

    async def call(
        self,
        role: str,
        call: ToolCall,
        ctx: ToolContext | None = None,
        *,
        allowlist: frozenset[str] | None = None,
    ) -> ToolCall:
        # L19：已置位的调用（error 非空）直接短路返回，避免重复执行或触发无意义审批
        if call.error is not None:
            return call
        tool = self._tools.get(call.name)
        if tool is None or not self.is_permitted(role, tool, allowlist):
            call.error = f"tool '{call.name}' not permitted for role '{role}'"
            call.error_code = ToolErrorCode.NOT_PERMITTED
            call.risk_level = tool.risk if tool is not None else None
            return call

        call.risk_level = tool.risk
        try:
            args = tool.args_model.model_validate(call.arguments)
        except ValidationError as exc:
            call.error = f"invalid arguments: {exc}"
            call.error_code = ToolErrorCode.INVALID_ARGUMENTS
            return call

        # 缺省可选参数保持 unset：MCP server 的 schema 默认值不能被本地 None 覆盖。
        kwargs = args.model_dump(exclude_unset=True)
        for field in tool.context_fields:
            if ctx is None:
                call.error = f"tool '{call.name}' requires execution context ({field})"
                call.error_code = ToolErrorCode.INVALID_ARGUMENTS
                return call
            kwargs[field] = getattr(ctx, field)

        started = time.perf_counter()
        try:
            with span("tool.call", tool=call.name, role=role):
                call.result = await asyncio.wait_for(tool.run(**kwargs), tool.timeout_s)
        except TimeoutError:
            call.error = f"tool '{call.name}' timed out after {tool.timeout_s}s"
            call.error_code = ToolErrorCode.TIMEOUT
        except asyncio.CancelledError:
            call.error = "cancelled"
            call.error_code = ToolErrorCode.CANCELLED
            raise
        except Exception as exc:  # noqa: BLE001 -- 治理边界：工具异常一律转为协议错误
            # 保留工具抛出的治理语义消息（如 "not in allowlist"、"HTTP 404"、"path escapes"，
            # 均为开发者编写的常量文本，模型需要据此调整），但剥离异常类名这一实现细节：
            # `f"{type(exc).__name__}: {exc}"` 会把 ValueError/RuntimeError 等类型名暴露给模型，
            # 既泄露实现又无必要。类型名仅记日志供运维排查。
            logger.warning("tool execution failed", tool=call.name, error_type=type(exc).__name__)
            call.error = str(exc)
            call.error_code = ToolErrorCode.EXECUTION
        call.duration_ms = int((time.perf_counter() - started) * 1000)
        return call
