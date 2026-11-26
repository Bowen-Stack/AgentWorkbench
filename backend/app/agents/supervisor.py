"""Supervisor 工作流（§5.4）：规划 → 派发 → 汇总 → 评审循环 → 定稿.

checkpoint 只由本工作流协程写（§5.2.3 单写者约定）；resume 时已完成
subtask 不重跑，未完成的从头重建（浏览器恢复语义 = 重新抓取）。
"""

from __future__ import annotations

import asyncio

from pydantic import ValidationError

from app.agents.prompts import SUPERVISOR_SYSTEM
from app.agents.reviewer import Reviewer
from app.config import Settings
from app.core.bus import MessageBus
from app.core.loop import ApprovalTimeoutError, BudgetExceededError, MaxStepsError
from app.core.models import AgentPhase, EventType, Message, Plan, TaskStatus
from app.core.registry import ToolRegistry
from app.core.scheduler import Scheduler
from app.core.state import State, StateMachine
from app.llm.provider import LLMProvider, LLMResponse
from app.memory.checkpoint import CheckpointStore
from app.memory.context import ContextProjector
from app.security.policy import ApprovalGate


class Supervisor:
    def __init__(  # noqa: PLR0913, PLR0917 -- ARCH-03 RunContext 收口后消除
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: MessageBus,
        settings: Settings,
        gate: ApprovalGate,
        scheduler: Scheduler,
        reviewer: Reviewer,
        checkpoint: CheckpointStore | None = None,
    ) -> None:
        self._provider = provider
        self._bus = bus
        self._settings = settings
        self._scheduler = scheduler
        self._reviewer = reviewer
        self._checkpoint = checkpoint
        self._gate = gate

    async def run(self, state: State, resume: bool = False) -> State:
        task_id = state.task.id
        try:
            machine = StateMachine(state.phase)
            if state.phase is AgentPhase.PENDING:
                await self._transition(state, machine, AgentPhase.PLANNING)
            state.set_status(TaskStatus.RUNNING)
            await self._bus.publish(task_id, EventType.AGENT_STARTED, agent="supervisor")

            if state.plan is None:
                view = ContextProjector.supervisor(state)
                view.append(Message(role="user", content="请输出任务拆解计划 JSON"))
                state.plan = await self._plan_with_retries(state, view)
                await self._save(state)
            if state.phase is not AgentPhase.RUNNING:
                machine = StateMachine(state.phase)
                await self._transition(state, machine, AgentPhase.RUNNING)

            done = {r.subtask_id for r in state.results}
            pending = [st for st in state.plan.subtasks if st.id not in done]
            if pending:
                state.results.extend(await self._scheduler.execute(state, pending))
                await self._save(state)

            draft = await self._aggregate(state)
            rounds = max(1, self._settings.review_max_rounds)
            for round_index in range(rounds):
                verdict = await self._reviewer.review(state, draft)
                if verdict.approved or round_index == rounds - 1:
                    break
                draft = await self._revise(state, draft, verdict.comments)

            state.final_output = draft
            machine = StateMachine(state.phase)
            await self._transition(state, machine, AgentPhase.COMPLETED)
            state.set_status(TaskStatus.COMPLETED)
            await self._bus.publish(task_id, EventType.AGENT_COMPLETED, agent="supervisor")
            await self._bus.publish(
                task_id, EventType.TASK_COMPLETED, payload={"output": state.final_output}
            )
            await self._save(state)
            return state
        except asyncio.CancelledError:
            state.set_status(TaskStatus.CANCELLED)
            state.phase = AgentPhase.CANCELLED
            await self._bus.publish(task_id, EventType.TASK_CANCELLED)
            raise
        except (BudgetExceededError, MaxStepsError, ApprovalTimeoutError) as exc:
            return await self._fail(state, str(exc))
        except Exception as exc:  # noqa: BLE001 -- 工作流边界：规划/评审解析失败一律转任务失败
            return await self._fail(state, f"{type(exc).__name__}: {exc}")

    async def _plan_with_retries(self, state: State, view: list[Message]) -> Plan:
        allowed = self._scheduler.workers
        last_error: Exception | None = None
        for _ in range(3):
            response = await self._provider.generate(view)
            await self._account(state, response)
            try:
                plan = Plan.model_validate_json(response.content or "")
                unknown = sorted({st.assignee for st in plan.subtasks} - allowed)
                if unknown:
                    raise ValueError(f"no worker registered for assignee(s): {', '.join(unknown)}")
                return plan
            except (ValidationError, ValueError) as exc:
                last_error = exc
                view.append(
                    Message(
                        role="user", content=f"计划不合法：{exc}。请重新输出符合契约的计划 JSON。"
                    )
                )
        raise ValueError(f"plan invalid after 3 attempts: {last_error}")

    async def _aggregate(self, state: State) -> str:
        view = ContextProjector.supervisor(state, include_content=True)
        view.append(
            Message(role="user", content="请基于以上结果撰写 Markdown 报告草稿（保留引用 URL）")
        )
        response = await self._provider.generate(view)
        await self._account(state, response)
        return response.content or ""

    async def _revise(self, state: State, draft: str, comments: str) -> str:
        messages = [
            Message(role="system", content=SUPERVISOR_SYSTEM),
            Message(role="user", content=f"报告草稿：\n{draft}"),
            Message(role="user", content=f"评审意见：\n{comments}"),
            Message(role="user", content="请输出修订后的 Markdown 草稿"),
        ]
        response = await self._provider.generate(messages)
        await self._account(state, response)
        return response.content or ""

    async def _account(self, state: State, response: LLMResponse) -> None:
        state.steps += 1
        state.tokens_used += response.tokens
        if state.tokens_used >= self._settings.budget_tokens:
            await self._bus.publish(
                state.task.id,
                EventType.BUDGET_EXCEEDED,
                agent="supervisor",
                payload={"tokens_used": state.tokens_used},
            )
            raise BudgetExceededError("token budget exceeded")

    async def _save(self, state: State) -> None:
        if self._checkpoint is not None:
            await self._checkpoint.save(state)

    async def _transition(self, state: State, machine: StateMachine, target: AgentPhase) -> None:
        previous = machine.transition(target)
        state.phase = target
        await self._bus.publish(
            state.task.id,
            EventType.STATE_TRANSITION,
            payload={"from": previous.value, "to": target.value},
        )

    async def _fail(self, state: State, reason: str) -> State:
        state.error = reason
        machine = StateMachine(state.phase)
        await self._transition(state, machine, AgentPhase.FAILED)
        state.set_status(TaskStatus.FAILED)
        await self._bus.publish(
            state.task.id, EventType.AGENT_FAILED, agent="supervisor", payload={"error": reason}
        )
        await self._bus.publish(state.task.id, EventType.TASK_FAILED, payload={"error": reason})
        return state
