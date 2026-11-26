"""LLMProvider 抽象（§5.3）：上层只见协议模型，不见 SDK 类型."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from app.core.models import Message, ToolCall


class LLMResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = []
    tokens: int = 0


class LLMProvider(ABC):
    @abstractmethod
    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        """单轮生成；tools 为 OpenAI function-calling JSON Schema 列表."""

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
    calls = []
    for item in items:
        calls.append(ToolCall(name=item["name"], arguments=item.get("arguments", {})))
    return calls
