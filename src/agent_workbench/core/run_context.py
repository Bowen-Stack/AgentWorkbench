"""RunContext：两个编排器共用的状态迁移 / 记账 / 失败收尾.

的兜底逻辑只在这里实现一次：任何未预期异常都必须落到终态。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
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
    Message,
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


def _estimate_text_tokens(text: str) -> int:
    """粗略估算文本 token：CJK 字符按 1 token，其余按 4 字符 1 token."""
    if not text:
        return 0
    wide = sum(1 for char in text if "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff")
    narrow = len(text) - wide
    return wide + (narrow + 3) // 4


def estimate_message_tokens(messages: Sequence[Message]) -> int:
    """按消息内容估算输入 token（含角色帧与工具调用参数），不调用真实 tokenizer."""
    total = 0
    for message in messages:
        total += 4
        total += _estimate_text_tokens(message.content or "")
        for call in message.tool_calls or []:
            total += 8
            total += _estimate_text_tokens(call.name)
            arguments = json.dumps(call.arguments, ensure_ascii=False, sort_keys=True, default=str)
            total += _estimate_text_tokens(arguments)
    return max(1, total)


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

    def _output_token_estimate(self, max_output_tokens: int | None) -> int:
        if max_output_tokens is not None:
            return max(1, max_output_tokens)
        if self._settings.llm_max_tokens is not None:
            return max(1, self._settings.llm_max_tokens)
        return max(1, self._settings.budget_reservation_tokens)

    def estimate_call_tokens(
        self, messages: Sequence[Message], max_output_tokens: int | None = None
    ) -> int:
        """发起调用前的预算估算：输入消息 + 最大输出 token."""
        return estimate_message_tokens(messages) + self._output_token_estimate(max_output_tokens)

    async def _check_call_budget_locked(
        self, agent: str, estimate: int | None, token_budget: int | None
    ) -> None:
        budget = self._settings.budget_tokens
        used = self.state.tokens_used
        reserved = self.state._reserved_tokens
        if used + reserved >= budget:
            await self._publish_budget_exceeded(agent, used + reserved)
            raise BudgetExceededError("token budget exceeded")
        if estimate is not None:
            projected = used + reserved + estimate
            if projected >= budget:
                await self._publish_budget_exceeded(agent, projected)
                raise BudgetExceededError("token budget exceeded")
        if token_budget is not None:
            stats = self.state.agent_stats.get(agent)
            role_used = stats.tokens if stats is not None else 0
            role_projected = role_used + (estimate if estimate is not None else 0)
            if role_projected >= token_budget:
                await self._publish_budget_exceeded(
                    agent, role_projected, budget_tokens=token_budget
                )
                raise BudgetExceededError("token budget exceeded")

    async def reserve(
        self,
        agent: str,
        max_steps: int | None = None,
        *,
        messages: Sequence[Message] | None = None,
        max_output_tokens: int | None = None,
        token_budget: int | None = None,
    ) -> None:
        """生成前原子预留一步，避免并发 worker 同时通过 steps 检查.

        真实 token 只有响应后才知道：有消息时按「输入 + 最大输出」估算并预占，
        没有消息时退回 budget_reservation_tokens 估算预占；预估会超出剩余预算时
        在调用前直接按预算耗尽处理。结算时按实际 usage 多退少补。
        """
        limit = max_steps if max_steps is not None else self._settings.max_steps
        estimate = (
            self.estimate_call_tokens(messages, max_output_tokens) if messages is not None else None
        )
        async with self.state._account_lock:
            if self.state.steps + self.state._reserved_steps >= limit:
                raise MaxStepsError("max steps reached")
            await self._check_call_budget_locked(agent, estimate, token_budget)
            budget = self._settings.budget_tokens
            if estimate is not None:
                amount = estimate
            else:
                remaining = budget - self.state.tokens_used - self.state._reserved_tokens
                amount = max(1, min(self._settings.budget_reservation_tokens, remaining))
            self.state._reserved_steps += 1
            self.state._reserved_tokens += amount
            self._holds_reservation = True
            self._reserved_token_amount = amount

    async def precheck_call(
        self,
        agent: str,
        messages: Sequence[Message],
        *,
        max_output_tokens: int | None = None,
        token_budget: int | None = None,
    ) -> None:
        """不经步数预留的直接模型调用（supervisor / reviewer 汇总）前做预算预估."""
        estimate = self.estimate_call_tokens(messages, max_output_tokens)
        async with self.state._account_lock:
            await self._check_call_budget_locked(agent, estimate, token_budget)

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

    async def _publish_budget_exceeded(
        self, agent: str, projected: int, *, budget_tokens: int | None = None
    ) -> None:
        budget = budget_tokens if budget_tokens is not None else self._settings.budget_tokens
        await self._bus.publish(
            self.state.task.id,
            EventType.BUDGET_EXCEEDED,
            agent=agent,
            payload={
                "tokens_used": projected,
                "budget_tokens": budget,
            },
        )

    async def account(
        self,
        response: LLMResponse,
        agent: str,
        *,
        token_budget: int | None = None,
    ) -> None:
        async with self.state._account_lock:
            self._release_locked()
            # 预算硬门禁按实际 usage 结算；超限响应不落账，避免明显超支。
            projected = self.state.tokens_used + response.tokens
            if projected >= self._settings.budget_tokens:
                await self._publish_budget_exceeded(agent, projected)
                raise BudgetExceededError("token budget exceeded")
            existing = self.state.agent_stats.get(agent)
            role_projected = (existing.tokens if existing is not None else 0) + response.tokens
            if token_budget is not None and role_projected >= token_budget:
                await self._publish_budget_exceeded(
                    agent, role_projected, budget_tokens=token_budget
                )
                raise BudgetExceededError("token budget exceeded")
            self.state.steps += 1
            self.state.tokens_used = projected
            # 全局计数之外，按 agent 记账（任务级预算语义不变）
            stats = self.state.agent_stats.setdefault(agent, AgentStats())
            stats.steps += 1
            stats.tokens = role_projected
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
