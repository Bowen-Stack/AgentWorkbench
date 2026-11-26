"""L3 敏感动作审批（§5.2.2 / §9.2）：人在回路，fail-closed.

- 超时未决 = 拒绝（approval.timeout），任务转 FAILED
- 同一任务同时最多一个 pending approval：新请求到达时旧请求自动按拒绝处理
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from app.core.bus import MessageBus
from app.core.models import (
    AgentPhase,
    ApprovalRequest,
    ApprovalStatus,
    EventType,
    ToolCall,
)
from app.core.state import State, StateMachine

_SECRET_KEY_RE = re.compile(r"key|token|secret|password|credential", re.IGNORECASE)
_MAX_ARG_CHARS = 4000
_WAIT_PENDING_TIMEOUT_S = 5.0


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: "***redacted***" if _SECRET_KEY_RE.search(str(k)) else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and len(value) > _MAX_ARG_CHARS:
        return value[:_MAX_ARG_CHARS] + f"…[truncated, total {len(value)} chars]"
    return value


class ApprovalGate:
    def __init__(self, bus: MessageBus, timeout_s: float) -> None:
        self._bus = bus
        self._timeout_s = timeout_s
        self._pending: dict[str, tuple[ApprovalRequest, asyncio.Future[bool]]] = {}
        self._pending_events: dict[str, asyncio.Event] = {}

    def pending_request(self, task_id: str) -> ApprovalRequest | None:
        entry = self._pending.get(task_id)
        return entry[0] if entry else None

    async def wait_pending(self, task_id: str) -> ApprovalRequest:
        event = self._pending_events.setdefault(task_id, asyncio.Event())
        await asyncio.wait_for(event.wait(), _WAIT_PENDING_TIMEOUT_S)
        request = self.pending_request(task_id)
        if request is None:
            raise RuntimeError(f"no pending approval for {task_id}")
        return request

    async def request(self, state: State, call: ToolCall, agent: str) -> ApprovalStatus:
        task_id = state.task.id
        await self._supersede(task_id)

        request = ApprovalRequest(task_id=task_id, tool_call=call)
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[task_id] = (request, future)
        self._pending_events.setdefault(task_id, asyncio.Event()).set()

        if state.phase is AgentPhase.RUNNING:
            await self._transition(state, AgentPhase.WAITING_APPROVAL)
        call.approval = "pending"
        await self._bus.publish(
            task_id,
            EventType.APPROVAL_REQUIRED,
            agent=agent,
            payload={
                "approval_id": request.id,
                "tool_call_id": call.id,
                "name": call.name,
                "risk_level": call.risk_level,
                "arguments": _redact(call.arguments),
            },
        )

        try:
            approved = await asyncio.wait_for(asyncio.shield(future), self._timeout_s)
            status: ApprovalStatus = "approved" if approved else "rejected"
            await self._bus.publish(
                task_id,
                EventType.APPROVAL_DECIDED,
                agent=agent,
                payload={
                    "approval_id": request.id,
                    "name": call.name,
                    "decision": status,
                    "operator": "user",
                },
            )
        except TimeoutError:
            status = "timeout"
            await self._bus.publish(
                task_id,
                EventType.APPROVAL_TIMEOUT,
                agent=agent,
                payload={"approval_id": request.id, "name": call.name},
            )
        finally:
            entry = self._pending.get(task_id)
            if entry is not None and entry[0].id == request.id:
                del self._pending[task_id]
                self._pending_events.get(task_id, asyncio.Event()).clear()

        call.approval = status
        if (
            status != "timeout"
            and task_id not in self._pending
            and state.phase is AgentPhase.WAITING_APPROVAL
        ):
            await self._transition(state, AgentPhase.RUNNING)
        return status

    def decide(self, task_id: str, approval_id: str, approved: bool) -> bool:
        entry = self._pending.get(task_id)
        if entry is None or entry[0].id != approval_id:
            return False
        future = entry[1]
        if not future.done():
            future.set_result(approved)
        return True

    async def _supersede(self, task_id: str) -> None:
        entry = self._pending.pop(task_id, None)
        if entry is not None and not entry[1].done():
            entry[1].set_result(False)
        self._pending_events.get(task_id, asyncio.Event()).clear()

    async def _transition(self, state: State, target: AgentPhase) -> None:
        machine = StateMachine(state.phase)
        previous = machine.transition(target)
        state.phase = target
        await self._bus.publish(
            state.task.id,
            EventType.STATE_TRANSITION,
            payload={"from": previous.value, "to": target.value},
        )
