"""OpenAI 兼容 Provider（openai 1.x API，§5.3）.

双通道（§5.2.6）：native tool_calls / json 文本解析，由 protocol 参数切换。
"""

from __future__ import annotations

import json
from typing import Any, Literal

from openai import AsyncOpenAI

from app.core.models import LLMResponse, Message, ToolCall
from app.llm.provider import LLMProvider, parse_json_tool_calls
from app.observability.tracing import span

_JSON_CHANNEL_PROMPT = (
    "你可以调用工具。需要调用时，只输出一个 JSON 对象（不要其他文字）："
    '{"name": "<tool_name>", "arguments": {...}}。'
    "不需要调用工具时，直接输出给用户的最终回答。可用工具：\n"
)


def _to_sdk_messages(messages: list[Message]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        item: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.tool_calls:
            item["content"] = message.content or None
            item["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in message.tool_calls
            ]
        if message.tool_call_id:
            item["tool_call_id"] = message.tool_call_id
        result.append(item)
    return result


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        protocol: Literal["native", "json"] = "native",
    ) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self._model = model
        self._protocol = protocol

    async def aclose(self) -> None:
        await self._client.close()

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        sdk_messages = _to_sdk_messages(messages)
        kwargs: dict[str, Any] = {"model": self._model, "messages": sdk_messages}
        if tools and self._protocol == "native":
            kwargs["tools"] = tools
        elif tools and self._protocol == "json":
            schema_text = json.dumps(tools, ensure_ascii=False)
            sdk_messages.insert(
                0, {"role": "system", "content": _JSON_CHANNEL_PROMPT + schema_text}
            )

        with span("llm.generate", model=self._model, protocol=self._protocol):
            completion = await self._client.chat.completions.create(**kwargs)
        choice = completion.choices[0].message
        tokens = completion.usage.total_tokens if completion.usage else 0

        tool_calls: list[ToolCall] = []
        if self._protocol == "native" and choice.tool_calls:
            tool_calls = [
                ToolCall(
                    id=call.id,
                    name=call.function.name,
                    arguments=json.loads(call.function.arguments or "{}"),
                )
                for call in choice.tool_calls
            ]
        elif self._protocol == "json" and choice.content:
            try:
                tool_calls = parse_json_tool_calls(choice.content)
            except (json.JSONDecodeError, KeyError, TypeError):
                tool_calls = []

        return LLMResponse(content=choice.content, tool_calls=tool_calls, tokens=tokens)
