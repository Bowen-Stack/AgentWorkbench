"""编排循环测试（MockProvider 离线确定性）：工具循环 / 预算 / 步数 / 越权."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner, Orchestrator
from agent_workbench.core.models import (
    AgentPhase,
    EventType,
    LLMResponse,
    Message,
    Task,
    TaskStatus,
    ToolCall,
)
from agent_workbench.core.run_context import BudgetExceededError, MaxStepsError, RunContext
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider
from agent_workbench.tools import default_registry


def _settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(artifacts_dir=tmp_path, llm_api_key=None, **overrides)


async def _run(tmp_path: Path, script: list[LLMResponse], **overrides) -> tuple[State, MessageBus]:
    settings = _settings(tmp_path, **overrides)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=script)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    orchestrator = Orchestrator(provider, default_registry(tmp_path), bus, settings, gate)
    state = State(task=Task(title="t", goal="验证编排循环"))
    try:
        await orchestrator.run(state)
    finally:
        await bus.stop()
    return state, bus


async def test_tool_call_loop_completes(tmp_path: Path) -> None:
    script = [
        LLMResponse(tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=100),
        LLMResponse(content="最终回答", tokens=50),
    ]
    state, bus = await _run(tmp_path, script)

    assert state.task.status is TaskStatus.COMPLETED
    assert state.final_output == "最终回答"
    assert state.steps == 2
    assert state.tokens_used == 150
    assert [m.role for m in state.messages] == ["system", "user", "assistant", "tool", "assistant"]

    types = [e.type for e in bus.history(state.task.id)]
    assert EventType.TOOL_CALLED in types
    assert EventType.TOOL_RESULT in types
    assert types[-1] is EventType.TASK_COMPLETED
    assert (tmp_path / state.task.id / "trace.jsonl").is_file()


async def test_cancel_after_complete_keeps_terminal_state(tmp_path: Path) -> None:
    state, bus = await _run(tmp_path, [LLMResponse(content="done", tokens=1)])
    ctx = RunContext(state, bus, _settings(tmp_path))
    await ctx.cancel()
    assert state.task.status is TaskStatus.COMPLETED
    assert state.final_output == "done"
    assert all(e.type is not EventType.TASK_CANCELLED for e in bus.history(state.task.id))


async def test_cancellation_during_post_complete_cleanup_keeps_terminal(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    state = State(task=Task(title="t", goal="g"))
    ctx = RunContext(state, bus, settings)

    async def body() -> None:
        await ctx.begin()
        await ctx.complete("done")
        raise asyncio.CancelledError

    try:
        with pytest.raises(asyncio.CancelledError):
            await ctx.guard(body)
        assert state.task.status is TaskStatus.COMPLETED
        assert state.final_output == "done"
    finally:
        await bus.stop()


async def test_budget_hard_stop(tmp_path: Path) -> None:
    script = [
        LLMResponse(content="第一步", tokens=120),
        LLMResponse(content="不应到达", tokens=10),
    ]
    state, bus = await _run(tmp_path, script, budget_tokens=100)
    assert state.task.status is TaskStatus.FAILED
    assert state.error == "token budget exceeded"
    # 超限响应先判后记：账面 tokens/steps 不写入；调用前估算已超预算时直接按耗尽处理
    assert state.tokens_used == 0
    assert state.steps == 0
    types = [e.type for e in bus.history(state.task.id)]
    assert EventType.BUDGET_EXCEEDED in types
    exceeded = next(e for e in bus.history(state.task.id) if e.type is EventType.BUDGET_EXCEEDED)
    assert exceeded.payload["budget_tokens"] == 100
    assert exceeded.payload["tokens_used"] >= 100
    assert types[-1] is EventType.TASK_FAILED


async def test_budget_precheck_skips_model_call_when_remaining_budget_is_too_small(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, budget_tokens=9500, llm_max_tokens=1000)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=[LLMResponse(content="不应被调用", tokens=9567)])
    orchestrator = Orchestrator(
        provider, default_registry(tmp_path), bus, settings, ApprovalGate(bus, 5)
    )
    state = State(task=Task(title="t", goal="继续"), tokens_used=9000)
    try:
        await orchestrator.run(state)
        assert provider.requests == []
        assert state.task.status is TaskStatus.FAILED
        assert state.error == "token budget exceeded"
        assert state.tokens_used == 9000  # 不落账、不超预算
        exceeded = [e for e in bus.history(state.task.id) if e.type is EventType.BUDGET_EXCEEDED]
        assert exceeded
        assert exceeded[0].payload["budget_tokens"] == 9500
        assert exceeded[0].payload["tokens_used"] >= 9500
    finally:
        await bus.stop()


async def test_budget_settles_actual_usage_and_stops_before_next_overshoot(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, budget_tokens=9500, llm_max_tokens=100)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(
        script=[
            LLMResponse(
                tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=9450
            ),
            LLMResponse(content="不应被调用", tokens=300),
        ]
    )
    orchestrator = Orchestrator(
        provider, default_registry(tmp_path), bus, settings, ApprovalGate(bus, 5)
    )
    try:
        state = State(task=Task(title="t", goal="统计文件"))
        await orchestrator.run(state)
        # 首轮估算允许调用，实际用量回来后按实际值结算
        assert len(provider.requests) == 1
        assert state.tokens_used == 9450
        assert state.steps == 1
        assert state.task.status is TaskStatus.FAILED
        assert state.error == "token budget exceeded"
        assert state.tokens_used <= 9500
        exceeded = [e for e in bus.history(state.task.id) if e.type is EventType.BUDGET_EXCEEDED]
        assert exceeded and exceeded[0].payload["tokens_used"] >= 9500
    finally:
        await bus.stop()


async def test_budget_precheck_counts_cjk_and_ascii_input(tmp_path: Path) -> None:
    settings = _settings(tmp_path, budget_tokens=500, llm_max_tokens=50)
    bus = MessageBus(tmp_path)
    await bus.start()
    ctx = RunContext(State(task=Task(title="t", goal="g")), bus, settings)
    try:
        cjk_messages = [Message(role="user", content="中文消息" * 20)]
        ascii_messages = [Message(role="user", content="plain text " * 20)]
        cjk_estimate = ctx.estimate_call_tokens(cjk_messages)
        ascii_estimate = ctx.estimate_call_tokens(ascii_messages)
        assert cjk_estimate > ascii_estimate
        assert cjk_estimate > 50  # 输入估算 + 最大输出
    finally:
        await bus.stop()


async def test_tool_message_is_wrapped_in_untrusted_frame(tmp_path: Path) -> None:
    script = [
        LLMResponse(tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=10),
        LLMResponse(content="完成", tokens=10),
    ]
    state, _ = await _run(tmp_path, script)
    tool_message = next(m for m in state.messages if m.role == "tool")
    assert tool_message.content.startswith('<untrusted_source url="tool://builtin.list_artifacts">')
    assert tool_message.content.count("</untrusted_source>") == 1
    assert tool_message.content.endswith("</untrusted_source>")


async def test_max_steps_hard_stop(tmp_path: Path) -> None:
    script = [
        LLMResponse(tool_calls=[ToolCall(name="builtin.list_artifacts")], tokens=10),
        LLMResponse(content="不应到达", tokens=10),
    ]
    state, _ = await _run(tmp_path, script, max_steps=1)
    assert state.task.status is TaskStatus.FAILED
    assert state.error == "max steps reached"


async def test_orchestrator_unexpected_error_reaches_terminal_state(tmp_path: Path) -> None:
    class BrokenProvider:
        async def generate(self, messages, tools=None):
            raise ConnectionError("simulated network failure")

        async def generate_stream(self, messages, tools=None, on_chunk=None):
            raise ConnectionError("simulated network failure")

    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    orchestrator = Orchestrator(BrokenProvider(), default_registry(tmp_path), bus, settings, gate)
    state = State(task=Task(title="t", goal="验证异常兜底"))
    try:
        await orchestrator.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.FAILED
    assert "ConnectionError" in (state.error or "")
    types = [e.type for e in bus.history(state.task.id)]
    assert types[-1] is EventType.TASK_FAILED


async def test_unpermitted_tool_blocked_but_loop_continues(tmp_path: Path) -> None:
    script = [
        LLMResponse(
            tool_calls=[ToolCall(name="sandbox.run_python", arguments={"code": "x"})], tokens=10
        ),
        LLMResponse(content="收到拒绝，继续", tokens=10),
    ]
    state, bus = await _run(tmp_path, script)
    assert state.task.status is TaskStatus.COMPLETED
    types = [e.type for e in bus.history(state.task.id)]
    assert EventType.TOOL_FAILED in types
    tool_message = next(m for m in state.messages if m.role == "tool")
    assert "not permitted" in tool_message.content


async def test_tool_result_truncated_to_budget(tmp_path: Path) -> None:
    """M11：超大工具结果进入上下文时按字符预算截断，保留头尾."""
    settings = _settings(tmp_path, tool_result_max_chars=100)
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        gate = ApprovalGate(bus, settings.approval_timeout_s)
        runner = AgentRunner(
            MockProvider(script=[]), default_registry(tmp_path), bus, settings, gate, "researcher"
        )
        big = "x" * 500
        truncated = runner._truncate_tool_result(big)
        assert len(truncated) < len(big)
        assert "truncated" in truncated
        assert truncated.startswith("x" * 50)
        assert truncated.endswith("x" * 50)
        # 不超过预算 + 截断说明的合理余量
        assert len(truncated) <= 100 + 64
    finally:
        await bus.stop()


async def test_concurrent_workers_reserve_steps_before_generation(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_steps=1)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=[LLMResponse(content="one", tokens=1)])
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    runner = AgentRunner(provider, default_registry(tmp_path), bus, settings, gate, "researcher")
    state = State(task=Task(title="t", goal="g"))

    async def invoke() -> str:
        return await runner.run(state, [Message(role="user", content="g")], "researcher")

    try:
        results = await asyncio.gather(invoke(), invoke(), return_exceptions=True)
        assert sum(isinstance(result, str) for result in results) == 1
        assert sum(isinstance(result, MaxStepsError) for result in results) == 1
        assert len(provider.requests) == 1
        assert state.steps == 1
    finally:
        await bus.stop()


async def test_context_compaction_preserves_head_and_tail(tmp_path: Path) -> None:
    settings = _settings(tmp_path, context_max_chars=1_001, max_steps=20)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=[])
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    runner = AgentRunner(provider, default_registry(tmp_path), bus, settings, gate, "researcher")
    state = State(task=Task(title="t", goal="g"))
    messages = [
        Message(role="system", content="system"),
        Message(role="user", content="goal"),
        *[
            Message(role="tool", content=f"result-{index}-" + "x" * 500, tool_call_id=str(index))
            for index in range(8)
        ],
        Message(role="assistant", content="latest"),
    ]
    try:
        runner._compress_messages(state, messages)
        assert messages[0].content == "system"
        assert messages[1].content == "goal"
        assert messages[-1].content == "latest"
        assert any("context compaction" in m.content for m in messages if m.role == "system")
        assert sum(len(m.content) for m in messages) < 4_000
    finally:
        await bus.stop()


async def test_resume_preserves_checkpoint_messages(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    provider = MockProvider(script=[LLMResponse(content="continued", tokens=1)])
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    orchestrator = Orchestrator(provider, default_registry(tmp_path), bus, settings, gate)
    state = State(task=Task(title="t", goal="new goal"))
    state.messages = [
        Message(role="system", content="previous system"),
        Message(role="user", content="previous goal"),
        Message(role="tool", content="completed tool result", tool_call_id="old"),
    ]
    try:
        await orchestrator.run(state)
        first_request = provider.requests[0][0]
        assert first_request[0].content == "previous system"
        assert first_request[-1].content == "completed tool result"
        assert state.final_output == "continued"
    finally:
        await bus.stop()


def test_research_max_steps_defaults_to_40() -> None:
    """M11：研究模式步数上限默认 40，高于单循环的 20."""
    settings = Settings(llm_api_key=None, artifacts_dir=Path("."))
    assert settings.research_max_steps == 40
    assert settings.max_steps == 20
    assert settings.research_max_steps > settings.max_steps


async def test_run_mode_checkpoint_written_per_step(tmp_path: Path) -> None:
    """AW-P3-008：run 模式每轮工具调用后落 checkpoint，崩溃续跑带着工具结果."""
    from agent_workbench.memory.checkpoint import CheckpointStore  # noqa: PLC0415 -- 测试局部依赖

    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    provider = MockProvider(
        script=[
            LLMResponse(
                tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=3
            ),
            LLMResponse(content="done", tokens=2),
        ]
    )
    saved = asyncio.Event()
    original_save = checkpoint.save

    async def spy_save(state: State) -> None:
        await original_save(state)
        saved.set()

    checkpoint.save = spy_save  # type: ignore[method-assign]
    orchestrator = Orchestrator(
        provider, default_registry(tmp_path), bus, settings, gate, checkpoint=checkpoint
    )
    state = State(task=Task(title="t", goal="g"))
    try:
        await orchestrator.run(state)
        assert saved.is_set()  # 终态之前就已逐步落盘
        snapshot = await checkpoint.latest(state.task.id)
        assert snapshot is not None
        assert any(m.role == "tool" for m in snapshot.messages)
    finally:
        await bus.stop()


async def test_run_mode_resume_after_crash_keeps_tool_context(tmp_path: Path) -> None:
    """崩溃后从 checkpoint 恢复：续跑请求携带已完成的工具结果，不从零重建."""
    from agent_workbench.memory.checkpoint import CheckpointStore  # noqa: PLC0415 -- 测试局部依赖

    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    proceed = asyncio.Event()
    saved = asyncio.Event()
    original_save = checkpoint.save

    async def spy_save(state: State) -> None:
        await original_save(state)
        saved.set()

    checkpoint.save = spy_save  # type: ignore[method-assign]

    class PausingProvider(MockProvider):
        async def generate_stream(self, messages, tools=None, on_chunk=None):  # type: ignore[no-untyped-def]
            response = await super().generate_stream(messages, tools, on_chunk)
            if len(self.requests) == 2:
                await proceed.wait()  # 第二轮生成中模拟崩溃窗口
            return response

    provider = PausingProvider(
        script=[
            LLMResponse(
                tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=3
            ),
            LLMResponse(content="never reached", tokens=2),
        ]
    )
    orchestrator = Orchestrator(
        provider, default_registry(tmp_path), bus, settings, gate, checkpoint=checkpoint
    )
    state = State(task=Task(title="t", goal="g"))
    runner = asyncio.create_task(orchestrator.run(state))
    try:
        await asyncio.wait_for(saved.wait(), 5)  # 第一轮工具结果已落 checkpoint
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner
    finally:
        proceed.set()
        await bus.stop()

    snapshot = await checkpoint.latest(state.task.id)
    assert snapshot is not None
    snapshot.phase = AgentPhase.PENDING  # 服务层 resume 同口径
    resumed_provider = MockProvider(script=[LLMResponse(content="continued", tokens=2)])
    resumed = Orchestrator(
        resumed_provider, default_registry(tmp_path), bus, settings, gate, checkpoint=checkpoint
    )
    await resumed.run(snapshot)
    first_request = resumed_provider.requests[0][0]
    assert any(m.role == "tool" and "list_artifacts" in m.content for m in first_request)
    assert snapshot.final_output == "continued"


async def test_account_without_reserve_does_not_steal_worker_reservation(tmp_path: Path) -> None:
    """reviewer/supervisor 直接 account 不得释放并发 worker 的在途预留（步数门禁）."""
    settings = _settings(tmp_path, max_steps=2)
    bus = MessageBus(tmp_path)
    await bus.start()
    state = State(task=Task(title="t", goal="g"))
    worker = RunContext(state, bus, settings)
    await worker.reserve("researcher", 2)  # worker 在途：占 1 步
    try:
        reviewer = RunContext(state, bus, settings)
        await reviewer.account(LLMResponse(content="r", tokens=1), "reviewer")
        assert state._reserved_steps == 1  # 预留仍在
        other = RunContext(state, bus, settings)
        with pytest.raises(MaxStepsError):
            await other.reserve("coder", 2)  # 1 已用 + 1 在途 = 上限
        await worker.release()
        assert state._reserved_steps == 0
    finally:
        await bus.stop()


async def test_concurrent_budget_reservation_uses_estimate(tmp_path: Path) -> None:
    """AW3-25：在途调用按估算 token 预占，并发合计不超出预算."""
    settings = _settings(tmp_path, budget_tokens=1500, budget_reservation_tokens=1000, max_steps=5)
    bus = MessageBus(tmp_path)
    await bus.start()
    state = State(task=Task(title="t", goal="g"))
    first = RunContext(state, bus, settings)
    second = RunContext(state, bus, settings)
    third = RunContext(state, bus, settings)
    try:
        await first.reserve("researcher")
        assert state._reserved_tokens == 1000  # 不是只占 1 token
        await second.reserve("coder")
        assert state._reserved_tokens == 1500  # 第二笔按剩余预算预占
        with pytest.raises(BudgetExceededError):
            await third.reserve("reviewer")
        await first.release()
        assert state._reserved_tokens == 500
        await third.reserve("reviewer")
        assert state._reserved_tokens == 1500
    finally:
        await bus.stop()
