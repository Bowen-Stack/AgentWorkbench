"""MCP §1.5：resources/prompts 读取 + sampling 反向调用测试（P3_PLAN §1.3 步骤 1.5）."""

from __future__ import annotations

import pytest

from agent_workbench.mcp.abilities import (
    Prompt,
    Resource,
    create_message_response,
    get_prompt,
    list_prompts,
    list_resources,
    read_resource,
)
from agent_workbench.mcp.client import MCPClient
from agent_workbench.mcp.rpc import ErrorCode, Request, make_error, make_result
from agent_workbench.mcp.transport import Transport


class FakeTransport(Transport):
    """按 method 返回预置响应的假 transport（含 resources/prompts/sampling 数据）."""

    def __init__(self) -> None:
        self._responses: dict[str, dict] = {
            "initialize": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}, "sampling": {}},
                "serverInfo": {"name": "s", "version": "1"},
            },
            "resources/list": {
                "resources": [{"uri": "file:///a.txt", "name": "A", "mimeType": "text/plain"}]
            },
            "resources/read": {"contents": [{"uri": "file:///a.txt", "text": "hello"}]},
            "prompts/list": {
                "prompts": [
                    {
                        "name": "summarize",
                        "description": "summarize a doc",
                        "arguments": [{"name": "doc", "required": True}],
                    }
                ]
            },
            "prompts/get": {
                "messages": [{"role": "user", "content": {"type": "text", "text": "summarize: X"}}]
            },
        }

    async def send(self, request: Request):
        result = self._responses.get(request.method)
        if result is None:
            return make_error(request.id, ErrorCode.METHOD_NOT_FOUND, "unknown")
        return make_result(request.id, result)

    async def send_notification(self, notification) -> None:
        pass

    async def close(self) -> None:
        pass


@pytest.fixture
async def client() -> MCPClient:
    c = MCPClient(FakeTransport())
    await c.initialize()
    return c


# ---- resources ----


@pytest.mark.asyncio
async def test_list_resources(client: MCPClient) -> None:
    resources = await list_resources(client)
    assert len(resources) == 1
    assert isinstance(resources[0], Resource)
    assert resources[0].uri == "file:///a.txt"
    assert resources[0].mimeType == "text/plain"


@pytest.mark.asyncio
async def test_read_resource(client: MCPClient) -> None:
    text = await read_resource(client, "file:///a.txt")
    assert text == "hello"


# ---- prompts ----


@pytest.mark.asyncio
async def test_list_prompts(client: MCPClient) -> None:
    prompts = await list_prompts(client)
    assert len(prompts) == 1
    assert isinstance(prompts[0], Prompt)
    assert prompts[0].name == "summarize"


@pytest.mark.asyncio
async def test_get_prompt(client: MCPClient) -> None:
    text = await get_prompt(client, "summarize", {"doc": "X"})
    assert text == "summarize: X"


# ---- sampling 反向调用 ----


@pytest.mark.asyncio
async def test_create_message_response() -> None:
    class Handler:
        async def create_message(self, messages, max_tokens):
            assert max_tokens == 100
            assert messages == [{"role": "user", "content": "hi"}]
            return {"role": "assistant", "content": "hello"}

    request = Request(
        id=42,
        method="sampling/createMessage",
        params={"messages": [{"role": "user", "content": "hi"}], "maxTokens": 100},
    )
    resp = await create_message_response(Handler(), request)
    assert resp.id == 42
    assert resp.result == {"role": "assistant", "content": "hello"}


@pytest.mark.asyncio
async def test_create_message_default_max_tokens() -> None:
    captured: dict = {}

    class Handler:
        async def create_message(self, messages, max_tokens):
            captured["max_tokens"] = max_tokens
            return {"content": "ok"}

    request = Request(id=1, method="sampling/createMessage", params={"messages": []})
    await create_message_response(Handler(), request)
    assert captured["max_tokens"] == 512  # 默认值
