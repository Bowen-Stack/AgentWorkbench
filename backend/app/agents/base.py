"""WorkerAgent 基类：子任务级工具循环 → Result（§8.3）.

worker 的消息史是局部视图（ContextProjector 裁剪），不写入 State.messages
（那里只保留 Supervisor 决策链）；共享的只有 steps/tokens 预算计数。
"""

from __future__ import annotations

from typing import ClassVar

from app.config import Settings
from app.core.bus import MessageBus
from app.core.loop import AgentRunner
from app.core.models import Citation, EventType, Message, Result, SubTask
from app.core.registry import ToolRegistry
from app.core.state import State
from app.llm.provider import LLMProvider
from app.memory.context import ContextProjector
from app.security.policy import ApprovalGate


class WorkerAgent:
    role: ClassVar[str] = ""

    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: MessageBus,
        settings: Settings,
        gate: ApprovalGate,
    ) -> None:
        self._runner = AgentRunner(provider, registry, bus, settings, gate, self.role)
        self._bus = bus

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_STARTED,
            agent=self.role,
            payload={"subtask_id": subtask.id},
        )
        messages = ContextProjector.worker(state, subtask)
        content = await self._runner.run(state, messages, self.role)
        result = Result(
            subtask_id=subtask.id,
            agent=self.role,
            summary=content[:200],
            content=content,
            citations=self._collect_citations(messages),
        )
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_COMPLETED,
            agent=self.role,
            payload={"subtask_id": subtask.id},
        )
        return result

    @staticmethod
    def _collect_citations(messages: list[Message]) -> list[Citation]:
        tool_results = {m.tool_call_id: m.content for m in messages if m.role == "tool"}
        citations = []
        for message in messages:
            for call in message.tool_calls or []:
                if call.name == "browser.fetch_page" and call.result is not None:
                    citations.append(
                        Citation(
                            url=str(call.arguments.get("url", "")),
                            excerpt=tool_results.get(call.id, "")[:200],
                        )
                    )
        return citations
