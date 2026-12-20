"""Anthropic Messages API Provider：自研 httpx 适配器，不引 anthropic SDK.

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
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from typing import Any, Literal

import httpx

from agent_workbench.core.models import LLMResponse, Message, StreamChunk, ToolCall, ToolErrorCode
from agent_workbench.llm.provider import (
    LLMProvider,
    LLMUnavailableError,
    build_wire_name_map,
    parse_json_tool_calls,
)
from agent_workbench.observability.tracing import span

_MAX_ATTEMPTS = 3
_MESSAGES_PATH = "/v1/messages"
_HTTP_ERROR_MIN = 400
_RATE_LIMIT_STATUS = 429
_SERVER_ERROR_MIN = 500
_UNAVAILABLE_STATUS = 503

# M7：json 通道提示——Anthropic 配 tool_protocol=json 时不下发原生 tools，
# 而是把工具 schema 作为首条 system 消息，结束时按 JSON 文本解析工具调用。
_JSON_CHANNEL_PROMPT = (
    "你可以调用工具。需要调用时，只输出一个 JSON 对象（不要其他文字）："
    '{"name": "<tool_name>", "arguments": {...}}。'
    "不需要调用工具时，直接输出给用户的最终回答。可用工具：\n"
)


def _to_anthropic_messages(
    messages: list[Message], internal_to_wire: dict[str, str] | None = None
) -> tuple[str, list[dict[str, Any]]]:
    """把内部 Message 列表转为 (system 字符串, anthropic messages 列表).

    - role=system → 顶层 system 字段（拼接）
    - role=assistant 带 tool_calls → `tool_use` content block
    - role=tool → user 消息带 `tool_result` block（按 tool_call_id 关联）
    """
    system_parts: list[str] = []
    result: list[dict[str, Any]] = []

    def _blocks(content: object) -> list[dict[str, Any]]:
        if isinstance(content, list):
            return list(content)
        text = str(content or "")
        return [{"type": "text", "text": text}] if text else []

    def _append(role: str, content: object) -> None:
        """Append a message; Anthropic requires strict user/assistant alternation.

        Parallel tool calls produce several `tool` messages in a row; they must
        be merged into ONE user turn with multiple tool_result blocks.  Adjacent
        same-role text messages are merged too (Anthropic rejects consecutive
        same-role turns).
        """
        if result and result[-1]["role"] == role:
            result[-1]["content"] = [*_blocks(result[-1]["content"]), *_blocks(content)]
            return
        result.append({"role": role, "content": content})

    name_map = internal_to_wire or {}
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
                        "name": call.wire_name
                        or name_map.get(call.name, call.name.replace(".", "_")),
                        "input": call.arguments,
                    }
                )
            _append("assistant", blocks)
            continue
        if message.role == "tool":
            _append(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": message.tool_call_id,
                        "content": message.content,
                    }
                ],
            )
            continue
        _append(message.role, message.content)
    return "\n".join(system_parts), result


def _to_anthropic_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """OpenAI function-calling schema → Anthropic tool schema（`parameters` → `input_schema`）."""
    result: list[dict[str, Any]] = []
    build_wire_name_map(tools)  # 序列化前拒绝碰撞，不能静默覆盖映射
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
                    wire_name=name,
                    arguments=arguments,
                )
            )
    return LLMResponse(
        content="".join(text_parts) or None,
        tool_calls=tool_calls,
    )


class AnthropicProvider(LLMProvider):
    def __init__(  # noqa: PLR0913, PLR0917 -- 构造参数与配置一一对应
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        protocol: Literal["native", "json"] = "native",
        timeout_s: float = 120.0,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._protocol = protocol
        self._timeout_s = timeout_s
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        # M4：复用单个客户端（TLS 会话复用），由 aclose 关闭
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=60.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _wire_map(self, tools: list[dict[str, Any]] | None) -> dict[str, str]:
        return build_wire_name_map(tools)

    async def _retry_delay(self, attempt: int, retry_after: float | None = None) -> None:
        """M4：429/503 优先按 Retry-After，否则指数退避."""
        if retry_after is not None and retry_after > 0:
            await asyncio.sleep(min(retry_after, 60.0))
        else:
            await asyncio.sleep(2**attempt)  # 1s, 2s, 4s

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        for attempt in range(_MAX_ATTEMPTS):
            try:
                response = await self._client.post(
                    _MESSAGES_PATH, json=payload, headers=self._headers
                )
            except httpx.TransportError as exc:
                # 连接类错误（ConnectError/Timeout/ReadError 等）重试
                if attempt == _MAX_ATTEMPTS - 1:
                    raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc
                await self._retry_delay(attempt)
                continue
            if response.status_code in {_RATE_LIMIT_STATUS, _UNAVAILABLE_STATUS} or (
                response.status_code >= _SERVER_ERROR_MIN
            ):
                # M4：限流/服务端错误重试，与 OpenAI SDK 的 max_retries 行为对齐
                if attempt == _MAX_ATTEMPTS - 1:
                    return response
                retry_after = response.headers.get("Retry-After")
                await self._retry_delay(
                    attempt,
                    float(retry_after) if retry_after and retry_after.isdigit() else None,
                )
                continue
            return response
        raise LLMUnavailableError("unreachable")

    def _build_payload(
        self, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        wire_to_internal = self._wire_map(tools)
        internal_to_wire = {internal: wire for wire, internal in wire_to_internal.items()}
        system, anthropic_messages = _to_anthropic_messages(messages, internal_to_wire)
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": anthropic_messages,
            "max_tokens": self._max_tokens or 4096,
        }
        if self._temperature is not None:
            payload["temperature"] = self._temperature
        if system:
            payload["system"] = system
        if tools and self._protocol == "native":
            payload["tools"] = _to_anthropic_tools(tools)
        elif tools and self._protocol == "json":
            # M7：json 协议下 Anthropic 原生工具通道不可用，把工具 schema 作为
            # 首条 system 消息下发（与 OpenAI json 通道一致），结束时按 JSON 文本解析。
            schema_text = json.dumps(_to_anthropic_tools(tools), ensure_ascii=False)
            json_system = _JSON_CHANNEL_PROMPT + schema_text
            payload["system"] = json_system if not system else system + "\n\n" + json_system
        return payload

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools)
        try:
            async with asyncio.timeout(self._timeout_s):
                with span("llm.anthropic.generate", model=self._model):
                    response = await self._post(payload)
        except TimeoutError as exc:
            raise LLMUnavailableError(f"LLM call timed out after {self._timeout_s}s") from exc
        if response.status_code >= _HTTP_ERROR_MIN:
            raise LLMUnavailableError(f"anthropic {response.status_code}: {response.text[:200]}")
        data = response.json()
        wire_to_internal = self._wire_map(tools)
        result = _parse_content(data.get("content", []), wire_to_internal)
        # M7：json 协议下模型在文本里输出 JSON 工具调用，用 parse_json_tool_calls 解析
        if self._protocol == "json" and result.content:
            try:
                calls = parse_json_tool_calls(result.content, frozenset(wire_to_internal))
            except (json.JSONDecodeError, KeyError, TypeError):
                calls = []
            for call in calls:
                call.wire_name = call.name
                call.name = wire_to_internal.get(call.name, call.name)
            result.tool_calls = calls
        usage = data.get("usage", {})
        result.input_tokens = int(usage.get("input_tokens", 0) or 0)
        result.output_tokens = int(usage.get("output_tokens", 0) or 0)
        result.tokens = result.input_tokens + result.output_tokens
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
        input_tokens = 0

        try:
            async with asyncio.timeout(self._timeout_s):
                with span("llm.anthropic.generate_stream", model=self._model):
                    async with aclosing(self._iter_stream_events(payload)) as events:
                        async for event in events:
                            text = self._consume_stream_event(event, tool_buf, tool_order)
                            if text:
                                text_parts.append(text)
                                if on_chunk is not None:
                                    await on_chunk(StreamChunk(delta=text, tokens=total_tokens))
                            input_tokens, total_tokens = self._track_usage(
                                event, input_tokens, total_tokens
                            )
                if on_chunk is not None:
                    await on_chunk(StreamChunk(done=True, tokens=total_tokens))
        except TimeoutError as exc:
            raise LLMUnavailableError(f"LLM call timed out after {self._timeout_s}s") from exc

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
                        wire_name=buf["name"],
                        arguments={},
                        error=f"invalid arguments: {exc}",
                        error_code=ToolErrorCode.INVALID_ARGUMENTS,
                    )
                )
                continue
            tool_calls.append(
                ToolCall(id=buf["id"], name=name, wire_name=buf["name"], arguments=arguments)
            )
        # M7：json 协议下流式输出为纯文本，流结束后统一按 JSON 文本解析工具调用
        if self._protocol == "json" and content:
            try:
                calls = parse_json_tool_calls(content, frozenset(wire_to_internal))
            except (json.JSONDecodeError, KeyError, TypeError):
                calls = []
            for call in calls:
                call.wire_name = call.name
                call.name = wire_to_internal.get(call.name, call.name)
            tool_calls = calls
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            tokens=total_tokens,
            input_tokens=input_tokens,
            output_tokens=max(0, total_tokens - input_tokens),
        )

    async def _iter_stream_events(
        self, payload: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any], None]:
        """发起流式请求并逐条产出 SSE JSON 事件（供 generate_stream 消费）.

        M4：流式只在收到第一个事件之前重试（已有输出后重试会重复输出），
        复用单个客户端做 TLS 会话复用。
        """
        for attempt in range(_MAX_ATTEMPTS):
            response = None
            yielded = False
            try:
                async with self._client.stream(
                    "POST", _MESSAGES_PATH, json=payload, headers=self._headers
                ) as response:
                    if response.status_code >= _HTTP_ERROR_MIN:
                        body = await response.aread()
                        if attempt < _MAX_ATTEMPTS - 1 and (
                            response.status_code == _RATE_LIMIT_STATUS
                            or response.status_code >= _SERVER_ERROR_MIN
                        ):
                            retry_after = response.headers.get("Retry-After")
                            await self._retry_delay(
                                attempt,
                                float(retry_after)
                                if retry_after and retry_after.isdigit()
                                else None,
                            )
                            continue
                        raise LLMUnavailableError(
                            f"anthropic {response.status_code}: {body[:200]!r}"
                        )
                    yielded = False
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[len("data:") :].strip()
                        if not data:
                            continue
                        event = json.loads(data)
                        # M8：服务端中途下发的 error 事件不能被静默丢弃，
                        # 否则截断内容会被当作完整结果。
                        if event.get("type") == "error":
                            err = event.get("error", {})
                            message = err.get("message", "") if isinstance(err, dict) else str(err)
                            raise LLMUnavailableError(f"anthropic stream error: {message}")
                        yielded = True
                        yield event
                    return
            except httpx.TransportError as exc:
                if attempt == _MAX_ATTEMPTS - 1 or yielded:
                    raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc
                await self._retry_delay(attempt)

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

    def _track_usage(
        self, event: dict[str, Any], input_tokens: int, total_tokens: int
    ) -> tuple[int, int]:
        """M4：正确记账——message_start 给 input + 初始 output；message_delta 的
        output_tokens 是累计值，用 input + 累计 output 覆盖，而非累加."""
        if event.get("type") == "message_start":
            message = event.get("message", {})
            usage = message.get("usage", {})
            input_tokens = int(usage.get("input_tokens", 0))
            return input_tokens, input_tokens + int(usage.get("output_tokens", 0))
        if event.get("type") == "message_delta":
            usage = event.get("usage", {})
            output = usage.get("output_tokens")
            if output is not None:
                return input_tokens, input_tokens + int(output)
        return input_tokens, total_tokens
