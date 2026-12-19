"""MCP：协议生命周期客户端测试（步骤 1.3）.

用假 Transport 模拟 MCP server：验证 initialize 握手、能力协商、tools/list、tools/call。
"""

from __future__ import annotations

import pytest

from agent_workbench.mcp.client import (
    CallToolResult,
    MCPClient,
    MCPError,
    ToolDefinition,
)
from agent_workbench.mcp.rpc import (
    ErrorCode,
    Notification,
    Request,
    Response,
    make_error,
    make_result,
)
from agent_workbench.mcp.transport import Transport


class FakeTransport(Transport):
    """记录请求、按 method 返回预置响应的假 transport."""

    def __init__(self, responses: dict[str, dict]) -> None:
        self._responses = responses
        self.requests: list[Request] = []
        self.notifications: list[Notification] = []

    async def send(self, request: Request) -> Response:
        self.requests.append(request)
        result = self._responses.get(request.method)
        if result is None:
            return make_error(request.id, ErrorCode.METHOD_NOT_FOUND, "unknown method")
        return make_result(request.id, result)

    async def send_notification(self, notification: Notification) -> None:
        self.notifications.append(notification)

    async def close(self) -> None:
        pass


def _server_responses() -> dict[str, dict]:
    return {
        "initialize": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "fake-server", "version": "1.0.0"},
        },
        "tools/list": {
            "tools": [
                {
                    "name": "add",
                    "description": "add two numbers",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
        },
        "tools/call": {
            "content": [{"type": "text", "text": "3"}],
            "isError": False,
        },
    }


# ---- 握手 ----


@pytest.mark.asyncio
async def test_initialize_handshake() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)

    info = await client.initialize()

    assert info == {"name": "fake-server", "version": "1.0.0"}
    assert client.initialized is True
    # 握手请求携带协议版本 + 能力声明 + 客户端信息
    init_req = transport.requests[0]
    assert init_req.method == "initialize"
    assert init_req.params["protocolVersion"] == "2024-11-05"
    assert init_req.params["capabilities"]["tools"] == {}
    assert init_req.params["clientInfo"]["name"] == "agent-workbench"
    from agent_workbench import __version__  # noqa: PLC0415

    assert init_req.params["clientInfo"]["version"] == __version__
    assert init_req.params["clientInfo"]["version"] == "0.1.2"
    # 握手成功后发 initialized 通知
    assert transport.notifications[0].method == "notifications/initialized"


@pytest.mark.asyncio
async def test_initialize_idempotent() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)
    await client.initialize()
    await client.initialize()  # 第二次不应重复握手
    assert len([r for r in transport.requests if r.method == "initialize"]) == 1


@pytest.mark.asyncio
async def test_initialize_version_mismatch() -> None:
    responses = _server_responses()
    responses["initialize"]["protocolVersion"] = "1999-01-01"
    transport = FakeTransport(responses)
    client = MCPClient(transport)
    with pytest.raises(MCPError, match="unsupported protocol version"):
        await client.initialize()


@pytest.mark.asyncio
async def test_initialize_server_error_raises() -> None:
    transport = FakeTransport({})  # initialize 未定义 → METHOD_NOT_FOUND
    client = MCPClient(transport)
    with pytest.raises(MCPError, match="initialize failed"):
        await client.initialize()


# ---- 能力协商 ----


@pytest.mark.asyncio
async def test_supports_capability() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)
    await client.initialize()
    assert client.supports("tools") is True
    assert client.supports("resources") is True
    assert client.supports("prompts") is False
    assert client.server_capabilities == {"tools": {}, "resources": {}}


# ---- tools/list ----


@pytest.mark.asyncio
async def test_list_tools() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)
    await client.initialize()
    tools = await client.list_tools()
    assert len(tools) == 1
    assert isinstance(tools[0], ToolDefinition)
    assert tools[0].name == "add"
    assert tools[0].description == "add two numbers"


@pytest.mark.asyncio
async def test_list_tools_requires_init() -> None:
    client = MCPClient(FakeTransport(_server_responses()))
    with pytest.raises(MCPError, match="not initialized"):
        await client.list_tools()


# ---- tools/call ----


@pytest.mark.asyncio
async def test_call_tool() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)
    await client.initialize()
    result = await client.call_tool("add", {"a": 1, "b": 2})
    assert isinstance(result, CallToolResult)
    assert result.text() == "3"
    assert result.isError is False
    # 校验发出的调用请求参数
    call_req = transport.requests[-1]
    assert call_req.method == "tools/call"
    assert call_req.params == {"name": "add", "arguments": {"a": 1, "b": 2}}


@pytest.mark.asyncio
async def test_call_tool_error_result() -> None:
    responses = _server_responses()
    responses["tools/call"] = {
        "content": [{"type": "text", "text": "boom"}],
        "isError": True,
    }
    transport = FakeTransport(responses)
    client = MCPClient(transport)
    await client.initialize()
    result = await client.call_tool("add", {})
    assert result.isError is True
    assert result.text() == "boom"


# ---- 关闭 ----


@pytest.mark.asyncio
async def test_close_resets_initialized() -> None:
    transport = FakeTransport(_server_responses())
    client = MCPClient(transport)
    await client.initialize()
    await client.close()
    assert client.initialized is False
