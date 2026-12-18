"""L3 敏感动作审批：人在回路，fail-closed.

- 超时未决 = 拒绝（approval.timeout），任务转 FAILED
- 同一任务同时最多一个 pending approval：新请求到达时旧请求自动按拒绝处理
- pending 请求可落库并在重启后恢复；decide 以 deadline + Future 一次性完成为线性化点
"""

from __future__ import annotations

import asyncio
import time
from typing import Protocol

from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    AgentPhase,
    ApprovalRequest,
    ApprovalStatus,
    EventType,
    ToolCall,
)
from agent_workbench.core.state import State, StateMachine
from agent_workbench.security.redact import redact_payload as _redact

_WAIT_PENDING_TIMEOUT_S = 5.0


class ApprovalStore(Protocol):
    """审批持久化端口；由 memory.TaskRepository 实现，core 不反向依赖存储层."""

    async def save_approval(self, request: ApprovalRequest) -> None: ...

    async def delete_approval(self, approval_id: str) -> None: ...

    async def load_approvals(self) -> list[ApprovalRequest]: ...


class ApprovalGate:
    def __init__(
        self, bus: MessageBus, timeout_s: float, store: ApprovalStore | None = None
    ) -> None:
        self._bus = bus
        self._timeout_s = timeout_s
        self._store = store
        self._pending: dict[str, tuple[ApprovalRequest, asyncio.Future[ApprovalStatus]]] = {}
        self._pending_events: dict[str, asyncio.Event] = {}
        self._deadlines: dict[str, float] = {}
        self._operators: dict[str, str] = {}
        # L24：被顶替（而非用户决定）的 approval id 集合，用于审计事件 operator 写 "superseded"
        self._superseded: set[str] = set()

    def pending_request(self, task_id: str) -> ApprovalRequest | None:
        entry = self._pending.get(task_id)
        return entry[0] if entry else None

    async def restore(self) -> None:
        """进程重启后把未决审批恢复为 pending，并重建可决策的 Future."""
        if self._store is None:
            return
        for request in await self._store.load_approvals():
            if request.task_id in self._pending:
                continue
            future: asyncio.Future[ApprovalStatus] = asyncio.get_running_loop().create_future()
            self._pending[request.task_id] = (request, future)
            self._deadlines[request.id] = time.monotonic() + self._timeout_s
            self._pending_events.setdefault(request.task_id, asyncio.Event()).set()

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
        future: asyncio.Future[ApprovalStatus] = asyncio.get_running_loop().create_future()
        self._pending[task_id] = (request, future)
        self._deadlines[request.id] = time.monotonic() + self._timeout_s
        self._pending_events.setdefault(task_id, asyncio.Event()).set()
        if self._store is not None:
            await self._store.save_approval(request)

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
            try:
                status = await asyncio.wait_for(asyncio.shield(future), self._timeout_s)
            except TimeoutError:
                status = "timeout"
            if status == "timeout":
                await self._bus.publish(
                    task_id,
                    EventType.APPROVAL_TIMEOUT,
                    agent=agent,
                    payload={"approval_id": request.id, "name": call.name, "operator": "timeout"},
                )
            else:
                # L24：被顶替的审批其决定非用户作出，审计 operator 应写 "superseded"
                operator = (
                    "superseded"
                    if request.id in self._superseded
                    else self._operators.get(request.id, "user")
                )
                await self._bus.publish(
                    task_id,
                    EventType.APPROVAL_DECIDED,
                    agent=agent,
                    payload={
                        "approval_id": request.id,
                        "name": call.name,
                        "decision": status,
                        "operator": operator,
                    },
                )
        finally:
            self._superseded.discard(request.id)
            self._operators.pop(request.id, None)
            self._deadlines.pop(request.id, None)
            entry = self._pending.get(task_id)
            if entry is not None and entry[0].id == request.id:
                del self._pending[task_id]
                # L3：仅清空事件槽（不删除键），避免并发时序下误删后续请求的事件；
                # 键的最终回收由 _supersede 在下一次 request 时完成。
                self._pending_events.get(task_id, asyncio.Event()).clear()
            if self._store is not None:
                await asyncio.shield(self._store.delete_approval(request.id))

        call.approval = status
        if task_id not in self._pending and state.phase is AgentPhase.WAITING_APPROVAL:
            await self._transition(state, AgentPhase.RUNNING)
        return status

    def decide(
        self,
        task_id: str,
        approval_id: str,
        approved: bool,
        operator: str = "user",
    ) -> bool:
        entry = self._pending.get(task_id)
        if entry is None or entry[0].id != approval_id:
            return False
        future = entry[1]
        if future.done():
            return False
        deadline = self._deadlines.get(approval_id, 0.0)
        if time.monotonic() >= deadline:
            # 与 request 的超时分支共用同一状态值；迟到 decide 不假报成功。
            future.set_result("timeout")
            return False
        self._operators[approval_id] = operator
        future.set_result("approved" if approved else "rejected")
        return True

    async def _supersede(self, task_id: str) -> None:
        entry = self._pending.pop(task_id, None)
        if entry is not None:
            old = entry[0]
            if not entry[1].done():
                # L24：标记为被顶替，使旧 request 的审计事件 operator 正确记 "superseded"
                self._superseded.add(old.id)
                entry[1].set_result("rejected")
            # 被顶替请求的 deadline/operator 随之失效；重启恢复的请求没有活跃
            # request() 协程做 finally 清理，其落库行必须在这里删除，否则永久残留。
            self._deadlines.pop(old.id, None)
            self._operators.pop(old.id, None)
            if self._store is not None:
                await self._store.delete_approval(old.id)
        # L3 说明：_pending_events 的键不复用会破坏 wait_pending 的「同一 Event 对象
        # set/clear 复用」语义（并发等待者持有旧引用，删除后新 set 到新对象导致永久等待），
        # 故这里只 clear 不 del。每任务一个 Event 对象的内存占用有界且可忽略。
        self._pending_events.get(task_id, asyncio.Event()).clear()

    def cleanup_task(self, task_id: str) -> None:
        """任务删除时清理关联的 Event 对象，防止长生命周期进程内存累积."""
        entry = self._pending.pop(task_id, None)
        if entry is not None:
            self._deadlines.pop(entry[0].id, None)
            self._operators.pop(entry[0].id, None)
        self._pending_events.pop(task_id, None)

    async def _transition(self, state: State, target: AgentPhase) -> None:
        machine = StateMachine(state.phase)
        previous = machine.transition(target)
        state.phase = target
        await self._bus.publish(
            state.task.id,
            EventType.STATE_TRANSITION,
            payload={"from": previous.value, "to": target.value},
        )
