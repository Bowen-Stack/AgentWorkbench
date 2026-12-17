"""Reviewer：事实核对 + 引用回访校验（只读浏览器）+ 结构化评审结论."""

from __future__ import annotations

from typing import Protocol

from pydantic import ValidationError

from agent_workbench.agents.context import ContextProjector
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner
from agent_workbench.core.models import EventType, Message, ReviewVerdict
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.state import State
from agent_workbench.llm.provider import LLMProvider, extract_json_object


class ReviewerProtocol(Protocol):
    """质量轴评审器协议：生产用 Reviewer（LLM），评测用 DeterministicReviewer（机械判据）。"""

    async def review(self, state: State, draft: str) -> ReviewVerdict: ...


class Reviewer:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: MessageBus,
        settings: Settings,
        gate: ApprovalGate,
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
        )
        self._bus = bus

    async def review(self, state: State, draft: str) -> ReviewVerdict:
        await self._bus.publish(state.task.id, EventType.AGENT_STARTED, agent="reviewer")
        messages = ContextProjector.reviewer(state, draft)
        comments = await self._runner.run(state, messages, "reviewer")
        messages.append(Message(role="assistant", content=comments))
        messages.append(
            Message(role="user", content='请输出评审结论 JSON：{"approved": bool, "comments": str}')
        )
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
            response = await self._provider.generate(messages)
            await self._runner.account(state, response, "reviewer")
            verdict = ReviewVerdict.model_validate_json(extract_json_object(response.content or ""))
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_COMPLETED,
            agent="reviewer",
            payload={"approved": verdict.approved},
        )
        return verdict
