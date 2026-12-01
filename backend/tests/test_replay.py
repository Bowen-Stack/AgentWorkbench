"""record/replay 测试：录制轨迹 → 离线回放断言输出与事件序列完全一致."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_workbench.agents.coder import Coder
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import Message, Task
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider, research_script
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.llm.replay import RecordingProvider, ReplayMissError, ReplayProvider
from agent_workbench.tools import default_registry


async def _run(provider: LLMProvider, tmp_path: Path, goal: str) -> tuple[State, list[str]]:
    settings = Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    bus = MessageBus(tmp_path)
    await bus.start()
    registry = default_registry(tmp_path)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    workers = {
        "researcher": Researcher(provider, registry, bus, settings, gate),
        "coder": Coder(provider, registry, bus, settings, gate),
    }
    supervisor = Supervisor(
        provider,
        registry,
        bus,
        settings,
        gate,
        Scheduler(workers, settings.concurrency),
        Reviewer(provider, registry, bus, settings, gate),
    )
    state = State(task=Task(title="t", goal=goal, mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()
    return state, [e.type.value for e in bus.history(state.task.id)]


async def test_record_then_replay_is_deterministic(tmp_path: Path) -> None:
    fixture = tmp_path / "trace.llm.jsonl"
    goal = "调研 2026 年 LLM Agent 框架的技术趋势与选型对比"

    recorded = RecordingProvider(MockProvider(by_role=research_script()), fixture)
    state_a, types_a = await _run(recorded, tmp_path / "a", goal)
    assert fixture.is_file()
    assert len(fixture.read_text(encoding="utf-8").splitlines()) == 7

    replayed = ReplayProvider(fixture)
    state_b, types_b = await _run(replayed, tmp_path / "b", goal)

    assert state_b.task.status is state_a.task.status
    assert state_b.final_output == state_a.final_output
    assert types_b == types_a
    assert [r.summary for r in state_b.results] == [r.summary for r in state_a.results]


async def test_replay_miss_raises(tmp_path: Path) -> None:
    fixture = tmp_path / "trace.llm.jsonl"
    recorded = RecordingProvider(MockProvider(by_role=research_script()), fixture)
    await _run(recorded, tmp_path / "a", "原始目标")

    replayed = ReplayProvider(fixture)
    with pytest.raises(ReplayMissError):
        await replayed.generate([Message(role="user", content="完全不同的目标")])
