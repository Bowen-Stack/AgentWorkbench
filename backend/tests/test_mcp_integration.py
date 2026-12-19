"""MCP：接入 ToolRegistry + 六层安全测试（步骤 1.6）.

验证配置解析、load_mcp_tools 端到端接入、以及 MCP 工具在治理链上的行为。
用 monkeypatch 替换 _connect_server，避免真实连接。
"""

from __future__ import annotations

import pytest

from agent_workbench.api.container import AppContainer
from agent_workbench.config import Settings
from agent_workbench.core.models import ToolCall, ToolErrorCode
from agent_workbench.core.registry import ToolContext, ToolRegistry
from agent_workbench.mcp.client import CallToolResult, ToolDefinition
from agent_workbench.mcp.integration import (
    MCPServerConfigError,
    _connect_server,
    close_mcp_clients,
    load_mcp_tools,
    parse_mcp_servers,
)

# ---- 配置解析 ----


def test_parse_empty_config() -> None:
    assert parse_mcp_servers("") == []
    assert parse_mcp_servers("   ") == []


def test_parse_stdio_server() -> None:
    servers = parse_mcp_servers('[{"command": ["npx"], "args": ["-y", "foo"]}]')
    assert servers == [{"command": ["npx"], "args": ["-y", "foo"]}]


def test_parse_http_server() -> None:
    servers = parse_mcp_servers('[{"url": "http://localhost:9000"}]')
    assert servers == [{"url": "http://localhost:9000"}]


def test_parse_invalid_json() -> None:
    with pytest.raises(MCPServerConfigError, match="invalid AW_MCP_SERVERS JSON"):
        parse_mcp_servers("not json")


def test_parse_non_array() -> None:
    with pytest.raises(MCPServerConfigError, match="must be a JSON array"):
        parse_mcp_servers('{"command": ["npx"]}')


def test_parse_entry_missing_command_and_url() -> None:
    with pytest.raises(MCPServerConfigError, match="needs 'url' or 'command'"):
        parse_mcp_servers('[{"foo": "bar"}]')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("server", "expected_argv"),
    [
        ({"command": ["npx"], "args": ["-y", "foo"]}, ["npx", "-y", "foo"]),
        ({"command": "npx", "args": ["-y", "foo"]}, ["npx", "-y", "foo"]),
        ({"command": ["uvx", "mcp-server"]}, ["uvx", "mcp-server"]),
    ],
)
async def test_connect_server_builds_flat_stdio_argv(
    monkeypatch: pytest.MonkeyPatch,
    server: dict,
    expected_argv: list[str],
) -> None:
    """command 为列表时不能嵌套成 [["npx"], ...]，必须拼成扁平 argv."""
    seen: list[list[str]] = []

    class _FakeTransport:
        async def close(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, transport: object) -> None:
            self.transport = transport

        async def initialize(self) -> None:
            return None

    async def fake_stdio_transport(command: list[str]) -> _FakeTransport:
        seen.append(command)
        return _FakeTransport()

    monkeypatch.setattr("agent_workbench.mcp.integration.stdio_transport", fake_stdio_transport)
    monkeypatch.setattr("agent_workbench.mcp.integration.MCPClient", _FakeClient)

    await _connect_server(server)
    assert seen == [expected_argv]


# ---- load_mcp_tools 端到端 ----


class FakeClient:
    """假 MCP client：list_tools 返回一个工具，call_tool 返回固定结果."""

    def __init__(self) -> None:
        self.called: list[tuple[str, dict]] = []
        self.closed = False

    async def list_tools(self):
        return [
            ToolDefinition(
                name="echo",
                description="echo input",
                inputSchema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            )
        ]

    async def call_tool(self, name, arguments):
        self.called.append((name, arguments))
        return CallToolResult(content=[{"type": "text", "text": f"echoed: {arguments['text']}"}])

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_load_mcp_tools_registers_into_registry(monkeypatch) -> None:
    fake = FakeClient()

    async def fake_connect(server):
        return fake

    monkeypatch.setattr("agent_workbench.mcp.integration._connect_server", fake_connect)

    registry = ToolRegistry()
    clients = await load_mcp_tools(
        registry,
        [{"command": ["npx"]}],
        allowed_roles=frozenset({"researcher"}),
    )

    assert len(clients) == 1
    # 工具已注册，且走白名单治理
    assert len(registry.tools_for("researcher")) == 1
    assert len(registry.tools_for("supervisor")) == 0


@pytest.mark.asyncio
async def test_load_mcp_tools_full_governance_chain(monkeypatch) -> None:
    """端到端：MCP 工具经 ToolRegistry.call 走完整治理（参数校验 + 执行）."""
    fake = FakeClient()

    async def fake_connect(server):
        return fake

    monkeypatch.setattr("agent_workbench.mcp.integration._connect_server", fake_connect)

    registry = ToolRegistry()
    await load_mcp_tools(registry, [{"command": ["npx"]}], allowed_roles=frozenset({"researcher"}))

    # 合法调用：参数校验通过 + 执行成功
    call = ToolCall(name="mcp.echo", arguments={"text": "hi"})
    result = await registry.call("researcher", call, ToolContext(task_id="t", role="researcher"))
    assert result.error_code is None
    assert result.result == "echoed: hi"
    assert fake.called == [("echo", {"text": "hi"})]

    # 越权调用：supervisor 不在白名单 → NOT_PERMITTED
    call2 = ToolCall(name="mcp.echo", arguments={"text": "hi"})
    result2 = await registry.call("supervisor", call2, ToolContext(task_id="t", role="supervisor"))
    assert result2.error_code is ToolErrorCode.NOT_PERMITTED

    # 缺参调用：参数校验拒绝 → INVALID_ARGUMENTS
    call3 = ToolCall(name="mcp.echo", arguments={})
    result3 = await registry.call("researcher", call3, ToolContext(task_id="t", role="researcher"))
    assert result3.error_code is ToolErrorCode.INVALID_ARGUMENTS


@pytest.mark.asyncio
async def test_close_mcp_clients() -> None:
    fake = FakeClient()
    await close_mcp_clients([fake])
    assert fake.closed is True


@pytest.mark.asyncio
async def test_close_mcp_clients_continues_after_one_error() -> None:
    class FailingClient(FakeClient):
        async def close(self) -> None:
            raise RuntimeError("close failed")

    good = FakeClient()
    await close_mcp_clients([FailingClient(), good])
    assert good.closed is True


@pytest.mark.asyncio
async def test_container_wires_mcp_on_startup(monkeypatch, tmp_path) -> None:
    """H1：配置 mcp_servers 后 startup 连接并把工具注册进 registry，shutdown 关闭 client."""
    fake = FakeClient()

    async def fake_connect(server):
        return fake

    monkeypatch.setattr("agent_workbench.mcp.integration._connect_server", fake_connect)

    settings = Settings(
        artifacts_dir=tmp_path,
        checkpoint_db=tmp_path / "ck.db",
        llm_api_key=None,
        mcp_servers='[{"command": ["npx"]}]',
    )
    container = AppContainer(settings)
    try:
        await container.startup()
        # MCP 工具已注册进 registry（supervisor 白名单），与 builtin 工具并存
        assert container.registry.get("mcp.echo") is not None
        assert len(container.mcp_clients) == 1
    finally:
        await container.shutdown()
    # shutdown 后 client 已关闭
    assert fake.closed is True
    assert container.mcp_clients == []
