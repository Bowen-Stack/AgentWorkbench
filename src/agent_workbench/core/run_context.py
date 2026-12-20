"""RunContext：两个编排器共用的状态迁移 / 记账 / 失败收尾.

的兜底逻辑只在这里实现一次：任何未预期异常都必须落到终态。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import structlog

from agent_workbench.config import Settings
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.errors import RetryableTaskError
from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    AgentPhase,
    AgentStats,
    EventType,
    LLMResponse,
    TaskStatus,
)
from agent_workbench.core.state import State, StateMachine
from agent_workbench.observability.metrics import LLMMetrics

logger = structlog.get_logger()


class BudgetExceededError(Exception):
    pass


class MaxStepsError(Exception):
    pass


class ApprovalTimeoutError(Exception):
    pass


class RunContext:
    def __init__(  # noqa: PLR0913 -- 运行上下文依赖一并注入
        self,
        state: State,
        bus: MessageBus,
        settings: Settings,
        role: str = "supervisor",
        *,
        terminal_persist: Callable[[State], Awaitable[None]] | None = None,
        agent_ref: dict[str, Any] | None = None,
    ) -> None:
        self.state = state
        self._bus = bus
        self._settings = settings
        self._role = role
        # 自定义 Agent 引用（定义 id / 版本 / 名称）：随模型调用事件落审计载荷，
        # 让指标与回放能够区分使用了哪个 Agent 定义。
        self._agent_ref = dict(agent_ref) if agent_ref else None
        # 终态原子提交点：发终态事件前先经此回调落库（回调内部带重试）。
        # core 不依赖存储层，由服务层注入；未注入时退化为「事件先行 + finalizer 兜底」。
        self._terminal_persist = terminal_persist
        # 本上下文是否持有一笔未结算预留：reviewer/supervisor 直接 account（无 reserve），
        # 不得误释放并发 worker 的预留，否则步数门禁会少算在途调用。
        self._holds_reservation = False
        self._reserved_token_amount = 0

    async def _commit_status(self, status: TaskStatus) -> None:
        """状态落库（终态/中断共用）；落库耗尽重试只告警，finalizer 仍会兜底重试.

        用带目标状态的快照落库，内存状态在事件发布后才置位：publish 不出让
        事件循环，外部观察到终态时终态事件必已发布，SSE 不会悬等一个被取消
        打断的「半完成」终态。
        """
        if self._terminal_persist is None:
            return
        snapshot = self.state.model_copy(
            update={"task": self.state.task.model_copy(update={"status": status})}
        )
        try:
            await asyncio.shield(self._terminal_persist(snapshot))
        except Exception:  # noqa: BLE001 -- 终态事件仍要发布；持久化由 finalizer 兜底
            logger.critical(
                "state persistence failed before terminal event; finalize will retry",
                task_id=self.state.task.id,
                status=status.value,
            )

    async def _commit_terminal(self, status: TaskStatus) -> None:
        """终态先持久化再发事件（兼容旧调用名）."""
        await self._commit_status(status)

    async def transition(self, target: AgentPhase) -> None:
        machine = StateMachine(self.state.phase)
        previous = machine.transition(target)
        self.state.phase = target
        await self._bus.publish(
            self.state.task.id,
            EventType.STATE_TRANSITION,
            payload={"from": previous.value, "to": target.value},
        )

    async def begin(self, phase: AgentPhase = AgentPhase.RUNNING) -> None:
        await self.transition(phase)
        self.state.set_status(TaskStatus.RUNNING)
        await self._bus.publish(self.state.task.id, EventType.AGENT_STARTED, agent=self._role)

    async def reserve(self, agent: str, max_steps: int | None = None) -> None:
        """生成前原子预留一步，避免并发 worker 同时通过 steps 检查.

        真实 token 只有响应后才知道：按 budget_reservation_tokens 估算预占
        （不超过剩余预算），结算时按实际 usage 多退少补，防止并发调用合计超支。
        """
        limit = max_steps if max_steps is not None else self._settings.max_steps
        async with self.state._account_lock:
            if self.state.steps + self.state._reserved_steps >= limit:
                raise MaxStepsError("max steps reached")
            budget = self._settings.budget_tokens
            used = self.state.tokens_used
            reserved = self.state._reserved_tokens
            if used + reserved >= budget:
                await self._publish_budget_exceeded(agent, used + reserved)
                raise BudgetExceededError("token budget exceeded")
            estimate = max(
                1, min(self._settings.budget_reservation_tokens, budget - used - reserved)
            )
            self.state._reserved_steps += 1
            self.state._reserved_tokens += estimate
            self._holds_reservation = True
            self._reserved_token_amount = estimate

    async def release(self) -> None:
        """生成异常时释放未结算预留，不能让失败调用永久消耗步数."""
        async with self.state._account_lock:
            self._release_locked()

    def _release_locked(self) -> None:
        if not self._holds_reservation:
            return
        self._holds_reservation = False
        if self.state._reserved_steps > 0:
            self.state._reserved_steps -= 1
        amount = self._reserved_token_amount
        self._reserved_token_amount = 0
        if amount:
            self.state._reserved_tokens = max(0, self.state._reserved_tokens - amount)

    async def _publish_budget_exceeded(self, agent: str, projected: int) -> None:
        await self._bus.publish(
            self.state.task.id,
            EventType.BUDGET_EXCEEDED,
            agent=agent,
            payload={
                "tokens_used": projected,
                "budget_tokens": self._settings.budget_tokens,
            },
        )

    async def account(self, response: LLMResponse, agent: str) -> None:
        async with self.state._account_lock:
            self._release_locked()
            # 预算硬门禁按实际 usage 结算；并发响应造成的超支投影会完整记录在事件中。
            projected = self.state.tokens_used + response.tokens
            if projected >= self._settings.budget_tokens:
                await self._publish_budget_exceeded(agent, projected)
                raise BudgetExceededError("token budget exceeded")
            self.state.steps += 1
            self.state.tokens_used = projected
            # 全局计数之外，按 agent 记账（任务级预算语义不变）
            stats = self.state.agent_stats.setdefault(agent, AgentStats())
            stats.steps += 1
            stats.tokens += response.tokens
            step = self.state.steps
        # 每次经计量的模型调用都发审计事件（含 Supervisor/Reviewer 直接调用），
        # 供 /replay 覆盖全部模型调用；耗时与模型名由计量层 ContextVar 补齐。
        call = LLMMetrics.peek_last(self.state.task.id)
        payload: dict[str, Any] = {
            "step": step,
            "model": call.model if call is not None else None,
            "duration_ms": call.duration_ms if call is not None else None,
            "tokens": response.tokens,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "tool_calls": [c.name for c in response.tool_calls],
        }
        if self._agent_ref is not None:
            payload["agent_definition"] = self._agent_ref
        await self._bus.publish(
            self.state.task.id,
            EventType.MODEL_CALLED,
            agent=agent,
            payload=payload,
        )

    async def complete(self, output: str) -> None:
        if self.state.task.status in TERMINAL_TASK_STATUSES:
            logger.warning(
                "terminal state is immutable; completion ignored",
                task_id=self.state.task.id,
                status=self.state.task.status.value,
            )
            return
        self.state.final_output = output
        await self.transition(AgentPhase.COMPLETED)
        # 原子提交点：终态快照先落库（重试），再置内存终态并发布终态事件
        await self._commit_terminal(TaskStatus.COMPLETED)
        self.state.task.error_retryable = False
        self.state.set_status(TaskStatus.COMPLETED)
        await self._bus.publish(self.state.task.id, EventType.AGENT_COMPLETED, agent=self._role)
        payload: dict[str, Any] = {
            "output": output,
            # 双轴：事件显式携带两轴，前端/评测/审计不再从 status 反推质量
            "execution_status": self.state.task.status.value,
            "quality_status": self.state.task.quality_status.value,
        }
        if self.state.review is not None:
            payload["review_approved"] = self.state.review.approved
        if self._agent_ref is not None:
            payload["agent_definition"] = self._agent_ref
        await self._bus.publish(self.state.task.id, EventType.TASK_COMPLETED, payload=payload)

    async def fail(self, reason: str, *, retryable: bool = False) -> State:
        if self.state.task.status in TERMINAL_TASK_STATUSES:
            logger.warning(
                "terminal state is immutable; failure ignored",
                task_id=self.state.task.id,
                status=self.state.task.status.value,
                reason=reason,
            )
            return self.state
        self.state.error = reason
        self.state.task.error_retryable = retryable
        await self.transition(AgentPhase.FAILED)
        await self._commit_terminal(TaskStatus.FAILED)
        self.state.set_status(TaskStatus.FAILED)
        await self._bus.publish(
            self.state.task.id,
            EventType.AGENT_FAILED,
            agent=self._role,
            payload={"error": reason},
        )
        await self._bus.publish(
            self.state.task.id, EventType.TASK_FAILED, payload={"error": reason}
        )
        return self.state

    async def cancel(self) -> None:
        if self.state.task.status in TERMINAL_TASK_STATUSES:
            # 终态事件已由总线封口，迟到取消只能记 WARN 日志，不能再改写状态。
            logger.warning(
                "terminal state is immutable; cancellation ignored",
                task_id=self.state.task.id,
                status=self.state.task.status.value,
            )
            return
        if not self.state._user_cancel_requested:
            # 非用户主动取消（服务关闭 / 内部取消）：任务标记为 interrupted 并持久化，
            # 不发布 task.cancelled 终态事件，允许后续 resume 继续。
            await self._commit_status(TaskStatus.INTERRUPTED)
            self.state.set_status(TaskStatus.INTERRUPTED)
            self.state.phase = AgentPhase.PENDING
            return
        await self._commit_terminal(TaskStatus.CANCELLED)
        self.state.set_status(TaskStatus.CANCELLED)
        self.state.phase = AgentPhase.CANCELLED
        await self._bus.publish(self.state.task.id, EventType.TASK_CANCELLED)

    async def guard(self, body: Callable[[], Awaitable[None]]) -> State:
        try:
            await body()
            return self.state
        except asyncio.CancelledError:
            await self.cancel()
            raise
        except (BudgetExceededError, MaxStepsError, ApprovalTimeoutError) as exc:
            return await self.fail(str(exc))
        except Exception as exc:
            logger.exception("run failed", task_id=self.state.task.id)
            retryable = isinstance(exc, (RetryableTaskError, ConnectionError, TimeoutError))
            return await self.fail(f"{type(exc).__name__}: {exc}", retryable=retryable)
