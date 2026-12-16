"""S4 §6.3：LangGraph 对照编排与自研 Supervisor 的离线等价性测试.

守住的是两件事：
1. 同一 mock 脚本、同一 Settings/worker/评审/工具下，两套编排器产生的最终 State、
   事件序列、模型请求序列与记账完全一致（对照实验的唯一变量确实是「编排驱动」）；
2. LangGraph 图结构确实是 StateGraph 节点 + 条件边（不是把命令式循环套个壳）。
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langgraph")

from agent_workbench.agents.coder import Coder
from agent_workbench.agents.langgraph_supervisor import LangGraphSupervisor
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    EventType,
    LLMResponse,
    Task,
    TaskStatus,
)
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider, research_script
from agent_workbench.tools import default_registry


async def _run(
    cls: Any, script: dict[str, list[LLMResponse]], tmp_path: Path, **overrides: Any
) -> tuple[State, list[tuple[str, str | None]], MockProvider, Any]:
    provider = MockProvider(by_role=copy.deepcopy(script))
    await asyncio.to_thread(tmp_path.mkdir, parents=True, exist_ok=True)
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
    reviewer = Reviewer(provider, registry, bus, settings, gate)
    supervisor = cls(
        provider,
        registry,
        bus,
        settings,
        gate,
        Scheduler(workers, settings.concurrency),
        reviewer,
    )
    state = State(task=Task(title="t", goal="调研 2026 LLM Agent 框架趋势", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()
    events = [(e.type.value, e.agent) for e in bus.history(state.task.id)]
    return state, events, provider, supervisor


def _state_signature(state: State) -> dict[str, Any]:
    return {
        "status": state.task.status.value,
        "quality": state.task.quality_status.value,
        "phase": state.phase.value,
        "final_output": state.final_output,
        "review": state.review.model_dump() if state.review is not None else None,
        "steps": state.steps,
        "tokens_used": state.tokens_used,
        "agent_stats": {k: v.model_dump() for k, v in state.agent_stats.items()},
        "results": [
            {
                "subtask_id": r.subtask_id,
                "agent": r.agent,
                "summary": r.summary,
                "content": r.content,
                "citations": [c.model_dump() for c in r.citations],
            }
            for r in state.results
        ],
    }


async def test_langgraph_supervisor_matches_custom_on_full_research_chain(
    tmp_path: Path,
) -> None:
    custom_state, custom_events, custom_provider, _ = await _run(
        Supervisor, research_script(), tmp_path / "custom"
    )
    lg_state, lg_events, lg_provider, lg_sup = await _run(
        LangGraphSupervisor, research_script(), tmp_path / "langgraph"
    )

    assert _state_signature(custom_state) == _state_signature(lg_state)
    assert custom_state.task.status is TaskStatus.COMPLETED
    assert custom_events == lg_events
    assert [
        m.content.replace(custom_state.task.id, "<task>")
        for msgs, _ in custom_provider.requests
        for m in msgs
    ] == [
        m.content.replace(lg_state.task.id, "<task>")
        for msgs, _ in lg_provider.requests
        for m in msgs
    ]
    graph = lg_sup._graph.get_graph()
    assert {"begin", "plan", "dispatch", "aggregate", "review", "revise", "finalize"} <= set(
        graph.nodes
    )


async def test_langgraph_supervisor_matches_custom_on_review_revise_loop(
    tmp_path: Path,
) -> None:
    script = research_script()
    script["supervisor"].append(LLMResponse(content="# 修订稿（mock）", tokens=100))
    script["reviewer"] = [
        LLMResponse(content="引用缺失，需修订。", tokens=50),
        LLMResponse(content='{"approved": false, "comments": "补充引用"}', tokens=30),
        LLMResponse(content="修订后通过。", tokens=50),
        LLMResponse(content='{"approved": true, "comments": ""}', tokens=30),
    ]
    custom_state, custom_events, custom_provider, _ = await _run(
        Supervisor, script, tmp_path / "custom", review_max_rounds=2
    )
    lg_state, lg_events, lg_provider, _ = await _run(
        LangGraphSupervisor, script, tmp_path / "langgraph", review_max_rounds=2
    )

    assert custom_state.review is not None and custom_state.review.rounds == 2
    assert _state_signature(custom_state) == _state_signature(lg_state)
    assert custom_events == lg_events
    assert len(custom_provider.requests) == len(lg_provider.requests)


async def test_langgraph_supervisor_failure_path_matches_custom(tmp_path: Path) -> None:
    bad_script = {"supervisor": [LLMResponse(content="not json", tokens=10) for _ in range(3)]}
    custom_state, custom_events, _, _ = await _run(Supervisor, bad_script, tmp_path / "custom")
    lg_state, lg_events, _, _ = await _run(LangGraphSupervisor, bad_script, tmp_path / "langgraph")

    assert custom_state.task.status is TaskStatus.FAILED
    assert lg_state.task.status is TaskStatus.FAILED
    assert custom_state.error == lg_state.error
    assert custom_events == lg_events
    assert custom_events[-1][0] == EventType.TASK_FAILED.value
