"""评测执行器：离线确定性回归 / nightly 真模型门禁."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from agent_workbench.agents.coder import Coder
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import QualityStatus, Task, TaskStatus
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.eval.golden import GOLDEN_SET, GoldenTask, make_script
from agent_workbench.eval.judge import (
    JudgeScore,
    LLMJudge,
    OfflineJudge,
    cost_metrics,
    verify_citations,
)
from agent_workbench.eval.quality import DeterministicReviewer
from agent_workbench.eval.urls import citation_urls_match
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.tools import default_registry


class CaseReport(BaseModel):
    task_id: str
    completed: bool  # 执行轴：execution_status == COMPLETED（兼容旧字段语义）
    judge: JudgeScore
    citations_verified: int
    citations_total: int
    cost: dict[str, float] = Field(default_factory=dict)
    # 双轴：质量轴 + 固定成功率口径。gate 只读 task_success，
    # 不再把「流程跑完」当作「任务成功」。
    quality_status: QualityStatus = QualityStatus.NOT_EVALUATED
    task_success: bool = False
    # 质量轴的依据与意见：评测链路用 DeterministicReviewer，意见是机械判据缺口清单
    review_rounds: int = 0
    review_comments: str = ""
    # 受限重规划触发次数（AW_REPLAN_MAX_ROUNDS>0 时才有非零值）；默认 0 兼容旧报告。
    replans: int = 0


async def run_case(  # noqa: PLR0913 -- 第六个参数仅对照注入编排实现类（默认 Supervisor）
    task: GoldenTask,
    settings: Settings,
    provider: LLMProvider,
    judge: OfflineJudge | LLMJudge,
    registry: ToolRegistry | None = None,
    *,
    supervisor_cls: Any = Supervisor,
) -> CaseReport:
    bus = MessageBus(settings.artifacts_dir)
    await bus.start()
    if registry is None:
        registry = default_registry(settings.artifacts_dir, browser_pages=task.pages)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    workers = {
        "researcher": Researcher(provider, registry, bus, settings, gate),
        "coder": Coder(provider, registry, bus, settings, gate),
    }
    # 评测链路的质量轴：用确定性判据替代同源 LLM Reviewer（见 eval/quality.py）。
    # 生产运行时仍走 agents.reviewer.Reviewer；这里只改评测口径。

    # supervisor_cls 允许注入 LangGraph 对照实现（同构造签名、同 worker/评审/评分），
    # 默认仍为自研 Supervisor；既有调用方不传该参数，行为不变。
    supervisor = supervisor_cls(
        provider,
        registry,
        bus,
        settings,
        gate,
        Scheduler(workers, settings.concurrency),
        DeterministicReviewer(task),
    )
    state = State(task=Task(title=task.id, goal=task.goal, mode="research"))
    try:
        await supervisor.run(state)
    finally:
        await bus.stop()

    events = bus.history(state.task.id)
    report = state.final_output or ""
    if isinstance(judge, LLMJudge):
        score = await judge.score(task.goal, report)
    else:
        score = judge.score(task, report)
    cited = [c for r in state.results for c in r.citations]
    if cited and all(c.verified is not None for c in cited):
        # 真浏览器模式：以 supervisor 程序化回访标记为准（字典查不到带 query 的 URL）
        verified = sum(1 for c in cited if c.verified)
        total = len(cited)
    else:
        verified, total = verify_citations(task, state.results)
    execution_ok = state.task.status is TaskStatus.COMPLETED
    # 固定口径：成功 = 执行完成 && 质量通过 &&（要求引用时引用全部可核验）
    # 确定性判据：除「所有引用都可核验」外，每个必引来源 URL 本身必须被引用并核验通过
    required_urls_ok = all(
        any(citation_urls_match(c.url, url) and c.verified is True for c in cited)
        for url in task.required_citations
    )
    citation_ok = (
        (not task.required_citations) or (total > 0 and verified == total)
    ) and required_urls_ok
    quality_ok = state.task.quality_status is QualityStatus.PASSED
    task_success = execution_ok and quality_ok and citation_ok
    return CaseReport(
        task_id=task.id,
        completed=execution_ok,
        judge=score,
        citations_verified=verified,
        citations_total=total,
        cost=cost_metrics(events),
        quality_status=state.task.quality_status,
        task_success=task_success,
        review_rounds=state.review.rounds if state.review is not None else 0,
        review_comments=state.review.comments if state.review is not None else "",
        replans=state.replan_count,
    )


async def run_offline(artifacts_dir: Path) -> list[CaseReport]:
    reports = []
    for task in GOLDEN_SET:
        settings = Settings(
            artifacts_dir=artifacts_dir / task.id,
            checkpoint_db=artifacts_dir / task.id / "ck.db",
            llm_api_key=None,
        )
        reports.append(
            await run_case(task, settings, MockProvider(by_role=make_script(task)), OfflineJudge())
        )
    return reports


def gate(reports: list[CaseReport], min_mean: float = 0.6) -> bool:
    """评测门禁：只读 task_success，评审未通过的任务不计入成功率。

    task_success 已内含 execution/quality/citation 三条件，故不再单独断言
    completed 与引用一致性；保留 min_mean 是 judge 均分的独立门槛。
    """
    if not reports or not all(r.task_success for r in reports):
        return False
    mean = sum(r.judge.score for r in reports) / len(reports)
    return mean >= min_mean


def localize_task(task: GoldenTask, base: str) -> GoldenTask:
    """把 golden 任务的外部 URL 重写到本地 fixture base（保留 path）.

    真浏览器 nightly 用：页面由本地伺服，引用回访核验仍按重写后的键命中。
    """

    def rewrite(url: str) -> str:
        return base + urlparse(url).path

    return task.model_copy(
        update={
            "pages": {rewrite(url): html for url, html in task.pages.items()},
            "required_citations": [rewrite(url) for url in task.required_citations],
        }
    )


def cleanup_eval_artifacts(root: Path, keep_last: int = 5, max_age_days: int = 7) -> list[Path]:
    """评测产物保留策略：eval-* 目录只留最近 keep_last 个且不超过 max_age_days."""
    root = Path(root)
    if not root.is_dir():
        return []
    cutoff = time.time() - max_age_days * 86_400
    runs = sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name.startswith("eval-")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed: list[Path] = []
    for index, run_dir in enumerate(runs):
        if index >= keep_last or run_dir.stat().st_mtime < cutoff:
            shutil.rmtree(run_dir)
            removed.append(run_dir)
    return removed
