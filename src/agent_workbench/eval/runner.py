"""评测执行器：离线确定性回归 / nightly 真模型门禁（§12.2）."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from agent_workbench.agents.coder import Coder
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import Task, TaskStatus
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
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.tools import default_registry


class CaseReport(BaseModel):
    task_id: str
    completed: bool
    judge: JudgeScore
    citations_verified: int
    citations_total: int
    cost: dict[str, float] = Field(default_factory=dict)


async def run_case(
    task: GoldenTask,
    settings: Settings,
    provider: LLMProvider,
    judge: OfflineJudge | LLMJudge,
    registry: ToolRegistry | None = None,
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
    supervisor = Supervisor(
        provider,
        registry,
        bus,
        settings,
        gate,
        Scheduler(workers, settings.concurrency),
        Reviewer(provider, registry, bus, settings, gate),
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
    return CaseReport(
        task_id=task.id,
        completed=state.task.status is TaskStatus.COMPLETED,
        judge=score,
        citations_verified=verified,
        citations_total=total,
        cost=cost_metrics(events),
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
    if not reports or not all(r.completed for r in reports):
        return False
    if any(r.citations_total == 0 or r.citations_verified != r.citations_total for r in reports):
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
    """评测产物保留策略（TEST-05）：eval-* 目录只留最近 keep_last 个且不超过 max_age_days."""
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
