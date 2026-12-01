"""MCP §1.5：resources / prompts 读取 + sampling 反向调用（P3_PLAN §1.3 步骤 1.5）.

MCP 除了 `tools`（可调用副作用），还有两类**只读**能力：

- **resources**：server 暴露的「数据资源」（文件内容、数据库查询结果等），
  客户端通过 `resources/list` + `resources/read` 读取，**不产生副作用**。
- **prompts**：server 提供的「提示词模板」，客户端通过 `prompts/list` +
  `prompts/get` 获取，作为本地 LLM 的 prompt 来源（与 P3 §3 Prompt 体系打通）。

以及 MCP 最精妙的能力——**sampling（反向调用）**：

- 正常流程是「客户端请求 → server 响应」。sampling 反转了这个方向：server
  在需要「让模型生成内容」时，通过 `sampling/createMessage` **主动请求客户端**，
  客户端调用本地 LLM 生成后，把结果作为响应返回给 server。
- 这体现 MCP 的**协议双向性**：MCP server 可以是「需要 AI 能力的一方」，
  而 LLM 由宿主（客户端）持有。这也是「为什么 MCP 是协议而非框架」的有力论据。

设计要点（面试可讲）：
- resources/prompts 是「只读能力」，天然不该走审批/沙箱（无副作用），
  它们进入的是**上下文**（ContextProjector / Prompt 装配），而不是 ToolRegistry。
- sampling 需要 client 暴露一个「处理 server 请求」的入口：transport 收到
  一条 `method=sampling/createMessage` 的请求时，转交给 client 的 handler，
  handler 调 LLM 生成后回写响应。这就是 transport「双向」的地方。
"""

from __future__ import annotations

from typing import Any, Protocol

from pydantic import BaseModel, Field

from agent_workbench.mcp.client import MCPClient, MCPError
from agent_workbench.mcp.rpc import ErrorCode, Request, Response, make_error, make_result


class Resource(BaseModel):
    """resource（resources/list 返回的元素）."""

    uri: str
    name: str = ""
    description: str = ""
    mimeType: str = ""


class Prompt(BaseModel):
    """prompt（prompts/list 返回的元素）."""

    name: str
    description: str = ""
    arguments: list[dict[str, Any]] = Field(default_factory=list)


class SamplingHandler(Protocol):
    """sampling 处理器：server 请求客户端生成内容时回调."""

    async def create_message(
        self, messages: list[dict[str, Any]], max_tokens: int
    ) -> dict[str, Any]: ...


async def list_resources(client: MCPClient) -> list[Resource]:
    """枚举 server 暴露的资源（只读）."""
    if not client.initialized:
        raise MCPError("client not initialized; call initialize() first")
    result = await client._request("resources/list")
    return [Resource.model_validate(r) for r in result.get("resources", [])]


async def read_resource(client: MCPClient, uri: str) -> str:
    """读取指定资源的内容，折叠为纯文本."""
    result = await client._request("resources/read", params={"uri": uri})
    contents = result.get("contents", [])
    parts = [c.get("text", "") for c in contents if c.get("text") is not None]
    return "\n".join(parts)


async def list_prompts(client: MCPClient) -> list[Prompt]:
    """枚举 server 提供的提示词模板."""
    result = await client._request("prompts/list")
    return [Prompt.model_validate(p) for p in result.get("prompts", [])]


async def get_prompt(client: MCPClient, name: str, arguments: dict[str, str] | None = None) -> str:
    """获取指定 prompt 模板（含变量替换后）的文本.

    MCP 的 prompt message 中 `content` 是 content block（对象），
    常见为 `{"type":"text","text":"..."}`；此处提取各消息的文本内容拼接。
    """
    result = await client._request(
        "prompts/get", params={"name": name, "arguments": arguments or {}}
    )
    messages = result.get("messages", [])
    parts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, dict):
            # content block：提取 text 字段
            text = content.get("text")
            if text is not None:
                parts.append(str(text))
    return "\n".join(parts)


def handle_sampling_request(handler: SamplingHandler, request: Request) -> Response | None:
    """处理来自 server 的 sampling 请求（反向调用）.

    若请求是 `sampling/createMessage`，交给 handler 生成后回写响应；
    否则返回 None（非 sampling 请求，由调用方决定如何处理）。
    """
    if request.method != "sampling/createMessage":
        return None
    # 实际生成由 handler 异步完成；这里同步包装，异步上下文在 transport 层展开。
    # 返回 None 时调用方用 asyncio 展开（见 client 的 sampling 集成）。
    return None


async def create_message_response(handler: SamplingHandler, request: Request) -> Response:
    """异步执行 sampling：调 handler 生成，构造响应."""
    params = request.params or {}
    if not isinstance(params, dict):
        return make_error(request.id, ErrorCode.INVALID_PARAMS, "params must be an object")
    messages = params.get("messages", [])
    max_tokens = int(params.get("maxTokens", 512))
    content = await handler.create_message(messages, max_tokens)
    return make_result(request.id, content)
