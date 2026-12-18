"""Supervisor 工作流的 LangGraph 对照实现（S4 / L1）.

用 `langgraph.graph.StateGraph` 把 Supervisor 的「规划 → 派发 → 汇总 → 评审循环
→ 定稿」显式表达为节点 + 条件边，用来与自研命令式 `Supervisor` 做同条件对照：

- 语义步骤全部复用 `supervisor_ops`（与 `Supervisor` 同一份提示词 / 重试 /
  引用回访 / 记账 / 失败收尾），因此两臂的模型调用序列、工具调用与预算计数一致；
- 唯一变量是**编排驱动**：命令式 `for` 循环 vs StateGraph 节点与条件边；
- 节点只改 `State` 与图状态中的 `draft` / `review_round` / `approved` / `comments`
  四个纯数据字段，错误仍由 `RunContext.guard` 统一收口（与基线同一边界）。

边界说明（取舍见 `docs/02-design/langgraph-adoption.md`）：
- 未把 worker 的工具循环（`AgentRunner`）拆进 StateGraph：对照变量限定在
  Supervisor 编排层，worker 仍是同一份 `Researcher` / `Coder` / `AgentRunner`；
- 未把 `ApprovalGate` 换成本图的 `interrupt`：审批在工具循环内部按
  Future + 超时语义等待，改成节点边界 interrupt 需要重写工具循环，
  属于另一个改动面；本轮中断/检查点语义在 DocQA 闭环图实测。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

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

logger = structlog.get_logger()


class SupervisorGraphState(TypedDict, total=False):
    """StateGraph 状态：`state` 是共享协议状态，其余为图内纯数据字段."""

    state: State
    ctx: RunContext
    draft: str
    review_round: int
    approved: bool
    comments: str


class LangGraphSupervisor:
    def __init__(  # noqa: PLR0913, PLR0917 -- 与 Supervisor 同构的构造签名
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
        self._graph: Any = self._build_graph()

    def _build_graph(self) -> Any:
        try:
            from langgraph.graph import END, START, StateGraph  # noqa: PLC0415 -- 可选对照依赖
        except ImportError as exc:
            raise RuntimeError(
                "LangGraph comparison arm requires the optional dependency; "
                "run: pip install 'agent-workbench[compare]'"
            ) from exc
        # langgraph 的 add_node 重载对 TypedDict 节点函数推断不出匹配签名，builder 走 Any
        builder: Any = StateGraph(SupervisorGraphState)
        builder.add_node("begin", self._node_begin)
        builder.add_node("plan", self._node_plan)
        builder.add_node("dispatch", self._node_dispatch)
        builder.add_node("aggregate", self._node_aggregate)
        builder.add_node("review", self._node_review)
        builder.add_node("revise", self._node_revise)
        builder.add_node("finalize", self._node_finalize)
        builder.add_edge(START, "begin")
        builder.add_edge("begin", "plan")
        builder.add_edge("plan", "dispatch")
        builder.add_edge("dispatch", "aggregate")
        builder.add_edge("aggregate", "review")
        builder.add_conditional_edges(
            "review",
            self._route_after_review,
            {"revise": "revise", "finalize": "finalize"},
        )
        builder.add_edge("revise", "review")
        builder.add_edge("finalize", END)
        return builder.compile()

    async def run(self, state: State) -> State:
        ctx = RunContext(
            state, self._bus, self._settings, "supervisor", terminal_persist=self._terminal_persist
        )

        async def body() -> None:
            await self._graph.ainvoke(
                {
                    "state": state,
                    "ctx": ctx,
                    "draft": "",
                    "review_round": 0,
                    "approved": False,
                    "comments": "",
                }
            )

        return await ctx.guard(body)

    # -- graph nodes -------------------------------------------------------

    async def _node_begin(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        ctx = gstate["ctx"]
        if state.phase is AgentPhase.PENDING:
            await ctx.transition(AgentPhase.PLANNING)
        state.set_status(TaskStatus.RUNNING)
        await self._bus.publish(state.task.id, EventType.AGENT_STARTED, agent="supervisor")
        return {}

    async def _node_plan(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        ctx = gstate["ctx"]
        if state.plan is None:
            view = ContextProjector.supervisor(state)
            view = await ops.inject_memories(state, view, longterm=self._longterm)
            view.append(Message(role="user", content="请输出任务拆解计划 JSON"))
            state.plan = await ops.plan_with_retries(
                ctx, state, view, provider=self._provider, scheduler=self._scheduler
            )
            await self._save(state)
        if state.phase is not AgentPhase.RUNNING:
            await ctx.transition(AgentPhase.RUNNING)
        return {}

    async def _node_dispatch(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        if state.plan is None:
            raise ValueError("dispatch node requires state.plan")
        done = {r.subtask_id for r in state.results}
        pending = [st for st in state.plan.subtasks if st.id not in done]
        if pending:
            await self._scheduler.execute(state, pending)
            await self._save(state)
        return {}

    async def _node_aggregate(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        ctx = gstate["ctx"]
        draft = await ops.aggregate(ctx, state, provider=self._provider)
        return {"draft": draft, "review_round": 0}

    async def _node_review(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        review_round = int(gstate.get("review_round", 0)) + 1
        verdict = await self._reviewer.review(state, gstate.get("draft", ""))
        state.review = ReviewRecord(
            rounds=review_round, approved=verdict.approved, comments=verdict.comments
        )
        return {
            "review_round": review_round,
            "approved": verdict.approved,
            "comments": verdict.comments,
        }

    def _route_after_review(self, gstate: SupervisorGraphState) -> str:
        rounds = max(1, self._settings.review_max_rounds)
        if gstate.get("approved") or int(gstate.get("review_round", 0)) >= rounds:
            return "finalize"
        return "revise"

    async def _node_revise(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        ctx = gstate["ctx"]
        draft = await ops.revise(
            ctx,
            state,
            gstate.get("draft", ""),
            gstate.get("comments", ""),
            provider=self._provider,
        )
        return {"draft": draft}

    async def _node_finalize(self, gstate: SupervisorGraphState) -> dict[str, Any]:
        state = gstate["state"]
        ctx = gstate["ctx"]
        draft = gstate.get("draft", "")
        await ops.verify_citations(state, registry=self._registry)
        if state.review is not None and not state.review.approved:
            state.task.quality_status = QualityStatus.FAILED
            draft = ops.REVIEW_NOT_PASSED_HEADER + draft
        elif state.review is not None and state.review.approved:
            state.task.quality_status = QualityStatus.PASSED
        await ctx.complete(draft)
        try:
            await self._save(state)
            await ops.persist_memory(state, draft, longterm=self._longterm)
        except Exception:  # noqa: BLE001 -- completion remains authoritative.
            logger.warning(
                "post-complete save/memory failed, will retry in finalize",
                task_id=state.task.id,
            )
        return {}

    async def _save(self, state: State) -> None:
        if self._checkpoint is not None:
            await self._checkpoint.save(state)
