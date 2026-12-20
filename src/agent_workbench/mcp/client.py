"""MCP：协议生命周期客户端（步骤 1.3）.

把 transport 组合成可用的 MCP 客户端，实现协议生命周期：

1. **initialize 握手**：客户端发 `initialize`（携带自身协议版本 + 能力声明），
   server 返回其协议版本 + 能力，双方据此确定可用的能力集合（能力协商）。
2. **initialized 通知**：客户端握手成功后发 `notifications/initialized`，告知
   server 可以开始正常收发。
3. **tools/list**：枚举 server 暴露的工具（name/description/inputSchema）。
4. **tools/call**：调用某个工具，返回结构化结果（`content` + `isError`）。

设计要点（面试可讲）：
- **能力协商**是 MCP 的关键机制：客户端和 server 在 `initialize` 交换各自支持
  的能力（tools/resources/prompts/sampling/...），后续行为只在双方都支持时启用。
  这避免了「盲目调用一个 server 根本不支持的能力」。
- **握手顺序固定**：必须先 `initialize` 收到响应、再发 `initialized` 通知，
  server 在收到通知前有权拒绝一切其他请求。
- **协议版本校验**：client 声明支持的版本，server 返回实际采用的版本，
  不匹配时上层可决定降级或报错。

本模块同样不依赖任何 SDK，transport 可注入假实现，离线可测。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agent_workbench import __version__
from agent_workbench.mcp.rpc import Notification, Request
from agent_workbench.mcp.transport import Transport

# 本客户端声明的 MCP 协议版本；SUPPORTED_PROTOCOL_VERSIONS 为客户端能与之
# 互操作的 server 版本集合（L7：握手时按集合匹配而非严格单版本相等，兼容后续
# 日期版本号）。当前实现仅完全互操作 2024-11-05。
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({PROTOCOL_VERSION})


class MCPError(Exception):
    """MCP 协议级错误：握手失败、server 返回错误、能力不支持等."""


class ToolDefinition(BaseModel):
    """MCP 工具定义（tools/list 返回的元素）."""

    name: str
    description: str = ""
    inputSchema: dict[str, Any] = Field(default_factory=dict)


class CallToolResult(BaseModel):
    """tools/call 的结果（结构化 content + 是否错误）."""

    content: list[dict[str, Any]] = Field(default_factory=list)
    isError: bool = False

    def text(self) -> str:
        """把 content 折叠为纯文本（取所有 type=text 的片段拼接）."""
        parts = [c.get("text", "") for c in self.content if c.get("type") == "text"]
        return "\n".join(parts)


class ClientCapabilities(BaseModel):
    """客户端声明支持的能力；`tools` 启用后 server 才会接受 tools/* 请求."""

    tools: dict[str, Any] = Field(default_factory=dict)


class MCPClient:
    """MCP 协议客户端：握手 + 工具枚举 + 工具调用."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._next_id = 0
        self._initialized = False
        self._server_capabilities: dict[str, Any] = {}
        self._server_info: dict[str, Any] = {}

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    async def _request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        req = Request(id=self._new_id(), method=method, params=params)
        resp = await self._transport.send(req)
        if resp.error is not None:
            raise MCPError(f"{method} failed: [{resp.error.code}] {resp.error.message}")
        return resp.result

    async def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        notif = Notification(method=method, params=params)
        await self._transport.send_notification(notif)

    async def initialize(self) -> dict[str, Any]:
        """执行握手：initialize + initialized 通知，返回 server 信息."""
        if self._initialized:
            return self._server_info

        result = await self._request(
            "initialize",
            params={
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": ClientCapabilities().model_dump(),
                "clientInfo": {"name": "agent-workbench", "version": __version__},
            },
        )

        server_version = result.get("protocolVersion")
        # L7：按受支持版本集合匹配，server 版本不在集合内时报错（而非仅单版本相等）
        if server_version not in SUPPORTED_PROTOCOL_VERSIONS:
            raise MCPError(
                f"unsupported protocol version: client {PROTOCOL_VERSION} "
                f"vs server {server_version}"
            )

        self._server_capabilities = result.get("capabilities", {})
        self._server_info = result.get("serverInfo", {})
        self._initialized = True

        # 握手成功后发 initialized 通知（server 在收到通知前有权拒绝其他请求）
        await self._notify("notifications/initialized")

        return self._server_info

    async def list_tools(self) -> list[ToolDefinition]:
        """枚举 server 暴露的工具."""
        if not self._initialized:
            raise MCPError("client not initialized; call initialize() first")
        result = await self._request("tools/list")
        return [ToolDefinition.model_validate(t) for t in result.get("tools", [])]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        """调用工具，返回结构化结果."""
        if not self._initialized:
            raise MCPError("client not initialized; call initialize() first")
        result = await self._request(
            "tools/call", params={"name": name, "arguments": arguments or {}}
        )
        return CallToolResult.model_validate(result)

    async def close(self) -> None:
        await self._transport.close()
        self._initialized = False

    @property
    def initialized(self) -> bool:
        return self._initialized

    @property
    def server_capabilities(self) -> dict[str, Any]:
        return dict(self._server_capabilities)

    @property
    def server_info(self) -> dict[str, Any]:
        return dict(self._server_info)

    def supports(self, capability: str) -> bool:
        """查询 server 是否声明支持某个顶层能力（tools/resources/prompts/...）."""
        return capability in self._server_capabilities
