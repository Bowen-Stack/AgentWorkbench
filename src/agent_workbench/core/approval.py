"""L3 敏感动作审批：人在回路，fail-closed.

- 超时未决 = 拒绝（approval.timeout），任务转 FAILED
- 同一任务允许多个 pending approval 并存，按 approval_id（请求标识）区分；
  批准/拒绝只作用于指定项，互不顶替
- pending 请求可落库并在重启后恢复；decide 以 deadline + Future 一次性完成为线性化点
- 重启后只恢复属于活跃任务的审批；已中断任务的残留审批直接清理，续跑时重新发起
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from dataclasses import dataclass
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


@dataclass
class _PendingApproval:
    task_id: str
    request: ApprovalRequest
    future: asyncio.Future[ApprovalStatus]


class ApprovalGate:
    def __init__(
        self, bus: MessageBus, timeout_s: float, store: ApprovalStore | None = None
    ) -> None:
        self._bus = bus
        self._timeout_s = timeout_s
        self._store = store
        # approval_id -> pending 项：同一任务多个高风险调用可并发等待审批
        self._pending: dict[str, _PendingApproval] = {}
        self._pending_events: dict[str, asyncio.Event] = {}
        self._deadlines: dict[str, float] = {}
        self._operators: dict[str, str] = {}

    def pending_requests(self, task_id: str) -> list[ApprovalRequest]:
        return [entry.request for entry in self._pending.values() if entry.task_id == task_id]

    def pending_request(self, task_id: str) -> ApprovalRequest | None:
        for entry in self._pending.values():
            if entry.task_id == task_id:
                return entry.request
        return None

    def has_pending(self, task_id: str) -> bool:
        return any(entry.task_id == task_id for entry in self._pending.values())

    def pending_count(self, task_ids: set[str] | None = None) -> int:
        """当前等待审批的请求数（可选按任务集合过滤，供用户维度指标暴露）."""
        if task_ids is None:
            return len(self._pending)
        return sum(1 for entry in self._pending.values() if entry.task_id in task_ids)

    async def restore(self, active_task_ids: Iterable[str] = ()) -> None:
        """进程重启后只恢复属于活跃任务的未决审批，并清理其余残留记录."""
        if self._store is None:
            return
        active = set(active_task_ids)
        for request in await self._store.load_approvals():
            if request.id in self._pending:
                continue
            if request.task_id not in active:
                # 已中断/已结束任务不再接受批准：删除残留行，续跑时重新发起审批
                await self._store.delete_approval(request.id)
                continue
            future: asyncio.Future[ApprovalStatus] = asyncio.get_running_loop().create_future()
            self._pending[request.id] = _PendingApproval(request.task_id, request, future)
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
        request = ApprovalRequest(task_id=task_id, tool_call=call)
        future: asyncio.Future[ApprovalStatus] = asyncio.get_running_loop().create_future()
        self._pending[request.id] = _PendingApproval(task_id, request, future)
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
                # 审批超时秒数，前端据此显示准确倒计时
                "timeout_s": self._timeout_s,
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
                operator = self._operators.get(request.id, "user")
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
            self._operators.pop(request.id, None)
            self._deadlines.pop(request.id, None)
            self._pending.pop(request.id, None)
            if not future.done():
                future.cancel()
            if not self.has_pending(task_id):
                # 仅清空事件槽（不删除键），保持 wait_pending 的 Event 对象复用语义
                self._pending_events.get(task_id, asyncio.Event()).clear()
            if self._store is not None:
                await asyncio.shield(self._store.delete_approval(request.id))

        call.approval = status
        if not self.has_pending(task_id) and state.phase is AgentPhase.WAITING_APPROVAL:
            await self._transition(state, AgentPhase.RUNNING)
        return status

    def decide(
        self,
        task_id: str,
        approval_id: str,
        approved: bool,
        operator: str = "user",
    ) -> bool:
        entry = self._pending.get(approval_id)
        if entry is None or entry.task_id != task_id:
            return False
        future = entry.future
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

    async def discard_task(self, task_id: str) -> None:
        """丢弃指定任务的全部待审批项及持久化残留（中断/删除时调用）."""
        pending_ids = [aid for aid, entry in self._pending.items() if entry.task_id == task_id]
        for approval_id in pending_ids:
            entry = self._pending.pop(approval_id)
            self._deadlines.pop(approval_id, None)
            self._operators.pop(approval_id, None)
            if not entry.future.done():
                entry.future.cancel()
            if self._store is not None:
                await self._store.delete_approval(approval_id)
        self._pending_events.pop(task_id, None)
        if self._store is not None:
            for request in await self._store.load_approvals():
                if request.task_id == task_id:
                    await self._store.delete_approval(request.id)

    def cleanup_task(self, task_id: str) -> None:
        """任务删除时清理关联的 Event 对象，防止长生命周期进程内存累积."""
        for approval_id in [
            aid for aid, entry in self._pending.items() if entry.task_id == task_id
        ]:
            entry = self._pending.pop(approval_id)
            self._deadlines.pop(approval_id, None)
            self._operators.pop(approval_id, None)
            if not entry.future.done():
                entry.future.cancel()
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
