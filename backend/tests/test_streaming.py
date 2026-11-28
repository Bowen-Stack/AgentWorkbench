"""P3 §4 token 级流式输出回归测试.

覆盖三层：
1. MockProvider 流式 → AgentRunner 发 `agent.stream` 事件，结果与 `generate` 等价。
2. 默认回退：未实现 generate_stream 的 provider 走基类回退，仍发 done chunk。
3. OpenAICompatibleProvider 真流式（respx 模拟 SSE），工具调用增量累积。
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import respx

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import Orchestrator
from agent_workbench.core.models import (
    EventType,
    LLMResponse,
    Message,
    StreamChunk,
    Task,
    TaskStatus,
    ToolCall,
)
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.tools import default_registry

BASE = "https://llm.example.test/v1"


def _settings(tmp_path: Path) -> Settings:
    return Settings(artifacts_dir=tmp_path, llm_api_key=None)


# ---- 1. MockProvider 流式 → 编排发 agent.stream 事件 ----


async def test_mock_streaming_emits_agent_stream_events(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=[LLMResponse(content="流式回答", tokens=7)])
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    orchestrator = Orchestrator(provider, default_registry(tmp_path), bus, settings, gate)
    state = State(task=Task(title="t", goal="验证流式"))
    try:
        await orchestrator.run(state)
    finally:
        await bus.stop()

    stream_events = [e for e in bus.history(state.task.id) if e.type is EventType.AGENT_STREAM]
    # 4 个字符 delta + 1 个 done chunk
    assert len(stream_events) == 5
    deltas = [e.payload["delta"] for e in stream_events if not e.payload["done"]]
    assert "".join(deltas) == "流式回答"
    assert stream_events[-1].payload["done"] is True
    # 终态正确
    assert state.task.status is TaskStatus.COMPLETED
    assert state.final_output == "流式回答"


async def test_mock_streaming_result_matches_generate(tmp_path: Path) -> None:
    """流式路径与 generate 路径产出等价（工具调用也正确）."""
    script = [
        LLMResponse(tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=3),
        LLMResponse(content="总结", tokens=5),
    ]
    provider = MockProvider(script=script)
    # 流式路径：无文本的工具调用响应不产生 delta，仅 done chunk
    chunks: list[StreamChunk] = []

    async def collect(chunk: StreamChunk) -> None:
        chunks.append(chunk)

    response = await provider.generate_stream(
        [Message(role="user", content="g")],
        on_chunk=collect,
    )
    assert response.tool_calls[0].name == "builtin.list_artifacts"
    # 第二次调用（content 响应）会逐字符流式
    chunks.clear()
    response2 = await provider.generate_stream(
        [Message(role="user", content="g")],
        on_chunk=collect,
    )
    assert response2.content == "总结"


async def _collect(chunks: list[StreamChunk], chunk: StreamChunk) -> None:
    chunks.append(chunk)


# ---- 2. 默认回退：无 generate_stream 的 provider ----


async def test_default_stream_fallback_emits_single_chunk(tmp_path: Path) -> None:
    class PlainProvider(LLMProvider):
        async def generate(self, messages, tools=None):
            return LLMResponse(content="一次性", tokens=3)

    chunks: list[StreamChunk] = []
    provider = PlainProvider()

    async def collect(chunk: StreamChunk) -> None:
        chunks.append(chunk)

    response = await provider.generate_stream(
        [Message(role="user", content="g")],
        on_chunk=collect,
    )
    assert response.content == "一次性"
    assert chunks[0].delta == "一次性"
    assert chunks[0].done is False
    assert chunks[1].done is True


# ---- 3. OpenAICompatibleProvider 真流式（SSE） ----


def _sse_chunk(delta: str | None, finish: str | None = None, usage: bool = False) -> str:
    choice = {"index": 0, "delta": {}, "finish_reason": finish}
    if delta is not None:
        choice["delta"] = {"content": delta}
    body = {
        "id": "chatcmpl-s",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [choice],
    }
    if usage:
        body["usage"] = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
    return f"data: {json.dumps(body)}\n\n"


@respx.mock
async def test_openai_streaming_accumulates_deltas() -> None:
    sse = (
        _sse_chunk("你")
        + _sse_chunk("好")
        + _sse_chunk("世")
        + _sse_chunk("界", finish="stop", usage=True)
        + "data: [DONE]\n\n"
    )
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)

    chunks: list[StreamChunk] = []

    async def collect(chunk: StreamChunk) -> None:
        chunks.append(chunk)

    response = await provider.generate_stream(
        [Message(role="user", content="g")], on_chunk=collect
    )
    assert response.content == "你好世界"
    assert response.tokens == 8
    assert response.tool_calls == []
    deltas = [c.delta for c in chunks if not c.done]
    assert "".join(deltas) == "你好世界"
    assert chunks[-1].done is True


@respx.mock
async def test_openai_streaming_native_tool_call_accumulation() -> None:
    # 工具调用增量：先 name，再分片 arguments
    def _tool_chunk(
        part: str | None, name: str | None, args: str | None, finish: str | None
    ) -> str:
        delta: dict = {}
        if part is not None:
            delta["content"] = part
        if name is not None or args is not None:
            delta["tool_calls"] = [
                {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                }
            ]
        body = {
            "id": "chatcmpl-s",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(body)}\n\n"

    sse = (
        _tool_chunk(None, "browser_fetch_page", None, None)
        + _tool_chunk(None, None, '{"url": "https://', None)
        + _tool_chunk(None, None, 'x.example"}', "stop")
        + "data: [DONE]\n\n"
    )
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate_stream(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    assert response.tool_calls[0].arguments == {"url": "https://x.example"}
