"""LLMProvider 抽象：上层只见协议模型，不见 SDK 类型."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from pydantic import BaseModel

from agent_workbench.core.errors import RetryableTaskError
from agent_workbench.core.models import LLMResponse, Message, StreamChunk, ToolCall

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class LLMUnavailableError(RetryableTaskError):
    """端点连接/超时/限流重试耗尽；编排边界据此落终态."""


def extract_json_object(text: str) -> str:
    """剥代码围栏并截取首个平衡的 { … }（模型常见围栏输出）.

    L5：括号扫描感知字符串字面量与转义，JSON 字符串值里的 ``{``/``}`` 不会
    误判为结构括号；支持双引号字符串内的 ``\\"`` 转义。
    """
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        stripped = stripped.removeprefix("json").strip()
    try:
        json.loads(stripped)
        return stripped
    except json.JSONDecodeError:
        pass
    start = stripped.find("{")
    if start == -1:
        return stripped
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(stripped)):
        char = stripped[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return stripped[start : index + 1]
    return stripped[start:]


def build_wire_name_map(tools: list[dict[str, Any]] | None) -> dict[str, str]:
    """构建 wire→internal 工具名映射，并拒绝不可逆的点号/下划线碰撞."""
    mapping: dict[str, str] = {}
    for tool in tools or []:
        internal = tool["function"]["name"]
        wire = internal.replace(".", "_")
        previous = mapping.get(wire)
        if previous is not None and previous != internal:
            raise ValueError(f"tool names '{previous}' and '{internal}' collide as '{wire}'")
        mapping[wire] = internal
    return mapping


class LLMProvider(ABC):
    @abstractmethod
    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        """单轮生成；tools 为 OpenAI function-calling JSON Schema 列表."""

    async def generate_stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        on_chunk: Callable[[StreamChunk], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        """token 级流式生成，默认回退到一次性 generate.

        默认实现把 `generate` 的结果拆成一个内容 chunk + 一个 done chunk，
        保证任何未实现真流式的 provider 也能被编排层统一按流式路径驱动
        （非流式回退不破坏既有调用方）。
        """
        response = await self.generate(messages, tools)
        if on_chunk is not None:
            await on_chunk(StreamChunk(delta=response.content or "", tokens=response.tokens))
            await on_chunk(StreamChunk(done=True, tokens=response.tokens))
        return response

    async def aclose(self) -> None:  # noqa: B027 -- 可选生命周期钩子，默认 no-op
        """释放客户端资源；lifespan 关闭时调用."""

    async def generate_structured(self, messages: list[Message], schema: type[_ModelT]) -> _ModelT:
        response = await self.generate(messages)
        # M12：剥代码围栏后再解析，模型带 ```json 输出时不崩溃
        return schema.model_validate_json(extract_json_object(response.content or ""))


def parse_json_tool_calls(
    content: str, known_tools: frozenset[str] = frozenset()
) -> list[ToolCall]:
    """json 通道：从模型文本输出解析工具调用（双通道）.

    仅当对象 name 是已注册工具且带 arguments 时才视为工具调用（/P19）；
    其余一律视为最终回答。known_tools 为空时不做注册过滤（离线解析用途）。
    """
    data = json.loads(extract_json_object(content))
    items = data if isinstance(data, list) else [data]
    calls = []
    for item in items:
        if not isinstance(item, dict) or "name" not in item:
            continue
        if "arguments" not in item:
            continue
        if known_tools and item["name"] not in known_tools:
            continue
        calls.append(ToolCall(name=item["name"], arguments=item.get("arguments", {})))
    return calls
