"""多 Agent 全链路测试（mock 确定性）：规划→派发→汇总→评审→定稿 + checkpoint 续跑."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from app.agents.base import WorkerAgent
from app.agents.coder import Coder
from app.agents.researcher import Researcher
from app.agents.reviewer import Reviewer
from app.agents.supervisor import Supervisor
from app.config import Settings
from app.core.bus import MessageBus
from app.core.models import EventType, Plan, Result, SubTask, Task, TaskStatus
from app.core.scheduler import Scheduler
from app.core.state import State
from app.llm.mock import MockProvider, research_script
from app.llm.provider import LLMResponse
from app.memory.checkpoint import CheckpointStore
from app.security.policy import ApprovalGate
from app.tools import default_registry


async def _stack(tmp_path: Path, provider: MockProvider, **overrides):
    settings = Settings(
        artifacts_dir=tmp_path,
        checkpoint_db=tmp_path / "ck.db",
        llm_api_key=None,
        **overrides,
    )
    bus = MessageBus(tmp_path)
    await bus.start()
    registry = default_registry(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    workers = {
        "researcher": Researcher(provider, registry, bus, settings, gate),
        "coder": Coder(provider, registry, bus, settings, gate),
    }
    checkpoint = CheckpointStore(settings.checkpoint_db)
    supervisor = Supervisor(
        provider,
        registry,
        bus,
        settings,
        gate,
        Scheduler(workers, settings.concurrency),
        Reviewer(provider, registry, bus, settings, gate),
        checkpoint,
    )
    return supervisor, bus, checkpoint


async def test_full_research_chain(tmp_path: Path) -> None:
    provider = MockProvider(by_role=research_script())
    supervisor, bus, checkpoint = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="调研 2026 LLM Agent 框架趋势", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    assert "报告" in (state.final_output or "")
    assert len(state.results) == 2
    researcher_result = next(r for r in state.results if r.agent == "researcher")
    assert researcher_result.citations[0].url == "https://example.com/llm-trends"
    assert len(researcher_result.summary) <= 200

    events = bus.history(state.task.id)
    agents_started = {
        e.agent for e in events if e.type is EventType.AGENT_STARTED
    }
    assert agents_started == {"supervisor", "researcher", "coder", "reviewer"}
    assert events[-1].type is EventType.TASK_COMPLETED

    restored = await checkpoint.latest(state.task.id)
    assert restored is not None
    assert restored.task.status is TaskStatus.COMPLETED
    assert len(restored.results) == 2


async def test_review_revise_loop(tmp_path: Path) -> None:
    script = research_script()
    script["supervisor"].append(LLMResponse(content="# 修订稿（mock）", tokens=100))
    script["reviewer"] = [
        LLMResponse(content="引用缺失，需修订。", tokens=50),
        LLMResponse(content='{"approved": false, "comments": "补充引用"}', tokens=30),
        LLMResponse(content="修订后通过。", tokens=50),
        LLMResponse(content='{"approved": true, "comments": ""}', tokens=30),
    ]
    provider = MockProvider(by_role=script)
    supervisor, bus, _ = await _stack(tmp_path, provider, review_max_rounds=2)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    assert state.final_output == "# 修订稿（mock）"
    reviewer_completions = [
        e
        for e in bus.history(state.task.id)
        if e.type is EventType.AGENT_COMPLETED and e.agent == "reviewer"
    ]
    assert len(reviewer_completions) == 2


async def test_checkpoint_resume_skips_done_subtasks(tmp_path: Path) -> None:
    script = research_script()
    del script["researcher"]
    script["supervisor"] = script["supervisor"][1:]
    provider = MockProvider(by_role=script)
    supervisor, bus, checkpoint = await _stack(tmp_path, provider)

    state = State(task=Task(title="t", goal="g", mode="research"))
    state.plan = Plan(
        subtasks=[
            SubTask(id="s1", kind="research", description="抓取", assignee="researcher"),
            SubTask(id="s2", kind="code", description="分析", assignee="coder"),
        ],
        termination_criterion="完成",
    )
    state.results = [
        Result(subtask_id="s1", agent="researcher", summary="已完成", content="调研全文")
    ]
    await checkpoint.save(state)

    restored = await checkpoint.latest(state.task.id)
    try:
        await supervisor.run(restored, resume=True)
    finally:
        await bus.stop()

    assert restored.task.status is TaskStatus.COMPLETED
    assert len(restored.results) == 2
    roles_called = {
        m[0][0].content.split("]")[0]
        for m in provider.requests
        if m[0] and m[0][0].role == "system"
    }
    assert not any("researcher" in role for role in roles_called)


class _SlowWorker(WorkerAgent):
    role = "researcher"
    active = 0
    max_active = 0

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        _SlowWorker.active += 1
        _SlowWorker.max_active = max(_SlowWorker.max_active, _SlowWorker.active)
        await asyncio.sleep(0.02)
        _SlowWorker.active -= 1
        return Result(subtask_id=subtask.id, agent=self.role, summary="s", content="c")


class _FailingWorker(WorkerAgent):
    role = "researcher"

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        raise RuntimeError("worker crashed")


class _OrphanProbeWorker(WorkerAgent):
    role = "coder"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.finished = False

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        await asyncio.sleep(0.5)
        self.finished = True
        return Result(subtask_id=subtask.id, agent=self.role, summary="s", content="c")


async def test_sibling_workers_cancelled_on_failure(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    provider = MockProvider()
    registry = default_registry(tmp_path)
    orphan = _OrphanProbeWorker(provider, registry, bus, settings, gate)
    scheduler = Scheduler(
        {
            "researcher": _FailingWorker(provider, registry, bus, settings, gate),
            "coder": orphan,
        },
        concurrency=2,
    )
    subtasks = [
        SubTask(id="s1", kind="research", description="d", assignee="researcher"),
        SubTask(id="s2", kind="code", description="d", assignee="coder"),
    ]
    state = State(task=Task(title="t", goal="g"))
    with pytest.raises(RuntimeError, match="worker crashed"):
        await scheduler.execute(state, subtasks)
    assert not orphan.finished
    await asyncio.sleep(0.6)
    assert not orphan.finished


def _plan_json(assignee: str = "researcher") -> str:
    return (
        '{"subtasks": [{"id": "s1", "kind": "research", "description": "d",'
        f' "assignee": "{assignee}"}}], "termination_criterion": "完成"}}'
    )


async def test_plan_validation_retries_then_fails_gracefully(tmp_path: Path) -> None:
    script = research_script()
    script["supervisor"] = [
        LLMResponse(content=_plan_json("reviewer"), tokens=50),
        LLMResponse(content=_plan_json("reviewer"), tokens=50),
        LLMResponse(content=_plan_json("reviewer"), tokens=50),
    ]
    provider = MockProvider(by_role=script)
    supervisor, bus, _ = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.FAILED
    assert "plan invalid after 3 attempts" in (state.error or "")
    assert "reviewer" in (state.error or "")
    assert bus.history(state.task.id)[-1].type is EventType.TASK_FAILED


async def test_plan_validation_retry_recovers(tmp_path: Path) -> None:
    script = research_script()
    script["supervisor"].insert(0, LLMResponse(content=_plan_json("reviewer"), tokens=50))
    provider = MockProvider(by_role=script)
    supervisor, bus, _ = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    assert state.plan is not None
    assert state.plan.subtasks[0].assignee == "researcher"


async def test_scheduler_clamps_concurrency(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    provider = MockProvider()
    registry = default_registry(tmp_path)
    worker = _SlowWorker(provider, registry, bus, settings, gate)
    scheduler = Scheduler({"researcher": worker}, concurrency=2)
    subtasks = [
        SubTask(id=f"s{i}", kind="research", description="d", assignee="researcher")
        for i in range(4)
    ]
    state = State(task=Task(title="t", goal="g"))
    results = await scheduler.execute(state, subtasks)
    assert len(results) == 4
    assert _SlowWorker.max_active <= 2
