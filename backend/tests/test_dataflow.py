"""P1-A 数据流集成测试：FUNC-01 交接 / FUNC-02 波序 / FUNC-05 评审生效 / ARCH-04 记账.

全链路 mock 确定性：断言 Coder 首条请求拿到 Researcher 产物与摘要、
评审否决标注与载荷旗标、引用程序化回访、按 agent 的 steps/tokens。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent_workbench.agents.coder import Coder
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    AgentStats,
    Citation,
    EventType,
    LLMResponse,
    Plan,
    QualityStatus,
    Result,
    SubTask,
    Task,
    TaskStatus,
)
from agent_workbench.core.run_context import RunContext
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider, research_script
from agent_workbench.tools import default_registry
from tests.test_workflow import _stack

TREND_URL = "https://example.com/llm-trends"


def _depends_plan_json() -> str:
    return (
        '{"subtasks": ['
        '{"id": "s1", "kind": "research", "description": "抓取并提炼趋势",'
        ' "assignee": "researcher"},'
        '{"id": "s2", "kind": "code", "description": "汇总分析调研数据", "assignee": "coder",'
        ' "depends_on": ["s1"]}],'
        ' "termination_criterion": "报告覆盖趋势，引用可回访"}'
    )


def _coder_requests(provider: MockProvider) -> list[list]:
    return [
        messages
        for messages, _ in provider.requests
        if messages and messages[0].role == "system" and "[role:coder]" in messages[0].content
    ]


async def test_coder_first_request_contains_researcher_data(tmp_path: Path) -> None:
    """FUNC-01/02 验收：s2 depends_on s1 → Coder 首条请求含产物路径与数据摘要."""
    script = research_script()
    script["supervisor"][0] = LLMResponse(content=_depends_plan_json(), tokens=150)
    provider = MockProvider(by_role=script)
    supervisor, bus, checkpoint = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="调研 2026 LLM Agent 框架趋势", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    researcher = next(r for r in state.results if r.agent == "researcher")
    assert researcher.artifacts, "researcher 必须落盘产物"
    artifact = Path(researcher.artifacts[0])
    assert artifact == (tmp_path / state.task.id / "research" / "s1.json").resolve()
    assert await asyncio.to_thread(artifact.is_file)
    data = json.loads(await asyncio.to_thread(artifact.read_text, encoding="utf-8"))
    assert data["summary"] == researcher.summary
    assert data["content"] == researcher.content
    assert data["citations"][0]["url"] == TREND_URL

    first_request = "\n".join(m.content for m in _coder_requests(provider)[0])
    assert researcher.artifacts[0] in first_request
    assert researcher.summary in first_request
    assert "(无)" not in first_request

    # 波序：researcher 完成事件先于 coder 启动事件
    events = bus.history(state.task.id)
    researcher_done = next(
        e.seq for e in events if e.type is EventType.AGENT_COMPLETED and e.agent == "researcher"
    )
    coder_start = next(
        e.seq for e in events if e.type is EventType.AGENT_STARTED and e.agent == "coder"
    )
    assert researcher_done < coder_start

    # checkpoint 保留产物路径（派发后保存语义不变）
    restored = await checkpoint.latest(state.task.id)
    assert restored is not None
    assert restored.results[0].artifacts == researcher.artifacts


async def test_review_not_passed_marks_report_and_payload(tmp_path: Path) -> None:
    script = research_script()
    script["supervisor"].append(LLMResponse(content="# 修订稿（mock）", tokens=100))
    script["reviewer"] = [
        LLMResponse(content="引用不足。", tokens=50),
        LLMResponse(content='{"approved": false, "comments": "补充引用"}', tokens=30),
        LLMResponse(content="仍不足。", tokens=50),
        LLMResponse(content='{"approved": false, "comments": "仍缺引用"}', tokens=30),
    ]
    provider = MockProvider(by_role=script)
    supervisor, bus, _ = await _stack(tmp_path, provider, review_max_rounds=2)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED  # 执行轴：流程确实跑完
    # P0-1：质量轴独立——评审未通过必须落 FAILED，绝不再只加 header 当作完成
    assert state.task.quality_status is QualityStatus.FAILED
    assert state.review is not None
    assert state.review.rounds == 2
    assert state.review.approved is False
    assert state.review.comments == "仍缺引用"
    assert state.final_output is not None
    assert state.final_output.startswith("未通过评审 [REVIEW NOT PASSED]")
    assert "# 修订稿" in state.final_output  # 草稿正文保留在标注之后

    completed = bus.history(state.task.id)[-1]
    assert completed.type is EventType.TASK_COMPLETED
    assert completed.payload["review_approved"] is False
    assert completed.payload["execution_status"] == "completed"
    assert completed.payload["quality_status"] == "failed"


async def test_citations_verified_with_fixture_page(tmp_path: Path) -> None:
    provider = MockProvider(by_role=research_script())
    supervisor, bus, checkpoint = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    researcher = next(r for r in state.results if r.agent == "researcher")
    assert researcher.citations[0].verified is True
    assert state.review is not None
    assert state.review.approved is True
    assert state.review.rounds == 1
    completed = bus.history(state.task.id)[-1]
    assert completed.payload["review_approved"] is True
    assert not state.final_output.startswith("未通过评审")

    restored = await checkpoint.latest(state.task.id)
    assert restored is not None
    restored_researcher = next(r for r in restored.results if r.agent == "researcher")
    assert restored_researcher.citations[0].verified is True


async def test_citation_verification_fails_closed(tmp_path: Path) -> None:
    """预置结果走完整评审链：摘录命中 → True；页面缺失 / 空摘录 → False."""
    script = research_script()
    del script["researcher"]
    del script["coder"]
    script["supervisor"] = script["supervisor"][1:]  # 计划已预置，跳过规划响应
    provider = MockProvider(by_role=script)
    supervisor, bus, _ = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="g", mode="research"))
    state.plan = Plan(
        subtasks=[
            SubTask(id="s1", kind="research", description="d", assignee="researcher"),
            SubTask(id="s2", kind="code", description="d", assignee="coder", depends_on=["s1"]),
        ],
        termination_criterion="完成",
    )
    state.results = [
        Result(
            subtask_id="s1",
            agent="researcher",
            summary="s",
            content="c",
            citations=[
                Citation(url=TREND_URL, excerpt="多 Agent 监督式协作"),
                Citation(url="https://example.com/missing", excerpt="多 Agent 监督式协作"),
                Citation(url=TREND_URL, excerpt=""),
            ],
        ),
        Result(subtask_id="s2", agent="coder", summary="s", content="c"),
    ]
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    assert state.task.status is TaskStatus.COMPLETED
    assert [c.verified for c in state.results[0].citations] == [True, False, False]


async def test_citation_verification_handles_escaped_excerpt(tmp_path: Path) -> None:
    """M1：摘录含 & < > 时回访结果经 frame_untrusted 转义，须还原后再匹配.

    直接调用 _verify_citations，用含尖括号/与号的 fixture 页面验证不再误判"未验证"。
    """
    html = "<p>对比 A &amp; B 与 C&lt;D&gt;E 的差异。</p>"
    pages = {TREND_URL: html}
    provider = MockProvider(by_role={})
    settings = Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    bus = MessageBus(tmp_path)
    await bus.start()
    registry = default_registry(tmp_path, browser_pages=pages)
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
    state = State(task=Task(title="t", goal="g", mode="research"))
    # 摘录是 sanitize 后的正文（sanitize_html 会把 &amp; 还原为 &，< > 保留为文本）
    state.results = [
        Result(
            subtask_id="s1",
            agent="researcher",
            summary="s",
            content="c",
            citations=[Citation(url=TREND_URL, excerpt="对比 A & B 与 C<D>E 的差异。")],
        )
    ]
    try:
        await supervisor._verify_citations(state)
    finally:
        await bus.stop()
    assert state.results[0].citations[0].verified is True


async def test_per_agent_stats(tmp_path: Path) -> None:
    """ARCH-04：research_script 的确定性用量——supervisor 2 步 / researcher 2 步 /
    coder 1 步 / reviewer 2 步；全局计数 = 各 agent 之和."""
    provider = MockProvider(by_role=research_script())
    supervisor, bus, _ = await _stack(tmp_path, provider)
    state = State(task=Task(title="t", goal="g", mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    stats = state.agent_stats
    assert stats["supervisor"] == AgentStats(steps=2, tokens=450)
    assert stats["researcher"] == AgentStats(steps=2, tokens=220)
    assert stats["coder"] == AgentStats(steps=1, tokens=80)
    assert stats["reviewer"] == AgentStats(steps=2, tokens=130)
    assert state.steps == sum(s.steps for s in stats.values()) == 7
    assert state.tokens_used == sum(s.tokens for s in stats.values()) == 880


async def test_run_context_account_updates_global_and_per_agent(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    state = State(task=Task(title="t", goal="g"))
    ctx = RunContext(state, bus, settings)
    await ctx.account(LLMResponse(tokens=10), "researcher")
    await ctx.account(LLMResponse(tokens=5), "researcher")
    await ctx.account(LLMResponse(tokens=7), "coder")
    assert state.agent_stats["researcher"] == AgentStats(steps=2, tokens=15)
    assert state.agent_stats["coder"] == AgentStats(steps=1, tokens=7)
    assert state.steps == 3
    assert state.tokens_used == 22
