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
from agent_workbench.core.models import AgentPhase, AgentStats, EventType, LLMResponse, TaskStatus
from agent_workbench.core.state import State, StateMachine

logger = structlog.get_logger()


class BudgetExceededError(Exception):
    pass


class MaxStepsError(Exception):
    pass


class ApprovalTimeoutError(Exception):
    pass


class RunContext:
    def __init__(
        self, state: State, bus: MessageBus, settings: Settings, role: str = "supervisor"
    ) -> None:
        self.state = state
        self._bus = bus
        self._settings = settings
        self._role = role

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

    async def account(self, response: LLMResponse, agent: str) -> None:
        # 预算硬门禁先判后记：超限响应不写入 tokens/steps 计数，账面用量永不溢出预算；
        # 事件里的 tokens_used 是「本次响应若计入将达到的用量」，便于告警定位。
        projected = self.state.tokens_used + response.tokens
        if projected >= self._settings.budget_tokens:
            await self._bus.publish(
                self.state.task.id,
                EventType.BUDGET_EXCEEDED,
                agent=agent,
                payload={
                    "tokens_used": projected,
                    "budget_tokens": self._settings.budget_tokens,
                },
            )
            raise BudgetExceededError("token budget exceeded")
        self.state.steps += 1
        self.state.tokens_used = projected
        # 全局计数之外，按 agent 记账（任务级预算语义不变）
        stats = self.state.agent_stats.setdefault(agent, AgentStats())
        stats.steps += 1
        stats.tokens += response.tokens

    async def complete(self, output: str) -> None:
        self.state.final_output = output
        await self.transition(AgentPhase.COMPLETED)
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
        await self._bus.publish(self.state.task.id, EventType.TASK_COMPLETED, payload=payload)

    async def fail(self, reason: str) -> State:
        self.state.error = reason
        await self.transition(AgentPhase.FAILED)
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
            return await self.fail(f"{type(exc).__name__}: {exc}")
