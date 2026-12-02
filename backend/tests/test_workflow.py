"""多 Agent 全链路测试（mock 确定性）：规划→派发→汇总→评审→定稿 + checkpoint 续跑."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent_workbench.agents.base import WorkerAgent
from agent_workbench.agents.coder import Coder
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    EventType,
    LLMResponse,
    Plan,
    Result,
    SubTask,
    Task,
    TaskStatus,
)
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider, research_script
from agent_workbench.memory.checkpoint import CheckpointStore
from agent_workbench.memory.longterm import LongTermMemory, MemoryItem
from agent_workbench.tools import default_registry


async def _stack(tmp_path: Path, provider: MockProvider, **overrides):
    longterm_memory = overrides.pop("longterm_memory", None)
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
        longterm_memory,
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
    agents_started = {e.agent for e in events if e.type is EventType.AGENT_STARTED}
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

    report_requests = [
        messages
        for messages, _ in provider.requests
        if any(
            m.content
            in {
                "请基于以上结果撰写 Markdown 报告草稿（保留引用 URL）",
                "请输出修订后的 Markdown 草稿",
            }
            for m in messages
        )
    ]
    assert len(report_requests) == 2
    for messages in report_requests:
        assert messages[0].role == "system"
        assert "当前阶段不是任务规划" in messages[0].content
        assert "规划时输出 JSON" not in messages[0].content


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
        await supervisor.run(restored)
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


class _OrderProbeWorker(WorkerAgent):
    role = "researcher"

    def __init__(self, *args, log: list[str], **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._log = log

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        self._log.append(f"start:{subtask.id}")
        await asyncio.sleep(0.01)
        self._log.append(f"end:{subtask.id}")
        return Result(subtask_id=subtask.id, agent=self.role, summary="s", content="c")


class _OrderProbeCoder(_OrderProbeWorker):
    role = "coder"


class _QuickWorker(WorkerAgent):
    role = "researcher"

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        return Result(subtask_id=subtask.id, agent=self.role, summary="s", content="c")


class _DelayedFailWorker(WorkerAgent):
    role = "coder"

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        await asyncio.sleep(0.02)
        raise RuntimeError("boom")


def _scheduler_stack(
    tmp_path: Path, workers: dict[str, type[WorkerAgent]], concurrency: int = 2
) -> Scheduler:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    provider = MockProvider()
    registry = default_registry(tmp_path)
    built = {role: cls(provider, registry, bus, settings, gate) for role, cls in workers.items()}
    return Scheduler(built, concurrency)


async def test_depends_on_dispatches_in_topological_waves(tmp_path: Path) -> None:
    log: list[str] = []
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    provider = MockProvider()
    registry = default_registry(tmp_path)
    scheduler = Scheduler(
        {
            "researcher": _OrderProbeWorker(provider, registry, bus, settings, gate, log=log),
            "coder": _OrderProbeCoder(provider, registry, bus, settings, gate, log=log),
        },
        concurrency=2,
    )
    # 故意乱序提交：s2/s3 依赖 s1，必须先完成 s1 再同波派发 s2/s3
    subtasks = [
        SubTask(id="s2", kind="code", description="d", assignee="coder", depends_on=["s1"]),
        SubTask(id="s1", kind="research", description="d", assignee="researcher"),
        SubTask(
            id="s3", kind="research", description="d", assignee="researcher", depends_on=["s1"]
        ),
    ]
    state = State(task=Task(title="t", goal="g"))
    results = await scheduler.execute(state, subtasks)
    assert log.index("end:s1") < log.index("start:s2")
    assert log.index("end:s1") < log.index("start:s3")
    assert [r.subtask_id for r in results] == ["s1", "s2", "s3"]
    # 逐条写回：s1 先落 state.results，同波的 s2/s3 随后
    assert state.results[0].subtask_id == "s1"
    assert {r.subtask_id for r in state.results} == {"s1", "s2", "s3"}


def test_plan_rejects_dependency_cycle() -> None:
    with pytest.raises(ValueError, match="cycle"):
        Plan(
            subtasks=[
                SubTask(
                    id="s1",
                    kind="research",
                    description="d",
                    assignee="researcher",
                    depends_on=["s2"],
                ),
                SubTask(id="s2", kind="code", description="d", assignee="coder", depends_on=["s1"]),
            ],
            termination_criterion="完成",
        )


def test_plan_rejects_self_dependency() -> None:
    with pytest.raises(ValueError, match="cycle"):
        Plan(
            subtasks=[
                SubTask(
                    id="s1",
                    kind="research",
                    description="d",
                    assignee="researcher",
                    depends_on=["s1"],
                )
            ],
            termination_criterion="完成",
        )


def test_plan_rejects_unknown_dependency() -> None:
    with pytest.raises(ValueError, match="unknown subtask id"):
        Plan(
            subtasks=[
                SubTask(
                    id="s1",
                    kind="research",
                    description="d",
                    assignee="researcher",
                    depends_on=["nope"],
                )
            ],
            termination_criterion="完成",
        )


async def test_scheduler_rejects_unsatisfiable_dependency(tmp_path: Path) -> None:
    scheduler = _scheduler_stack(tmp_path, {"coder": _QuickWorker})
    subtasks = [SubTask(id="s2", kind="code", description="d", assignee="coder", depends_on=["s1"])]
    state = State(task=Task(title="t", goal="g"))
    with pytest.raises(ValueError, match="cannot be satisfied"):
        await scheduler.execute(state, subtasks)


async def test_completed_results_survive_sibling_failure(tmp_path: Path) -> None:
    scheduler = _scheduler_stack(
        tmp_path, {"researcher": _QuickWorker, "coder": _DelayedFailWorker}
    )
    subtasks = [
        SubTask(id="s1", kind="research", description="d", assignee="researcher"),
        SubTask(id="s2", kind="code", description="d", assignee="coder"),
    ]
    state = State(task=Task(title="t", goal="g"))
    with pytest.raises(RuntimeError, match="boom"):
        await scheduler.execute(state, subtasks)
    # FUNC-02：已完成的兄弟结果逐条写回，不因失败丢弃
    assert [r.subtask_id for r in state.results] == ["s1"]


async def test_scheduler_accepts_dependency_completed_in_prior_run(tmp_path: Path) -> None:
    scheduler = _scheduler_stack(tmp_path, {"coder": _QuickWorker})
    subtasks = [SubTask(id="s2", kind="code", description="d", assignee="coder", depends_on=["s1"])]
    state = State(task=Task(title="t", goal="g"))
    state.results = [
        Result(subtask_id="s1", agent="researcher", summary="已完成", content="调研全文")
    ]
    results = await scheduler.execute(state, subtasks)
    assert [r.subtask_id for r in results] == ["s2"]
    assert [r.subtask_id for r in state.results] == ["s1", "s2"]


async def test_longterm_memory_injected_into_planning_view(tmp_path: Path) -> None:
    """P3 §6：相关历史记忆在规划前注入 supervisor 视图（且不干扰 role 路由）."""
    memory = LongTermMemory(tmp_path / "mem.db")
    await memory.add(
        MemoryItem(content="历史经验：多 Agent 框架选型应优先验证工具治理", agent="supervisor")
    )
    provider = MockProvider(by_role=research_script())
    supervisor, bus, _ = await _stack(tmp_path, provider, longterm_memory=memory)
    state = State(task=Task(title="t", goal="多 Agent 框架选型调研", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    # 规划视图应包含注入的历史记忆
    plan_calls = [
        req for req in provider.requests if "任务拆解计划" in (req[0][-1].content if req[0] else "")
    ]
    assert plan_calls, "规划请求未被捕获"
    joined = "\n".join(m.content for m in plan_calls[0][0])
    assert "历史相关经验" in joined
    assert "多 Agent 框架选型应优先验证工具治理" in joined


async def test_longterm_memory_persisted_on_completion(tmp_path: Path) -> None:
    """P3 §6：任务定稿后，结论摘要沉淀为长期记忆."""
    memory = LongTermMemory(tmp_path / "mem.db")
    provider = MockProvider(by_role=research_script())
    supervisor, bus, _ = await _stack(tmp_path, provider, longterm_memory=memory)
    state = State(task=Task(title="框架趋势", goal="调研 2026 LLM Agent 框架趋势", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    items = await memory.all()
    assert len(items) == 1
    assert "框架趋势" in items[0].content
    assert items[0].task_id == state.task.id
