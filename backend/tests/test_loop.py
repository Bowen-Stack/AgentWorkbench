"""编排循环测试（MockProvider 离线确定性）：工具循环 / 预算 / 步数 / 越权."""

from __future__ import annotations

from pathlib import Path

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner, Orchestrator
from agent_workbench.core.models import EventType, LLMResponse, Task, TaskStatus, ToolCall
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


async def test_budget_hard_stop(tmp_path: Path) -> None:
    script = [
        LLMResponse(content="第一步", tokens=120),
        LLMResponse(content="不应到达", tokens=10),
    ]
    state, bus = await _run(tmp_path, script, budget_tokens=100)
    assert state.task.status is TaskStatus.FAILED
    assert state.error == "token budget exceeded"
    # 超限响应先判后记：账面 tokens/steps 不写入，预算事件携带投影用量
    assert state.tokens_used == 0
    assert state.steps == 0
    types = [e.type for e in bus.history(state.task.id)]
    assert EventType.BUDGET_EXCEEDED in types
    exceeded = next(e for e in bus.history(state.task.id) if e.type is EventType.BUDGET_EXCEEDED)
    assert exceeded.payload == {"tokens_used": 120, "budget_tokens": 100}
    assert types[-1] is EventType.TASK_FAILED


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


def test_research_max_steps_defaults_to_40() -> None:
    """M11：研究模式步数上限默认 40，高于单循环的 20."""
    settings = Settings(llm_api_key=None, artifacts_dir=Path("."))
    assert settings.research_max_steps == 40
    assert settings.max_steps == 20
    assert settings.research_max_steps > settings.max_steps
