"""core 边界分支补测：注册表 / 审批 / 总线 writer / 编排短路 / 终态不可变.

这些分支都是故障与竞态路径（重复注册、审批超时后迟到决定、关停哨兵不可丢、
终态幂等），原有测试覆盖主流程但未触发，补测让 core 覆盖率稳定站上 95% 门禁。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate, _PendingApproval
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import _COMPACT_MIN_MESSAGES, AgentRunner
from agent_workbench.core.models import (
    AgentEvent,
    AgentPhase,
    ApprovalRequest,
    EventType,
    Message,
    Plan,
    SubTask,
    Task,
    TaskStatus,
    ToolCall,
    ToolErrorCode,
)
from agent_workbench.core.registry import ToolContext, ToolRegistry
from agent_workbench.core.run_context import BudgetExceededError, RunContext
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.core.tool import Tool
from agent_workbench.llm.mock import MockProvider


class EchoArgs(BaseModel):
    text: str


class EchoTool(Tool):
    name = "edge.echo"
    description = "echo"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})

    async def run(self, text: str) -> str:
        return text


class ContextTool(Tool):
    name = "edge.context"
    description = "needs task context"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})
    context_fields = frozenset({"task_id"})

    async def run(self, text: str, task_id: str) -> str:  # type: ignore[override]
        return f"{task_id}:{text}"


class CancelTool(Tool):
    name = "edge.cancel"
    description = "cancelled tool"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})

    async def run(self, text: str) -> str:
        raise asyncio.CancelledError


class HighRiskTool(Tool):
    name = "edge.high_risk"
    description = "high risk"
    args_model = EchoArgs
    risk = "high"
    allowed_roles = frozenset({"supervisor"})

    async def run(self, text: str) -> str:
        return text


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(artifacts_dir=tmp_path, llm_api_key=None, **overrides)


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(EchoTool())
    return registry


def _state(tmp_path: Path) -> State:
    return State(task=Task(title="t", goal="边界分支"))


# ---- models：Plan 数量 / id 唯一性 ----


def test_plan_rejects_empty_and_duplicate_ids() -> None:
    subtask = SubTask(id="a", kind="code", description="d", assignee="coder")
    with pytest.raises(ValueError, match=r"1\.\.12"):
        Plan(subtasks=[], termination_criterion="done")
    with pytest.raises(ValueError, match="unique"):
        Plan(subtasks=[subtask, subtask.model_copy()], termination_criterion="done")


# ---- registry：重复注册 / 错误短路 / 缺上下文 / 取消 ----


def test_register_duplicate_name_rejected() -> None:
    registry = _registry()
    with pytest.raises(ValueError, match="already registered"):
        registry.register(EchoTool())


async def test_prefilled_error_short_circuits_without_running_tool() -> None:
    registry = ToolRegistry()
    calls: list[str] = []

    class CountingTool(Tool):
        name = "edge.count"
        description = "count"
        args_model = EchoArgs
        allowed_roles = frozenset({"supervisor"})

        async def run(self, text: str) -> str:
            calls.append(text)
            return text

    registry.register(CountingTool())
    call = ToolCall(name="edge.count", arguments={"text": "x"}, error="injected")
    result = await registry.call("supervisor", call)
    assert result is call
    assert calls == []


async def test_context_field_without_context_rejected() -> None:
    registry = ToolRegistry()
    registry.register(ContextTool())
    call = await registry.call("supervisor", ToolCall(name="edge.context", arguments={"text": "x"}))
    assert call.error_code is ToolErrorCode.INVALID_ARGUMENTS
    assert call.error is not None and "requires execution context" in call.error

    ok = await registry.call(
        "supervisor",
        ToolCall(name="edge.context", arguments={"text": "x"}),
        ToolContext(task_id="t1", role="supervisor"),
    )
    assert ok.result == "t1:x"


async def test_cancelled_tool_records_code_and_propagates() -> None:
    registry = ToolRegistry()
    registry.register(CancelTool())
    call = ToolCall(name="edge.cancel", arguments={"text": "x"})
    with pytest.raises(asyncio.CancelledError):
        await registry.call("supervisor", call)
    assert call.error == "cancelled"
    assert call.error_code is ToolErrorCode.CANCELLED


# ---- scheduler：未注册 assignee ----


async def test_scheduler_rejects_unknown_assignee(tmp_path: Path) -> None:
    scheduler = Scheduler({}, concurrency=1)
    state = _state(tmp_path)
    subtasks = [SubTask(id="a", kind="code", description="d", assignee="coder")]
    with pytest.raises(ValueError, match="no worker registered"):
        await scheduler.execute(state, subtasks)


# ---- approval：restore 无 store / 已存在跳过 / 等待空槽 / 迟到决定 / 清理 ----


class FakeApprovalStore:
    def __init__(self, requests: list[ApprovalRequest]) -> None:
        self.requests = requests
        self.deleted: list[str] = []

    async def save_approval(self, request: ApprovalRequest) -> None:
        self.requests.append(request)

    async def delete_approval(self, approval_id: str) -> None:
        self.deleted.append(approval_id)

    async def load_approvals(self) -> list[ApprovalRequest]:
        return list(self.requests)


async def test_restore_without_store_is_noop(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, timeout_s=0.01)
    await gate.restore()
    assert gate.pending_request("t1") is None


async def test_restore_skips_tasks_already_pending(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    request = ApprovalRequest(task_id="t1", tool_call=ToolCall(name="edge.echo", arguments={}))
    store = FakeApprovalStore([request])
    gate = ApprovalGate(bus, timeout_s=30.0, store=store)
    gate._pending[request.id] = _PendingApproval(
        "t1", request, asyncio.get_running_loop().create_future()
    )

    await gate.restore(active_task_ids={"t1"})
    assert gate._pending[request.id].request is request
    assert len(gate._deadlines) == 0  # 已存在的审批未重建 deadline


async def test_wait_pending_without_request_raises(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, timeout_s=0.01)
    gate._pending_events.setdefault("t1", asyncio.Event()).set()
    with pytest.raises(RuntimeError, match="no pending approval"):
        await gate.wait_pending("t1")


async def test_decide_on_done_future_and_expired_deadline(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, timeout_s=30.0)
    request = ApprovalRequest(task_id="t1", tool_call=ToolCall(name="edge.echo"))

    done = asyncio.get_running_loop().create_future()
    done.set_result("approved")
    gate._pending[request.id] = _PendingApproval("t1", request, done)
    assert gate.decide("t1", request.id, True) is False  # future.done() 分支

    pending = asyncio.get_running_loop().create_future()
    gate._pending[request.id] = _PendingApproval("t1", request, pending)
    gate._deadlines[request.id] = 0.0  # 已过期
    assert gate.decide("t1", request.id, True) is False
    assert pending.result() == "timeout"


async def test_cleanup_task_removes_deadline_and_operator(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, timeout_s=30.0)
    request = ApprovalRequest(task_id="t1", tool_call=ToolCall(name="edge.echo"))
    gate._pending[request.id] = _PendingApproval(
        "t1", request, asyncio.get_running_loop().create_future()
    )
    gate._deadlines[request.id] = 999.0
    gate._operators[request.id] = "user"

    gate.cleanup_task("t1")
    assert request.id not in gate._deadlines
    assert request.id not in gate._operators
    assert "t1" not in gate._pending_events


# ---- bus：关停异常 / 哨兵不可丢 / stream 跳过 / 队列满订阅者 ----


async def test_stop_tolerates_writer_termination_error(tmp_path: Path) -> None:
    async def crashing_writer() -> None:
        await asyncio.sleep(0)
        raise RuntimeError("writer crashed")

    bus = MessageBus(tmp_path)
    bus._writer_task = asyncio.create_task(crashing_writer())
    await asyncio.sleep(0)  # 让残余异常在 stop 前发生
    await bus.stop()  # stop 捕获残余异常，不阻塞关停
    assert bus._writer_task is None
    assert bus.writer_alive is False


async def test_stop_sentinel_never_dropped_when_write_queue_full(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path, write_queue_size=1)
    await bus._write_queue.put(None)  # 哨兵占据唯一槽位，writer 未启动
    await bus.publish("t1", EventType.AGENT_STEP)
    assert bus._write_queue.get_nowait() is None  # 哨兵被放回队尾
    assert bus.health()["dropped"] == 1


async def test_writer_skips_stream_events_injected_directly(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    await bus._write_queue.put(
        AgentEvent(task_id="t1", type=EventType.AGENT_STREAM, payload={"delta": "x"})
    )
    await bus.publish("t1", EventType.AGENT_STEP)
    await bus.stop()
    lines = (tmp_path / "t1" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


async def test_counters_for_unknown_task_are_zero(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    assert bus.counters("missing")["events"] == 0


async def test_per_agent_merges_multiple_tasks(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        await bus.publish("t1", EventType.AGENT_STEP, agent="coder")
        await bus.publish("t2", EventType.TOOL_CALLED, agent="coder")
        assert bus.per_agent()["coder"] == {"steps": 1, "tools": 1, "done": 0}
    finally:
        await bus.stop()


async def test_recent_events_are_bounded(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        for _ in range(20):
            await bus.publish("t1", EventType.AGENT_STEP)
        assert len(bus.recent_events()) == 14
    finally:
        await bus.stop()


async def test_trace_failure_retry_succeeds_then_resets_consecutive(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    calls = 0

    def flaky(event: AgentEvent) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("transient")
        task_dir = tmp_path / event.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "trace.jsonl").write_text(event.model_dump_json() + "\n", encoding="utf-8")

    bus._append_trace = flaky  # type: ignore[method-assign]
    try:
        await bus.publish("t1", EventType.AGENT_STEP)
        await bus.stop()
        health = bus.health()
        assert health["retries"] == 1
        assert health["failures"] == 0
        assert health["consecutive_failures"] == 0
    finally:
        await bus.stop()


# ---- loop：错误短路 / 审批拒绝 / 上下文压缩边界 ----


async def test_prefilled_tool_error_short_circuits(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    runner = AgentRunner(MockProvider(script=[]), _registry(), bus, settings, gate, "supervisor")
    state = _state(tmp_path)
    messages = list(state.messages)
    call = ToolCall(name="edge.echo", arguments={}, error="replay injected", id="c1")
    try:
        await runner._execute_tool_call(state, messages, call, "supervisor")
        assert messages[-1].role == "tool"
        assert "replay injected" in messages[-1].content
        assert [e.type for e in bus.history(state.task.id)].count(EventType.TOOL_CALLED) == 1
    finally:
        await bus.stop()


async def test_approval_rejected_short_circuits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    gate = ApprovalGate(bus, settings.approval_timeout_s)

    async def rejected(*args: Any, **kwargs: Any) -> str:
        return "rejected"

    monkeypatch.setattr(gate, "request", rejected)
    registry = ToolRegistry()
    registry.register(HighRiskTool())
    runner = AgentRunner(MockProvider(script=[]), registry, bus, settings, gate, "supervisor")
    state = _state(tmp_path)
    messages = list(state.messages)
    call = ToolCall(name="edge.high_risk", arguments={"text": "x"}, id="c2")
    try:
        await runner._execute_tool_call(state, messages, call, "supervisor")
        assert call.error == "approval rejected"
        assert call.error_code is ToolErrorCode.APPROVAL_REJECTED
        assert not any(e.type is EventType.TOOL_RESULT for e in bus.history(state.task.id))
    finally:
        await bus.stop()


def test_compaction_handles_empty_middle_and_many_excerpts(tmp_path: Path) -> None:
    settings = _settings(tmp_path, context_max_chars=1001)
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    runner = AgentRunner(MockProvider(script=[]), _registry(), bus, settings, gate, "supervisor")
    state = _state(tmp_path)
    state.steps = 100  # AW3-25：步数过半不再单独触发压缩

    short = [
        Message(role="system", content="s"),
        Message(role="user", content="u"),
        Message(role="assistant", content="a"),
        Message(role="tool", content="t"),
        Message(role="assistant", content="a2"),
        Message(role="tool", content="t2"),
        Message(role="tool", content="t3"),
    ]
    assert len(short) >= _COMPACT_MIN_MESSAGES
    runner._COMPACT_TAIL_MESSAGES = 5  # type: ignore[attr-defined]
    runner._compress_messages(state, short)
    assert len(short) == 7  # 总字符未超阈值，即使步数过半也不压缩

    runner._COMPACT_TAIL_MESSAGES = 4  # type: ignore[attr-defined]
    long = [Message(role="system", content="s"), Message(role="user", content="u")]
    long.extend(Message(role="assistant", content=f"m{i}" + "x" * 100) for i in range(20))
    long.extend(Message(role="tool", content=f"tail{i}") for i in range(4))
    runner._compress_messages(state, long)
    summary = next(m.content for m in long if m.role == "system" and "compaction" in m.content)
    assert "earlier messages omitted" in summary


# ---- run_context：reserve 预算投影 / complete 与 fail 的终态幂等 ----


async def test_reserve_budget_projection_publishes_event(tmp_path: Path) -> None:
    settings = _settings(tmp_path, budget_tokens=10, max_steps=5)
    bus = MessageBus(tmp_path)
    await bus.start()
    state = _state(tmp_path)
    state.tokens_used = 10
    ctx = RunContext(state, bus, settings)
    try:
        with pytest.raises(BudgetExceededError):
            await ctx.reserve("supervisor")
        exceeded = [e for e in bus.history(state.task.id) if e.type is EventType.BUDGET_EXCEEDED]
        assert exceeded and exceeded[0].payload["tokens_used"] == 10
        assert ctx._holds_reservation is False
    finally:
        await bus.stop()


async def test_complete_and_fail_are_terminal_idempotent(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()
    state = _state(tmp_path)
    state.task.status = TaskStatus.COMPLETED
    state.final_output = "first"
    ctx = RunContext(state, bus, settings)
    try:
        await ctx.complete("second")
        assert state.final_output == "first"
        await ctx.fail("late failure")
        assert state.error is None
        assert [e.type for e in bus.history(state.task.id)] == []
        assert state.phase is AgentPhase.PENDING
    finally:
        await bus.stop()
