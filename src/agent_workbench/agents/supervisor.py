"""Supervisor 工作流：规划 → 派发 → 汇总 → 评审循环 → 定稿.

checkpoint 只由本工作流协程写（单写者约定）；resume 时已完成
subtask 不重跑，未完成的从头重建（浏览器恢复语义 = 重新抓取）。
Scheduler 按 depends_on 分波派发并逐条写回 state.results，
本工作流不再 extend。评审结论落 State.review；未通过时定稿加标注，
引用由程序化回访填充 verified。

本类保留「命令式编排循环」作为基线实现；步骤原语在 `supervisor_ops.py`，
与 LangGraph 对照实现（`langgraph_supervisor.py`）共用同一份语义实现。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from agent_workbench.agents import supervisor_ops as ops
from agent_workbench.agents.context import ContextProjector
from agent_workbench.agents.reviewer import ReviewerProtocol
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    AgentPhase,
    EventType,
    Message,
    Plan,
    QualityStatus,
    ReviewRecord,
    TaskStatus,
)
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.run_context import RunContext
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.memory.checkpoint import CheckpointStore
from agent_workbench.memory.longterm import LongTermMemory

REVIEW_NOT_PASSED_HEADER = ops.REVIEW_NOT_PASSED_HEADER
_MEMORY_SUMMARY_CHARS = ops.MEMORY_SUMMARY_CHARS

logger = structlog.get_logger()


class Supervisor:
    def __init__(  # noqa: PLR0913, PLR0917 -- RunContext 收口后消除
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: MessageBus,
        settings: Settings,
        gate: ApprovalGate,
        scheduler: Scheduler,
        reviewer: ReviewerProtocol,
        checkpoint: CheckpointStore | None = None,
        longterm_memory: LongTermMemory | None = None,
        *,
        terminal_persist: Callable[[State], Awaitable[None]] | None = None,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._bus = bus
        self._settings = settings
        self._scheduler = scheduler
        self._reviewer = reviewer
        self._checkpoint = checkpoint
        self._gate = gate
        self._longterm = longterm_memory
        self._terminal_persist = terminal_persist

    async def run(self, state: State) -> State:
        # resume 语义完全由 state 承载：已完成 subtask（state.results）不重跑，
        # 未完成的从头重建，无需额外 resume 标志。
        ctx = RunContext(
            state, self._bus, self._settings, "supervisor", terminal_persist=self._terminal_persist
        )

        async def body() -> None:
            if state.phase is AgentPhase.PENDING:
                await ctx.transition(AgentPhase.PLANNING)
            await self._begin_running(state)

            if state.plan is None:
                view = ContextProjector.supervisor(state)
                view = await self._inject_memories(state, view)
                view.append(Message(role="user", content="请输出任务拆解计划 JSON"))
                state.plan = await self._plan_with_retries(ctx, state, view)
                await self._save(state)
            if state.phase is not AgentPhase.RUNNING:
                await ctx.transition(AgentPhase.RUNNING)

            done = {r.subtask_id for r in state.results}
            pending = [st for st in state.plan.subtasks if st.id not in done]
            if pending:
                # Scheduler 逐条写回 state.results，这里不得再 extend
                await self._scheduler.execute(state, pending)
                await self._save(state)

            draft = await self._aggregate(ctx, state)
            rounds = max(1, self._settings.review_max_rounds)
            for round_index in range(rounds):
                verdict = await self._reviewer.review(state, draft)
                state.review = ReviewRecord(
                    rounds=round_index + 1, approved=verdict.approved, comments=verdict.comments
                )
                if verdict.approved or round_index == rounds - 1:
                    break
                draft = await self._revise(ctx, state, draft, verdict.comments)

            # 双轴：流程终态与质量结论分开写。
            # 评审未通过 != 任务成功：execution 仍 COMPLETED（流程跑完），
            # 但 quality 落 FAILED，评测口径据此排除，避免污染成功率。
            await self._verify_citations(state)
            if state.review is not None and not state.review.approved:
                state.task.quality_status = QualityStatus.FAILED
                draft = REVIEW_NOT_PASSED_HEADER + draft
            elif state.review is not None and state.review.approved:
                state.task.quality_status = QualityStatus.PASSED
            await ctx.complete(draft)
            # N1：post-complete 的持久化/记忆写入失败不应触发 fail()——
            # 状态已不可逆地进入 COMPLETED，尝试 FAILED 会抛 IllegalTransitionError。
            # shield 保证取消不打断收尾；异常在 _finish_completion 内部吞掉并记日志，
            # 避免 shield 内部 Task 成为无人认领的异常源，由 _finalize 重试持久化。
            await asyncio.shield(self._finish_completion(state, draft))

        return await ctx.guard(body)

    async def _finish_completion(self, state: State, draft: str) -> None:
        """complete 后的保存/记忆收尾作为整体 shield，取消不得打断持久化."""
        try:
            await self._save(state)
            await self._persist_memory(state, draft)
        except Exception:  # noqa: BLE001 -- completion remains authoritative; finalize retries.
            logger.warning(
                "post-complete save/memory failed, will retry in finalize",
                task_id=state.task.id,
            )

    async def _begin_running(self, state: State) -> None:
        state.set_status(TaskStatus.RUNNING)
        await self._bus.publish(state.task.id, EventType.AGENT_STARTED, agent="supervisor")

    async def _plan_with_retries(self, ctx: RunContext, state: State, view: list[Message]) -> Plan:
        return await ops.plan_with_retries(
            ctx, state, view, provider=self._provider, scheduler=self._scheduler
        )

    async def _aggregate(self, ctx: RunContext, state: State) -> str:
        return await ops.aggregate(ctx, state, provider=self._provider)

    async def _revise(self, ctx: RunContext, state: State, draft: str, comments: str) -> str:
        return await ops.revise(ctx, state, draft, comments, provider=self._provider)

    async def _verify_citations(self, state: State) -> None:
        await ops.verify_citations(state, registry=self._registry)

    async def _inject_memories(self, state: State, view: list[Message]) -> list[Message]:
        return await ops.inject_memories(state, view, longterm=self._longterm)

    async def _persist_memory(self, state: State, draft: str) -> None:
        await ops.persist_memory(state, draft, longterm=self._longterm)

    async def _save(self, state: State) -> None:
        if self._checkpoint is not None:
            await self._checkpoint.save(state)
