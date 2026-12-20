"""OpenAI 兼容 Provider（openai 1.x API）.

双通道：native tool_calls / json 文本解析，由 protocol 参数切换。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
from asyncio import timeout as _timeout
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import openai
from openai import AsyncOpenAI

from agent_workbench.core.models import LLMResponse, Message, StreamChunk, ToolCall, ToolErrorCode
from agent_workbench.llm.provider import (
    LLMProvider,
    LLMUnavailableError,
    build_wire_name_map,
    parse_json_tool_calls,
)
from agent_workbench.observability.tracing import span

_MAX_ATTEMPTS = 3

_JSON_CHANNEL_PROMPT = (
    "你可以调用工具。需要调用时，只输出一个 JSON 对象（不要其他文字）："
    '{"name": "<tool_name>", "arguments": {...}}。'
    "不需要调用工具时，直接输出给用户的最终回答。可用工具：\n"
)


def _to_sdk_messages(
    messages: list[Message], internal_to_wire: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    name_map = internal_to_wire or {}
    for message in messages:
        item: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.tool_calls:
            item["content"] = message.content or None
            item["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.wire_name
                        or name_map.get(call.name, call.name.replace(".", "_")),
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in message.tool_calls
            ]
        if message.tool_call_id:
            item["tool_call_id"] = message.tool_call_id
        result.append(item)
    return result


def _to_response(  # noqa: PLR0913 -- token usage 字段与协议解析参数一并传入
    choice: Any,
    tokens: int,
    protocol: Literal["native", "json"],
    wire_to_internal: dict[str, str],
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> LLMResponse:
    """把 SDK 单条 choice 转成 LLMResponse（非流式路径，与流式共用工具解析）."""
    tool_calls: list[ToolCall] = []
    if protocol == "native" and choice.tool_calls:
        for call in choice.tool_calls:
            try:
                arguments = json.loads(call.function.arguments or "{}")
                if not isinstance(arguments, dict):
                    raise TypeError("tool arguments must be a JSON object")
            except (json.JSONDecodeError, TypeError) as exc:
                tool_calls.append(
                    ToolCall(
                        id=call.id,
                        name=wire_to_internal.get(call.function.name, call.function.name),
                        wire_name=call.function.name,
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
                    wire_name=call.function.name,
                    arguments=arguments,
                )
            )
    elif protocol == "json" and choice.content:
        try:
            tool_calls = parse_json_tool_calls(choice.content, frozenset(wire_to_internal))
        except (json.JSONDecodeError, KeyError, TypeError):
            tool_calls = []
        for call in tool_calls:
            call.wire_name = call.name
            call.name = wire_to_internal.get(call.name, call.name)
    return LLMResponse(
        content=choice.content,
        tool_calls=tool_calls,
        tokens=tokens,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _tool_calls_from_buf(
    tool_call_buf: dict[int, dict[str, Any]],
    order: list[int],
    wire_to_internal: dict[str, str],
) -> list[ToolCall]:
    """把流式累积的工具调用增量缓冲（按 index）还原为 ToolCall 列表."""
    result: list[ToolCall] = []
    for index in order:
        buf = tool_call_buf[index]
        name = wire_to_internal.get(buf["name"], buf["name"])
        try:
            arguments = json.loads(buf["arguments"] or "{}")
            if not isinstance(arguments, dict):
                raise TypeError("tool arguments must be a JSON object")
        except (json.JSONDecodeError, TypeError) as exc:
            result.append(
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
        result.append(ToolCall(id=buf["id"], name=name, wire_name=buf["name"], arguments=arguments))
    return result


async def _close_stream(stream: Any) -> None:
    """关闭流式响应：兼容 close()/aclose() 同步或异步实现，错误不掩盖主异常."""
    close = getattr(stream, "close", None) or getattr(stream, "aclose", None)
    if close is None:
        return
    with contextlib.suppress(Exception):
        result = close()
        if inspect.isawaitable(result):
            await result


class OpenAICompatibleProvider(LLMProvider):
    def __init__(  # noqa: PLR0913, PLR0917 -- provider 构造参数与配置一一对应
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        protocol: Literal["native", "json"] = "native",
        stream_usage: Literal["auto", "on", "off"] = "auto",
        timeout_s: float = 120.0,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=2)
        self._model = model
        self._protocol = protocol
        self._stream_usage = stream_usage
        self._timeout_s = timeout_s
        self._temperature = temperature
        self._max_tokens = max_tokens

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

    async def _create_with_stream_fallback(self, kwargs: dict[str, Any]) -> Any:
        """发起流式请求；auto 模式下兼容端点拒绝 stream_options 时去掉重试一次."""
        try:
            return await self._create(kwargs)
        except openai.BadRequestError as exc:
            if self._stream_usage != "auto" or "stream_options" not in kwargs:
                raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc
            retry_kwargs = {k: v for k, v in kwargs.items() if k != "stream_options"}
            return await self._create(retry_kwargs)

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        kwargs, wire_to_internal = self._build_kwargs(messages, tools)
        try:
            async with _timeout(self._timeout_s):
                with span("llm.generate", model=self._model, protocol=self._protocol):
                    completion = await self._create(kwargs)
        except TimeoutError as exc:
            raise LLMUnavailableError(f"LLM call timed out after {self._timeout_s}s") from exc
        choice = completion.choices[0].message
        usage = completion.usage
        tokens = usage.total_tokens if usage else 0
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
        return _to_response(
            choice,
            tokens,
            self._protocol,
            wire_to_internal,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def generate_stream(  # noqa: PLR0912, PLR0915 -- explicit streaming state machine
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        on_chunk: Callable[[StreamChunk], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        """token 级流式生成：走 `stream=True`，逐 chunk 回调 on_chunk.

        - 内容增量（delta）即时回调，累计拼接为完整文本。
        - 工具调用增量（native 协议）按 index 累积；json 协议无增量，流结束后统一解析。
        - 末段（含 usage 的 done chunk）回调一次，供编排层发终态流事件。
        """
        kwargs, wire_to_internal = self._build_kwargs(messages, tools)
        kwargs["stream"] = True
        # H2：OpenAI 官方端点流式默认不下发 usage，必须显式请求 include_usage，
        # 否则 total_tokens 恒 0、budget_tokens 门禁失效。auto 模式兼容老端点。
        if self._stream_usage != "off":
            kwargs["stream_options"] = {"include_usage": True}

        content_parts: list[str] = []
        tool_call_buf: dict[int, dict[str, Any]] = {}
        tool_call_order: list[int] = []
        total_tokens = 0
        input_tokens = 0
        output_tokens = 0

        try:
            async with _timeout(self._timeout_s):
                with span("llm.generate_stream", model=self._model, protocol=self._protocol):
                    stream = await self._create_with_stream_fallback(kwargs)
                    try:
                        async for chunk in stream:
                            if chunk.usage is not None and chunk.usage.total_tokens:
                                total_tokens = chunk.usage.total_tokens
                                input_tokens = int(getattr(chunk.usage, "prompt_tokens", 0) or 0)
                                output_tokens = int(
                                    getattr(chunk.usage, "completion_tokens", 0) or 0
                                )
                            if not chunk.choices:
                                continue
                            delta = chunk.choices[0].delta
                            text = getattr(delta, "content", None) or ""
                            if text:
                                content_parts.append(text)
                                if on_chunk is not None:
                                    await on_chunk(StreamChunk(delta=text, tokens=total_tokens))
                            for call in getattr(delta, "tool_calls", None) or []:
                                index = call.index
                                if index not in tool_call_buf:
                                    tool_call_buf[index] = {
                                        "id": call.id or "",
                                        "name": "",
                                        "arguments": "",
                                    }
                                    tool_call_order.append(index)
                                if call.id:
                                    tool_call_buf[index]["id"] = call.id
                                if getattr(call.function, "name", None):
                                    tool_call_buf[index]["name"] = call.function.name
                                if getattr(call.function, "arguments", None):
                                    tool_call_buf[index]["arguments"] += call.function.arguments
                    finally:
                        await _close_stream(stream)

                if on_chunk is not None:
                    await on_chunk(StreamChunk(done=True, tokens=total_tokens))
        except TimeoutError as exc:
            raise LLMUnavailableError(f"LLM call timed out after {self._timeout_s}s") from exc

        content = "".join(content_parts) or None
        tool_calls = _tool_calls_from_buf(tool_call_buf, tool_call_order, wire_to_internal)
        if self._protocol == "json" and content:
            try:
                tool_calls = parse_json_tool_calls(content, frozenset(wire_to_internal))
            except (json.JSONDecodeError, KeyError, TypeError):
                tool_calls = []
            for call in tool_calls:
                call.name = wire_to_internal.get(call.name, call.name)
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            tokens=total_tokens,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _build_kwargs(
        self, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """构造 create 参数；返回 (kwargs, wire→internal 工具名映射)."""
        wire_to_internal = build_wire_name_map(tools)
        internal_to_wire = {internal: wire for wire, internal in wire_to_internal.items()}
        sdk_messages = _to_sdk_messages(messages, internal_to_wire)
        kwargs: dict[str, Any] = {"model": self._model, "messages": sdk_messages}
        if self._temperature is not None:
            kwargs["temperature"] = self._temperature
        if self._max_tokens is not None:
            kwargs["max_tokens"] = self._max_tokens
        wired_tools: list[dict[str, Any]] = []
        for tool in tools or []:
            function = tool["function"]
            wire = function["name"].replace(".", "_")
            wired_tools.append({**tool, "function": {**function, "name": wire}})
        if wired_tools and self._protocol == "native":
            kwargs["tools"] = wired_tools
        elif wired_tools and self._protocol == "json":
            schema_text = json.dumps(wired_tools, ensure_ascii=False)
            sdk_messages.insert(
                0, {"role": "system", "content": _JSON_CHANNEL_PROMPT + schema_text}
            )
        return kwargs, wire_to_internal
