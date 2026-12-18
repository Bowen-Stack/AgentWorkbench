"""Anthropic Messages API 适配器测试：respx 模拟端点，离线覆盖消息/工具/流式转换."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from agent_workbench.core.models import Message, StreamChunk, ToolCall
from agent_workbench.llm.anthropic import AnthropicProvider
from agent_workbench.llm.provider import LLMUnavailableError

BASE = "https://api.anthropic.test"


def _sse_event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def _collect(chunks: list[StreamChunk], chunk: StreamChunk) -> None:
    chunks.append(chunk)


@respx.mock
async def test_non_stream_text_response() -> None:
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "content": [{"type": "text", "text": "你好，世界"}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )
    )
    provider = AnthropicProvider(api_key="k", model="claude-3", base_url=BASE)
    response = await provider.generate([Message(role="user", content="g")])
    assert response.content == "你好，世界"
    assert response.tool_calls == []
    assert response.tokens == 15

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "claude-3"
    assert body["max_tokens"] == 4096
    assert "system" not in body
    assert body["messages"][0] == {"role": "user", "content": "g"}
    assert route.calls.last.request.headers["x-api-key"] == "k"
    assert route.calls.last.request.headers["anthropic-version"] == "2023-06-01"


@respx.mock
async def test_system_prompt_becomes_top_level_field() -> None:
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "ok"}], "usage": {}},
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    await provider.generate(
        [
            Message(role="system", content="你是助手"),
            Message(role="user", content="g"),
        ]
    )
    body = json.loads(route.calls.last.request.content)
    assert body["system"] == "你是助手"
    assert body["messages"] == [{"role": "user", "content": "g"}]


@respx.mock
async def test_tool_use_parsing_and_wire_name_roundtrip() -> None:
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "我来查"},
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "browser_fetch_page",
                        "input": {"url": "u"},
                    },
                ],
                "usage": {"input_tokens": 3, "output_tokens": 4},
            },
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    assert response.tool_calls[0].arguments == {"url": "u"}
    assert response.tool_calls[0].id == "tu_1"

    body = json.loads(route.calls.last.request.content)
    assert body["tools"][0]["name"] == "browser_fetch_page"
    assert body["tools"][0]["input_schema"] is not None


@respx.mock
async def test_two_round_tool_call_uses_wire_name_in_history() -> None:
    route = respx.post(f"{BASE}/v1/messages").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu_1",
                            "name": "browser_fetch_page",
                            "input": {"url": "u"},
                        }
                    ],
                    "usage": {},
                },
            ),
            httpx.Response(200, json={"content": [], "usage": {}}),
        ]
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    tools = [{"type": "function", "function": {"name": "browser.fetch_page"}}]
    first = await provider.generate([Message(role="user", content="g")], tools=tools)
    await provider.generate(
        [
            Message(role="user", content="g"),
            Message(role="assistant", tool_calls=first.tool_calls),
            Message(role="tool", content="ok", tool_call_id="tu_1"),
        ],
        tools=tools,
    )
    body = json.loads(route.calls.last.request.content)
    assert body["messages"][1]["content"][0]["name"] == "browser_fetch_page"


@respx.mock
async def test_parallel_tool_results_are_merged_into_one_user_turn() -> None:
    """回归：同一 assistant 回合的多个 tool_use 必须合并成一条 user 消息。

    Anthropic Messages API 要求 user/assistant 严格交替；若每个 tool 结果各占一条
    user 消息，多工具并行调用后的下一轮请求会被拒绝（400）。
    """
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "ok"}], "usage": {}},
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    await provider.generate(
        [
            Message(role="user", content="g"),
            Message(
                role="assistant",
                content="",
                tool_calls=[
                    ToolCall(id="c0", name="builtin.list_artifacts", arguments={}),
                    ToolCall(id="c1", name="builtin.read_artifact", arguments={"path": "a.md"}),
                ],
            ),
            Message(role="tool", content="[]", tool_call_id="c0"),
            Message(role="tool", content="body", tool_call_id="c1"),
        ]
    )
    body = json.loads(route.calls.last.request.content)
    messages = body["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"][0]["type"] == "tool_use"
    assert messages[1]["content"][1]["id"] == "c1"
    tool_results = messages[2]["content"]
    assert [block["type"] for block in tool_results] == ["tool_result", "tool_result"]
    assert [block["tool_use_id"] for block in tool_results] == ["c0", "c1"]


async def test_wire_name_collision_is_rejected() -> None:
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(ValueError, match="collide"):
        await provider.generate(
            [Message(role="user", content="g")],
            tools=[
                {"type": "function", "function": {"name": "a.b_c"}},
                {"type": "function", "function": {"name": "a.b.c"}},
            ],
        )


@respx.mock
async def test_assistant_tool_calls_serialized_as_tool_use_blocks() -> None:
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "ok"}], "usage": {}},
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    await provider.generate(
        [
            Message(
                role="assistant",
                content="",
                tool_calls=[ToolCall(id="c0", name="builtin.list_artifacts", arguments={})],
            ),
            Message(role="tool", content="[]", tool_call_id="c0"),
        ]
    )
    body = json.loads(route.calls.last.request.content)
    messages = body["messages"]
    assert messages[0]["role"] == "assistant"
    assert messages[0]["content"][0]["type"] == "tool_use"
    assert messages[0]["content"][0]["id"] == "c0"
    assert messages[1]["role"] == "user"
    assert messages[1]["content"][0]["type"] == "tool_result"
    assert messages[1]["content"][0]["tool_use_id"] == "c0"


@respx.mock
async def test_streaming_emits_delta_chunks_and_done() -> None:
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            content="".join(
                [
                    _sse_event(
                        {
                            "type": "message_start",
                            "message": {"usage": {"input_tokens": 10, "output_tokens": 1}},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_start",
                            "index": 0,
                            "content_block": {"type": "text"},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": "你"},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": "好"},
                        }
                    ),
                    _sse_event({"type": "content_block_stop", "index": 0}),
                    _sse_event(
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "end_turn"},
                            "usage": {"output_tokens": 2},
                        }
                    ),
                    _sse_event({"type": "message_stop"}),
                ]
            ),
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    chunks: list[StreamChunk] = []
    response = await provider.generate_stream(
        [Message(role="user", content="g")],
        on_chunk=lambda c: _collect(chunks, c),
    )
    assert response.content == "你好"
    assert response.tool_calls == []
    # delta 事件应有 2 条 + 1 条 done
    deltas = [c for c in chunks if c.delta]
    done = [c for c in chunks if c.done]
    assert [c.delta for c in deltas] == ["你", "好"]
    assert len(done) == 1


@respx.mock
async def test_streaming_tool_use_accumulates_input() -> None:
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            content="".join(
                [
                    _sse_event({"type": "message_start", "message": {"usage": {}}}),
                    _sse_event(
                        {
                            "type": "content_block_start",
                            "index": 0,
                            "content_block": {
                                "type": "tool_use",
                                "id": "tu_1",
                                "name": "browser_fetch_page",
                            },
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "input_json_delta", "partial_json": '{"url":'},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "input_json_delta", "partial_json": '"u"}'},
                        }
                    ),
                    _sse_event({"type": "content_block_stop", "index": 0}),
                    _sse_event(
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "tool_use"},
                            "usage": {"output_tokens": 1},
                        }
                    ),
                    _sse_event({"type": "message_stop"}),
                ]
            ),
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate_stream(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    assert response.tool_calls[0].arguments == {"url": "u"}


@respx.mock
async def test_http_error_raises_unavailable() -> None:
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(429, json={"error": {"message": "rate limited"}})
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(LLMUnavailableError):
        await provider.generate([Message(role="user", content="g")])


@respx.mock
async def test_stream_error_event_raises_not_truncated() -> None:
    """M8：流中途下发 error 事件必须抛异常，而非返回截断内容当作完成."""
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            content="".join(
                [
                    _sse_event({"type": "message_start", "message": {"usage": {}}}),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": "半截"},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "error",
                            "error": {"type": "overloaded_error", "message": "overloaded"},
                        }
                    ),
                ]
            ),
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(LLMUnavailableError, match="overloaded"):
        await provider.generate_stream([Message(role="user", content="g")])


@respx.mock
async def test_stream_usage_counts_input_plus_cumulative_output() -> None:
    """M4：message_start 给 input 基线，message_delta 的 output 是累计值，不应累加."""
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            content="".join(
                [
                    _sse_event(
                        {
                            "type": "message_start",
                            "message": {"usage": {"input_tokens": 10, "output_tokens": 0}},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": "x"},
                        }
                    ),
                    _sse_event(
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "end_turn"},
                            "usage": {"output_tokens": 25},
                        }
                    ),
                    _sse_event({"type": "message_stop"}),
                ]
            ),
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate_stream([Message(role="user", content="g")])
    # 正确：input 10 + 累计 output 25 = 35；错误实现会 10 + 0 + 25 或累加两次
    assert response.tokens == 35


@respx.mock
async def test_json_protocol_injects_tool_schema_as_system() -> None:
    """M7：json 协议下不下发原生 tools，而是把工具 schema 注入首条 system 消息."""
    route = respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "ok"}], "usage": {}},
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE, protocol="json")
    await provider.generate(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page", "parameters": {}}}],
    )
    body = json.loads(route.calls.last.request.content)
    assert "tools" not in body
    assert "system" in body
    assert "browser_fetch_page" in body["system"]
    assert "可用工具" in body["system"]


@respx.mock
async def test_json_protocol_parses_tool_call_from_text() -> None:
    """M7：json 协议下模型在文本里输出 JSON 工具调用，结束时解析为 ToolCall."""
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": '{"name": "browser_fetch_page", "arguments": {"url": "u"}}',
                    }
                ],
                "usage": {"input_tokens": 3, "output_tokens": 4},
            },
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE, protocol="json")
    response = await provider.generate(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    assert response.tool_calls[0].arguments == {"url": "u"}


@respx.mock
async def test_json_protocol_plain_answer_has_no_tool_calls() -> None:
    """M7：json 协议下模型输出普通文本时，不应误判为工具调用."""
    respx.post(f"{BASE}/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "最终回答"}], "usage": {}},
        )
    )
    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE, protocol="json")
    response = await provider.generate(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls == []
    assert response.content == "最终回答"
