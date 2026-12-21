"""MCP：接入 ToolRegistry + 六层安全（步骤 1.6）.

把 MCP 能力接入 AgentWorkbench 的治理体系：解析配置 → 建立 transport → 握手 →
list_tools → 生成 Tool 子类 → 注册进 ToolRegistry。之后 MCP 工具与 builtin 工具
在六层安全里**完全同构**，自动继承：

- **L3 审批**：`risk="high"` 的 MCP 工具在 `AgentRunner` 里走 `ApprovalGate`
- **L4 出网检测**：工具参数在 `loop.py` 里过 `check_arguments`（egress 扫描）
- **L5 白名单**：`allowed_roles` 决定哪些角色可调用
- **L6 沙箱**：与 builtin 工具同一套 `ToolRegistry.call` 治理（超时/取消）

设计要点（面试可讲）：MCP 工具进来后不是「裸奔接入」，而是落到既有的
治理链上。这正是「广度补进来、深度不掉队」——第三方能力自动获得本地安全
保证，无需为每个 MCP server 单独写治理代码。

信任边界：MCP server 进程本身是**受信任的扩展代码**（与加载第三方库同级），
六层防线约束的是「模型调用工具」而非「server 进程内部行为」。stdio server
只继承最小系统环境变量（`minimal_subprocess_env`），不会拿到父进程的 LLM key。
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from agent_workbench.core.models import RiskLevel
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.mcp.client import CallToolResult, MCPClient, ToolDefinition
from agent_workbench.mcp.tool import MCPToolCallable, create_mcp_tool
from agent_workbench.mcp.transport import Transport, http_transport, stdio_transport

logger = structlog.get_logger()


class MCPServerConfigError(Exception):
    """MCP server 配置非法（JSON 解析失败、缺 command/url 等）."""


def parse_mcp_servers(config: str) -> list[dict[str, Any]]:
    """解析 AW_MCP_SERVERS 配置字符串为 server 描述列表."""
    if not config.strip():
        return []
    try:
        data = json.loads(config)
    except json.JSONDecodeError as exc:
        raise MCPServerConfigError(f"invalid AW_MCP_SERVERS JSON: {exc}") from exc
    if not isinstance(data, list):
        raise MCPServerConfigError("AW_MCP_SERVERS must be a JSON array")
    for item in data:
        if not isinstance(item, dict):
            raise MCPServerConfigError("each MCP server entry must be an object")
        if "url" not in item and "command" not in item:
            raise MCPServerConfigError("MCP server entry needs 'url' or 'command'")
    return data


async def _connect_server(server: dict[str, Any]) -> MCPClient:
    """按配置建立 transport 并完成握手，返回已初始化的 client."""
    transport: Transport
    if "url" in server:
        transport = await http_transport(server["url"])
    else:
        # 配置约定 command 是 argv 列表（如 ["npx"]）；兼容写成单个可执行文件字符串
        raw_command = server["command"]
        command = [raw_command] if isinstance(raw_command, str) else list(raw_command)
        command.extend(server.get("args", []))
        transport = await stdio_transport(command)

    client = MCPClient(transport)
    try:
        await client.initialize()
    except Exception:
        # 握手失败时关闭 transport，防止 stdio 进程/HTTP 连接泄漏
        await transport.close()
        raise
    return client


def _make_callable(client: MCPClient) -> MCPToolCallable:
    """把 MCP client 的 call_tool 适配为 MCPToolCallable 签名（工具名 + 参数 → 结果）."""

    async def call(name: str, arguments: dict[str, Any]) -> CallToolResult:
        return await client.call_tool(name, arguments)

    return call


async def load_mcp_tools(
    registry: ToolRegistry,
    servers: list[dict[str, Any]],
    *,
    allowed_roles: frozenset[str] | None = None,
    risk: RiskLevel = "high",
    custom_accessible: bool = False,
) -> list[MCPClient]:
    """连接所有 MCP server，把其工具注册进 registry，返回已连接的 client 列表.

    SEC：第三方 MCP 工具默认 `risk="high"`（fail-closed），默认需人工审批；
    调用方只有明确信任某 server 时才显式传 `risk="low"`。`allowed_roles` 默认
    为空（无角色可调用），同样需要调用方显式授权，避免第三方工具裸奔接入。
    client 列表由调用方持有（任务结束时 close），避免连接泄漏。
    """
    clients: list[MCPClient] = []
    try:
        for server in servers:
            client = await _connect_server(server)
            clients.append(client)
            tools: list[ToolDefinition] = await client.list_tools()
            callable_ = _make_callable(client)
            for definition in tools:
                tool_cls = create_mcp_tool(
                    definition,
                    callable_,
                    risk=risk,
                    allowed_roles=allowed_roles,
                    custom_accessible=custom_accessible,
                )
                registry.register(tool_cls())
    except Exception:
        # M5：中途失败时关闭已建立的 client，避免连接泄漏
        await close_mcp_clients(clients)
        raise
    return clients


async def close_mcp_clients(clients: list[MCPClient]) -> None:
    """关闭所有 MCP client 连接（含取消并回收 stdio reader）；单个失败不影响其余."""
    for client in clients:
        try:
            await client.close()
        except Exception:
            logger.exception("failed to close MCP client")
