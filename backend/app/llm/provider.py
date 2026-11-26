"""LLMProvider 抽象（§5.3）：上层只见协议模型，不见 SDK 类型."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from app.core.models import LLMResponse, Message, ToolCall


class LLMProvider(ABC):
    @abstractmethod
    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        """单轮生成；tools 为 OpenAI function-calling JSON Schema 列表."""

    async def aclose(self) -> None:  # noqa: B027 -- 可选生命周期钩子，默认 no-op
        """释放客户端资源（ARCH-08）；lifespan 关闭时调用."""

    async def generate_structured(
        self, messages: list[Message], schema: type[BaseModel]
    ) -> BaseModel:
        response = await self.generate(messages)
        return schema.model_validate_json(response.content or "")


def parse_json_tool_calls(content: str) -> list[ToolCall]:
    """json 通道：从模型文本输出解析工具调用（§5.2.6 双通道）."""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.removeprefix("json")
    data = json.loads(text)
    items = data if isinstance(data, list) else [data]
    return [ToolCall(name=item["name"], arguments=item.get("arguments", {})) for item in items]
