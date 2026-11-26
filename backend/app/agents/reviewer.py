"""Reviewer：事实核对 + 引用回访校验（只读浏览器）+ 结构化评审结论."""

from __future__ import annotations

from pydantic import ValidationError

from app.agents.context import ContextProjector
from app.config import Settings
from app.core.approval import ApprovalGate
from app.core.bus import MessageBus
from app.core.loop import AgentRunner
from app.core.models import EventType, Message, ReviewVerdict
from app.core.registry import ToolRegistry
from app.core.state import State
from app.llm.provider import LLMProvider, extract_json_object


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
        self._runner = AgentRunner(provider, registry, bus, settings, gate, "reviewer")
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
