"""Reviewer：事实核对 + 引用回访校验（只读浏览器）+ 结构化评审结论."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from pydantic import ValidationError

from agent_workbench.agents.context import ContextProjector
from agent_workbench.agents.custom import persist_memory_summary, recall_memory_messages
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner
from agent_workbench.core.models import EventType, Message, ReviewVerdict
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.state import State
from agent_workbench.llm.provider import LLMProvider, extract_json_object

if TYPE_CHECKING:
    from agent_workbench.memory.longterm import LongTermMemory


class ReviewerProtocol(Protocol):
    """质量轴评审器协议：生产用 Reviewer（LLM），评测用 DeterministicReviewer（机械判据）。"""

    async def review(self, state: State, draft: str) -> ReviewVerdict: ...


class Reviewer:
    def __init__(  # noqa: PLR0913 -- 自定义 Agent 覆盖项与基础依赖一并注入
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: MessageBus,
        settings: Settings,
        gate: ApprovalGate,
        *,
        system_prompt: str | None = None,
        allowed_tools: frozenset[str] | None = None,
        agent_ref: dict[str, Any] | None = None,
        step_limit: int | None = None,
        token_budget: int | None = None,
        memory: LongTermMemory | None = None,
    ) -> None:
        self._provider = provider
        # M11：reviewer 属研究模式，用更大的 research_max_steps 上限
        self._runner = AgentRunner(
            provider,
            registry,
            bus,
            settings,
            gate,
            "reviewer",
            max_steps=settings.research_max_steps,
            allowed_tools=allowed_tools,
            agent_ref=agent_ref,
            step_limit=step_limit,
            token_budget=token_budget,
        )
        self._bus = bus
        self._system_prompt = system_prompt
        self._agent_ref = dict(agent_ref) if agent_ref else None
        self._memory = memory

    def _payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._agent_ref is not None:
            return {**payload, "agent_definition": self._agent_ref}
        return payload

    async def review(self, state: State, draft: str) -> ReviewVerdict:
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_STARTED,
            agent="reviewer",
            payload=self._payload({}),
        )
        messages = ContextProjector.reviewer(state, draft, self._system_prompt)
        if self._memory is not None:
            messages = [
                *messages,
                *(await recall_memory_messages(self._memory, state.task.goal)),
            ]
        comments = await self._runner.run(state, messages, "reviewer")
        messages.append(Message(role="assistant", content=comments))
        messages.append(
            Message(role="user", content='请输出评审结论 JSON：{"approved": bool, "comments": str}')
        )
        await self._runner.precheck(state, messages, "reviewer")
        response = await self._provider.generate(messages)
        await self._runner.account(state, response, "reviewer")
        try:
            verdict = ReviewVerdict.model_validate_json(extract_json_object(response.content or ""))
        except ValidationError:
            messages.append(Message(role="assistant", content=response.content or ""))
            messages.append(
                Message(
                    role="user",
                    content="评审结论 JSON 不合法。请只输出一个 JSON 对象："
                    '{"approved": bool, "comments": str}',
                )
            )
            await self._runner.precheck(state, messages, "reviewer")
            response = await self._provider.generate(messages)
            await self._runner.account(state, response, "reviewer")
            verdict = ReviewVerdict.model_validate_json(extract_json_object(response.content or ""))
        if self._memory is not None:
            await persist_memory_summary(
                self._memory,
                state,
                "reviewer",
                comments,
                tags=["review_conclusion"],
            )
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_COMPLETED,
            agent="reviewer",
            payload=self._payload({"approved": verdict.approved}),
        )
        return verdict
