"""OpenAI 兼容 Provider（openai 1.x API，§5.3）.

双通道（§5.2.6）：native tool_calls / json 文本解析，由 protocol 参数切换。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

import openai
from openai import AsyncOpenAI

from agent_workbench.core.models import LLMResponse, Message, ToolCall, ToolErrorCode
from agent_workbench.llm.provider import LLMProvider, LLMUnavailableError, parse_json_tool_calls
from agent_workbench.observability.tracing import span

_MAX_ATTEMPTS = 3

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
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=2)
        self._model = model
        self._protocol = protocol

    async def aclose(self) -> None:
        await self._client.close()

    async def _create(self, kwargs: dict[str, Any]) -> Any:
        delay = 1.0
        for attempt in range(_MAX_ATTEMPTS):
            try:
                return await self._client.chat.completions.create(**kwargs)
            except (
                openai.APIConnectionError,
                openai.APITimeoutError,
                openai.RateLimitError,
            ) as exc:
                if attempt == _MAX_ATTEMPTS - 1:
                    raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc
                await asyncio.sleep(delay)
                delay *= 2
        raise LLMUnavailableError("unreachable")

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        sdk_messages = _to_sdk_messages(messages)
        kwargs: dict[str, Any] = {"model": self._model, "messages": sdk_messages}
        # 端点要求工具名匹配 ^[a-zA-Z0-9_-]+$：内部点号名 ↔ 线上 underscores 名双向映射
        wire_to_internal: dict[str, str] = {}
        wired_tools: list[dict[str, Any]] = []
        for tool in tools or []:
            function = tool["function"]
            wire = function["name"].replace(".", "_")
            wire_to_internal[wire] = function["name"]
            wired_tools.append({**tool, "function": {**function, "name": wire}})
        if wired_tools and self._protocol == "native":
            kwargs["tools"] = wired_tools
        elif wired_tools and self._protocol == "json":
            schema_text = json.dumps(wired_tools, ensure_ascii=False)
            sdk_messages.insert(
                0, {"role": "system", "content": _JSON_CHANNEL_PROMPT + schema_text}
            )

        with span("llm.generate", model=self._model, protocol=self._protocol):
            completion = await self._create(kwargs)
        choice = completion.choices[0].message
        tokens = completion.usage.total_tokens if completion.usage else 0

        tool_calls: list[ToolCall] = []
        if self._protocol == "native" and choice.tool_calls:
            for call in choice.tool_calls:
                try:
                    arguments = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError as exc:
                    tool_calls.append(
                        ToolCall(
                            id=call.id,
                            name=wire_to_internal.get(call.function.name, call.function.name),
                            arguments={},
                            error=f"invalid arguments: {exc}",
                            error_code=ToolErrorCode.INVALID_ARGUMENTS,
                        )
                    )
                    continue
                tool_calls.append(
                    ToolCall(
                        id=call.id,
                        name=wire_to_internal.get(call.function.name, call.function.name),
                        arguments=arguments,
                    )
                )
        elif self._protocol == "json" and choice.content:
            try:
                tool_calls = parse_json_tool_calls(choice.content, frozenset(wire_to_internal))
            except (json.JSONDecodeError, KeyError, TypeError):
                tool_calls = []
            for call in tool_calls:
                call.name = wire_to_internal.get(call.name, call.name)

        return LLMResponse(content=choice.content, tool_calls=tool_calls, tokens=tokens)
