"""WorkerAgent 基类：子任务级工具循环 → Result.

worker 的消息史是局部视图（ContextProjector 裁剪），不写入 State.messages
（那里只保留 Supervisor 决策链）；共享的是任务级 steps/tokens 预算计数，
按 agent 的用量另记 State.agent_stats。
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any, ClassVar

from agent_workbench.agents.context import ContextProjector
from agent_workbench.agents.custom import (
    persist_memory_summary,
    recall_memory_messages,
)
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner
from agent_workbench.core.models import Citation, EventType, Message, Result, SubTask
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.state import State
from agent_workbench.llm.provider import LLMProvider

if TYPE_CHECKING:
    from agent_workbench.memory.longterm import LongTermMemory


class WorkerAgent:
    role: ClassVar[str] = ""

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
        # M11：worker 属研究模式，用更大的 research_max_steps 上限
        self._runner = AgentRunner(
            provider,
            registry,
            bus,
            settings,
            gate,
            self.role,
            max_steps=settings.research_max_steps,
            allowed_tools=allowed_tools,
            agent_ref=agent_ref,
            step_limit=step_limit,
            token_budget=token_budget,
        )
        self._bus = bus
        self._artifacts_dir = settings.artifacts_dir
        self._system_prompt = system_prompt
        self._agent_ref = dict(agent_ref) if agent_ref else None
        self._memory = memory

    def _payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._agent_ref is not None:
            return {**payload, "agent_definition": self._agent_ref}
        return payload

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_STARTED,
            agent=self.role,
            payload=self._payload({"subtask_id": subtask.id}),
        )
        messages = ContextProjector.worker(state, subtask, self._system_prompt)
        if self._memory is not None:
            messages = [
                *messages,
                *(await recall_memory_messages(self._memory, state.task.goal)),
            ]
        content = await self._runner.run(state, messages, self.role)
        result = Result(
            subtask_id=subtask.id,
            agent=self.role,
            summary=content[:200],
            content=content,
            citations=self._collect_citations(messages),
        )
        if self._memory is not None:
            await persist_memory_summary(
                self._memory, state, self.role, content, tags=["subtask_conclusion"]
            )
        await self._bus.publish(
            state.task.id,
            EventType.AGENT_COMPLETED,
            agent=self.role,
            payload=self._payload({"subtask_id": subtask.id}),
        )
        return result

    @staticmethod
    def _unwrap_frame(text: str) -> str:
        if text.startswith("<untrusted_source"):
            body = text.split("\n", 1)[-1]
            if body.endswith("\n</untrusted_source>"):
                body = body[: -len("\n</untrusted_source>")]
            return html.unescape(body)
        return html.unescape(text)

    @staticmethod
    def _collect_citations(messages: list[Message]) -> list[Citation]:
        tool_results = {m.tool_call_id: m.content for m in messages if m.role == "tool"}
        citations: list[Citation] = []
        seen: set[tuple[str, str]] = set()
        for message in messages:
            for call in message.tool_calls or []:
                if call.name not in {"browser.fetch_page", "browser.extract"}:
                    continue
                if call.result is None:
                    continue
                excerpt = WorkerAgent._unwrap_frame(tool_results.get(call.id, ""))[:200]
                url = str(call.arguments.get("url", ""))
                # 无摘录=无证据，不构成引用；同页重复抓取不重复计源
                if not excerpt.strip() or (url, excerpt) in seen:
                    continue
                seen.add((url, excerpt))
                selector = (
                    str(call.arguments.get("selector"))
                    if call.name == "browser.extract" and call.arguments.get("selector")
                    else None
                )
                citations.append(Citation(url=url, excerpt=excerpt, selector=selector))
        return citations
