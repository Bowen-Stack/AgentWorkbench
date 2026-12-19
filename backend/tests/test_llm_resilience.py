"""真实模型韧性与审批策略回归."""

from __future__ import annotations

import types
from pathlib import Path

import httpx
import pytest
import respx

from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import Orchestrator
from agent_workbench.core.models import (
    EventType,
    LLMResponse,
    Task,
    TaskStatus,
    ToolCall,
    ToolErrorCode,
)
from agent_workbench.core.state import State
from agent_workbench.llm import openai_compat
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider
from agent_workbench.llm.provider import (
    LLMUnavailableError,
    extract_json_object,
    parse_json_tool_calls,
)
from agent_workbench.tools import build_registry, default_registry

BASE = "https://llm.example.test/v1"


def _ok(content=None, tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return httpx.Response(
        200,
        json={
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


@pytest.fixture
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(openai_compat, "asyncio", types.SimpleNamespace(sleep=_no_sleep))


@respx.mock
async def test_rate_limit_retried_then_succeeds(fast_backoff: None) -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[
            httpx.Response(429, json={"error": {"message": "slow down"}}),
            _ok(content="ok"),
        ]
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate([])
    assert response.content == "ok"


@respx.mock
async def test_connection_errors_map_to_llm_unavailable(fast_backoff: None) -> None:
    respx.post(f"{BASE}/chat/completions").mock(side_effect=httpx.ConnectError("down"))
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(LLMUnavailableError):
        await provider.generate([])


@respx.mock
async def test_invalid_native_arguments_become_tool_error(fast_backoff: None) -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=_ok(
            tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{bad"}}
            ]
        )
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate([])
    assert response.tool_calls[0].error_code is ToolErrorCode.INVALID_ARGUMENTS
    assert response.tool_calls[0].arguments == {}


def test_extract_json_object_fences_and_prose() -> None:
    assert extract_json_object('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert extract_json_object('前言 {"a": {"b": 2}} 后记') == '{"a": {"b": 2}}'
    assert (
        extract_json_object('[{"name": "x", "arguments": {}}]')
        == '[{"name": "x", "arguments": {}}]'
    )


def test_json_channel_data_answer_is_not_tool_call() -> None:
    assert parse_json_tool_calls('[{"name": "Alice", "age": 30}]') == []
    assert parse_json_tool_calls('{"name": "Alice", "age": 30}') == []
    calls = parse_json_tool_calls(
        '{"name": "browser.fetch_page", "arguments": {"url": "u"}}',
        frozenset({"browser.fetch_page"}),
    )
    assert calls[0].name == "browser.fetch_page"
    assert (
        parse_json_tool_calls(
            '{"name": "evil", "arguments": {}}', frozenset({"browser.fetch_page"})
        )
        == []
    )


async def test_fenced_verdict_parses(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        provider = MockProvider(
            script=[
                LLMResponse(content="核对完成。", tokens=10),
                LLMResponse(content='```json\n{"approved": true, "comments": ""}\n```', tokens=10),
            ]
        )
        reviewer = Reviewer(
            provider, default_registry(tmp_path), bus, settings, ApprovalGate(bus, 5)
        )
        verdict = await reviewer.review(State(task=Task(title="t", goal="g")), "draft")
        assert verdict.approved is True
    finally:
        await bus.stop()


async def test_approval_timeout_reject_skips_call(tmp_path: Path) -> None:
    settings = Settings(
        artifacts_dir=tmp_path,
        llm_api_key=None,
        sandbox_mode="local",
        approval_timeout_s=0,
        approval_timeout_action="reject",
    )
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        provider = MockProvider(
            script=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(name="sandbox.run_python", arguments={"code": "print(1)"})
                    ],
                    tokens=10,
                ),
                LLMResponse(content="跳过之后继续。", tokens=10),
            ]
        )
        orchestrator = Orchestrator(
            provider, build_registry(settings), bus, settings, ApprovalGate(bus, 0), role="coder"
        )
        state = State(task=Task(title="t", goal="g"))
        await orchestrator.run(state)
        assert state.task.status is TaskStatus.COMPLETED
        failed = [
            e
            for e in bus.history(state.task.id)
            if e.type is EventType.TOOL_FAILED and e.payload.get("error_code") == "timeout"
        ]
        assert len(failed) == 1
    finally:
        await bus.stop()


class _SlowStream:
    """可控流：yield 若干文本后挂起，并记录 close() 是否被调用."""

    def __init__(self, *, hang_after_first: bool = True, fail_after_first: bool = False) -> None:
        self.hang_after_first = hang_after_first
        self.fail_after_first = fail_after_first
        self.closed = False
        self._sent = 0

    def __aiter__(self):  # type: ignore[no-untyped-def]
        return self

    async def __anext__(self):  # type: ignore[no-untyped-def]
        import asyncio  # noqa: PLC0415

        if self._sent == 0:
            self._sent = 1
            delta = types.SimpleNamespace(content="x", tool_calls=None)
            return types.SimpleNamespace(
                usage=None, choices=[types.SimpleNamespace(delta=delta)]
            )
        if self.fail_after_first:
            raise RuntimeError("stream broke")
        await asyncio.Event().wait()
        raise StopAsyncIteration

    async def close(self) -> None:
        self.closed = True


async def test_openai_total_timeout_maps_to_llm_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio  # noqa: PLC0415

    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE, timeout_s=0.05)

    async def hang(kwargs):  # type: ignore[no-untyped-def]
        await asyncio.Event().wait()

    monkeypatch.setattr(provider, "_create", hang)
    with pytest.raises(LLMUnavailableError, match="timed out"):
        await provider.generate([])


async def test_openai_stream_closes_on_callback_error_and_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio  # noqa: PLC0415

    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    stream = _SlowStream(fail_after_first=True)

    async def return_stream(*args, **kwargs):  # type: ignore[no-untyped-def]
        return stream

    monkeypatch.setattr(provider, "_create_with_stream_fallback", return_stream)
    with pytest.raises(RuntimeError, match="stream broke"):
        await provider.generate_stream([])
    assert stream.closed is True

    hanging = _SlowStream()
    provider._timeout_s = 0.05

    async def return_hanging(*args, **kwargs):  # type: ignore[no-untyped-def]
        return hanging

    monkeypatch.setattr(provider, "_create_with_stream_fallback", return_hanging)
    with pytest.raises(LLMUnavailableError, match="timed out"):
        await provider.generate_stream([])
    assert hanging.closed is True

    cancelled_stream = _SlowStream()
    provider._timeout_s = 30.0

    async def return_cancelled(*args, **kwargs):  # type: ignore[no-untyped-def]
        return cancelled_stream

    monkeypatch.setattr(provider, "_create_with_stream_fallback", return_cancelled)
    task = asyncio.create_task(provider.generate_stream([]))
    for _ in range(100):
        if cancelled_stream._sent:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled_stream.closed is True


async def test_anthropic_total_timeout_and_stream_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio  # noqa: PLC0415

    from agent_workbench.llm.anthropic import AnthropicProvider  # noqa: PLC0415

    provider = AnthropicProvider(api_key="k", model="m", base_url=BASE, timeout_s=0.05)

    async def hang(payload):  # type: ignore[no-untyped-def]
        await asyncio.Event().wait()

    monkeypatch.setattr(provider, "_post", hang)
    with pytest.raises(LLMUnavailableError, match="timed out"):
        await provider.generate([])

    closed = asyncio.Event()

    async def slow_events(payload):  # type: ignore[no-untyped-def]
        try:
            yield {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "a"},
            }
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(provider, "_iter_stream_events", slow_events)
    with pytest.raises(LLMUnavailableError, match="timed out"):
        await provider.generate_stream([])
    assert closed.is_set()
