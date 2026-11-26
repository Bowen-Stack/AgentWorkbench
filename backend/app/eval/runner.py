"""评测执行器：离线确定性回归 / nightly 真模型门禁（§12.2）."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from app.agents.coder import Coder
from app.agents.researcher import Researcher
from app.agents.reviewer import Reviewer
from app.agents.supervisor import Supervisor
from app.config import Settings
from app.core.bus import MessageBus
from app.core.models import Task, TaskStatus
from app.core.scheduler import Scheduler
from app.core.state import State
from app.eval.golden import GOLDEN_SET, GoldenTask, make_script
from app.eval.judge import JudgeScore, LLMJudge, OfflineJudge, cost_metrics, verify_citations
from app.llm.mock import MockProvider
from app.llm.provider import LLMProvider
from app.security.policy import ApprovalGate
from app.tools import default_registry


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
) -> CaseReport:
    bus = MessageBus(settings.artifacts_dir)
    await bus.start()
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
