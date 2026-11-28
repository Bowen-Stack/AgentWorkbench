"""Anthropic Messages API Provider（P3 §5）：自研 httpx 适配器，不引 anthropic SDK.

与 OpenAI 兼容端点相比，Anthropic Messages API 有三处结构性差异，本模块逐一适配：

1. **system 独立字段**：OpenAI 的 system 是 messages 里 role=system 的条目，
   Anthropic 是顶层 `system` 字符串。适配器把消息里 role=system 的抽出为顶层字段。
2. **工具调用 = content block**：OpenAI 用独立的 `tool_calls` 数组 + role=tool 的
   工具结果消息；Anthropic 用 assistant 消息里的 `tool_use` block + user 消息里的
   `tool_result` block。适配器双向转换。
3. **工具 schema 字段名**：Anthropic 用 `input_schema`（而非 OpenAI 的 `parameters`）。

用 httpx 而非官方 SDK 的动机：Messages API 是纯 REST + SSE，httpx 完全够用，
自研能讲清「system 独立字段」「tool_use/tool_result 结构」「流式 event 类型」
这些协议底层，符合本项目「自研、懂原理」的定位，且零新增依赖（httpx 已有）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

import httpx

from agent_workbench.core.models import LLMResponse, Message, StreamChunk, ToolCall, ToolErrorCode
from agent_workbench.llm.provider import LLMProvider, LLMUnavailableError
from agent_workbench.observability.tracing import span

_MAX_ATTEMPTS = 3
_MESSAGES_PATH = "/v1/messages"
_HTTP_ERROR_MIN = 400


def _to_anthropic_messages(messages: list[Message]) -> tuple[str, list[dict[str, Any]]]:
    """把内部 Message 列表转为 (system 字符串, anthropic messages 列表).

    - role=system → 顶层 system 字段（拼接）
    - role=assistant 带 tool_calls → `tool_use` content block
    - role=tool → user 消息带 `tool_result` block（按 tool_call_id 关联）
    """
    system_parts: list[str] = []
    result: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            system_parts.append(message.content)
            continue
        if message.role == "assistant" and message.tool_calls:
            blocks: list[dict[str, Any]] = []
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                blocks.append(  # noqa: PERF401 -- 有前置 if 条件，非纯列表推导场景
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                )
            result.append({"role": "assistant", "content": blocks})
            continue
        if message.role == "tool":
            result.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": message.tool_call_id,
                            "content": message.content,
                        }
                    ],
                }
            )
            continue
        result.append({"role": message.role, "content": message.content})
    return "\n".join(system_parts), result


def _to_anthropic_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """OpenAI function-calling schema → Anthropic tool schema（`parameters` → `input_schema`）."""
    result: list[dict[str, Any]] = []
    for tool in tools or []:
        function = tool["function"]
        result.append(
            {
                "name": function["name"].replace(".", "_"),
                "description": function.get("description", ""),
                "input_schema": function.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return result


def _parse_content(content: list[dict[str, Any]], wire_to_internal: dict[str, str]) -> LLMResponse:
    """把 Anthropic 响应的 content block 数组解析为 LLMResponse."""
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in content:
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            name = block.get("name", "")
            try:
                arguments = block.get("input") or {}
            except Exception:  # noqa: BLE001 -- input 字段异常时回退空参，交给校验层
                arguments = {}
            tool_calls.append(
                ToolCall(
                    id=block.get("id", ""),
                    name=wire_to_internal.get(name, name),
                    arguments=arguments,
                )
            )
    return LLMResponse(
        content="".join(text_parts) or None,
        tool_calls=tool_calls,
    )


class AnthropicProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        protocol: Literal["native", "json"] = "native",
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._protocol = protocol
        self._headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    async def aclose(self) -> None:
        return None

    def _wire_map(self, tools: list[dict[str, Any]] | None) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for tool in tools or []:
            function = tool["function"]
            mapping[function["name"].replace(".", "_")] = function["name"]
        return mapping

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        delay = 1.0
        async with httpx.AsyncClient(base_url=self._base_url, timeout=60.0) as client:
            for attempt in range(_MAX_ATTEMPTS):
                try:
                    return await client.post(
                        _MESSAGES_PATH, json=payload, headers=self._headers
                    )
                except (httpx.ConnectError, httpx.TimeoutException, httpx.ReadError) as exc:
                    if attempt == _MAX_ATTEMPTS - 1:
                        raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc
                    await asyncio.sleep(delay)
                    delay *= 2
        raise LLMUnavailableError("unreachable")

    def _build_payload(
        self, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        system, anthropic_messages = _to_anthropic_messages(messages)
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": anthropic_messages,
            "max_tokens": 4096,
        }
        if system:
            payload["system"] = system
        if tools and self._protocol == "native":
            payload["tools"] = _to_anthropic_tools(tools)
        return payload

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools)
        with span("llm.anthropic.generate", model=self._model):
            response = await self._post(payload)
        if response.status_code >= _HTTP_ERROR_MIN:
            raise LLMUnavailableError(f"anthropic {response.status_code}: {response.text[:200]}")
        data = response.json()
        wire_to_internal = self._wire_map(tools)
        result = _parse_content(data.get("content", []), wire_to_internal)
        usage = data.get("usage", {})
        result.tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        return result

    async def generate_stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        on_chunk: Callable[[StreamChunk], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools)
        payload["stream"] = True

        text_parts: list[str] = []
        tool_buf: dict[int, dict[str, Any]] = {}
        tool_order: list[int] = []
        total_tokens = 0

        with span("llm.anthropic.generate_stream", model=self._model):
            async for event in self._iter_stream_events(payload):
                text = self._consume_stream_event(event, tool_buf, tool_order)
                if text:
                    text_parts.append(text)
                    if on_chunk is not None:
                        await on_chunk(StreamChunk(delta=text, tokens=total_tokens))
                total_tokens = self._track_usage(event, total_tokens)

        if on_chunk is not None:
            await on_chunk(StreamChunk(done=True, tokens=total_tokens))

        content = "".join(text_parts) or None
        wire_to_internal = self._wire_map(tools)
        tool_calls: list[ToolCall] = []
        for index in tool_order:
            buf = tool_buf[index]
            name = wire_to_internal.get(buf["name"], buf["name"])
            try:
                arguments = json.loads(buf["input"] or "{}")
            except json.JSONDecodeError as exc:
                tool_calls.append(
                    ToolCall(
                        id=buf["id"],
                        name=name,
                        arguments={},
                        error=f"invalid arguments: {exc}",
                        error_code=ToolErrorCode.INVALID_ARGUMENTS,
                    )
                )
                continue
            tool_calls.append(ToolCall(id=buf["id"], name=name, arguments=arguments))
        return LLMResponse(content=content, tool_calls=tool_calls, tokens=total_tokens)

    async def _iter_stream_events(
        self, payload: dict[str, Any]
    ) -> AsyncIterator[dict[str, Any]]:
        """发起流式请求并逐条产出 SSE JSON 事件（供 generate_stream 消费）."""
        async with (
            httpx.AsyncClient(base_url=self._base_url, timeout=60.0) as client,
            client.stream("POST", _MESSAGES_PATH, json=payload, headers=self._headers) as response,
        ):
            if response.status_code >= _HTTP_ERROR_MIN:
                body = await response.aread()
                raise LLMUnavailableError(
                    f"anthropic {response.status_code}: {body[:200]!r}"
                )
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if not data:
                    continue
                yield json.loads(data)

    def _consume_stream_event(
        self,
        event: dict[str, Any],
        tool_buf: dict[int, dict[str, Any]],
        tool_order: list[int],
    ) -> str:
        """消费一条流式事件，返回本次文本增量（无则空串）."""
        etype = event.get("type")
        if etype == "content_block_start":
            block = event.get("content_block", {})
            if block.get("type") == "tool_use":
                index = block.get("index", len(tool_order))
                tool_buf[index] = {
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "input": "",
                }
                if index not in tool_order:
                    tool_order.append(index)
        elif etype == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta":
                return str(delta.get("text", ""))
            if delta.get("type") == "input_json_delta":
                partial = str(delta.get("partial_json", ""))
                if partial and tool_order:
                    tool_buf[tool_order[-1]]["input"] += partial
        return ""

    def _track_usage(self, event: dict[str, Any], current: int) -> int:
        if event.get("type") == "message_delta":
            usage = event.get("usage", {})
            if usage.get("output_tokens"):
                return current + int(usage["output_tokens"])
        if event.get("type") == "message_start":
            message = event.get("message", {})
            usage = message.get("usage", {})
            return int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))
        return current
