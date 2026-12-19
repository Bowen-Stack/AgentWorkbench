"""State + 状态机：状态迁移全部显式校验，非法迁移抛错."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field, PrivateAttr

from agent_workbench.core.models import (
    AgentPhase,
    AgentStats,
    Message,
    Plan,
    ReplanRecord,
    Result,
    ReviewRecord,
    Task,
    TaskStatus,
    utcnow,
)


class IllegalTransitionError(Exception):
    def __init__(self, src: AgentPhase, dst: AgentPhase) -> None:
        super().__init__(f"illegal transition: {src.value} -> {dst.value}")
        self.src = src
        self.dst = dst


_TRANSITIONS: dict[AgentPhase, frozenset[AgentPhase]] = {
    AgentPhase.PENDING: frozenset({AgentPhase.PLANNING, AgentPhase.RUNNING, AgentPhase.CANCELLED}),
    AgentPhase.PLANNING: frozenset({AgentPhase.RUNNING, AgentPhase.FAILED, AgentPhase.CANCELLED}),
    AgentPhase.RUNNING: frozenset(
        {
            AgentPhase.WAITING_APPROVAL,
            AgentPhase.COMPLETED,
            AgentPhase.FAILED,
            AgentPhase.CANCELLED,
        }
    ),
    AgentPhase.WAITING_APPROVAL: frozenset(
        {AgentPhase.RUNNING, AgentPhase.FAILED, AgentPhase.CANCELLED}
    ),
    AgentPhase.COMPLETED: frozenset(),
    AgentPhase.FAILED: frozenset({AgentPhase.RUNNING}),
    AgentPhase.CANCELLED: frozenset(),
}


class StateMachine:
    def __init__(self, phase: AgentPhase = AgentPhase.PENDING) -> None:
        self.phase = phase

    def can_transition(self, target: AgentPhase) -> bool:
        return target in _TRANSITIONS[self.phase]

    def transition(self, target: AgentPhase) -> AgentPhase:
        if not self.can_transition(target):
            raise IllegalTransitionError(self.phase, target)
        previous = self.phase
        self.phase = target
        return previous


class State(BaseModel):
    """共享执行上下文：只含协议数据，运行时句柄不进 State."""

    task: Task
    phase: AgentPhase = AgentPhase.PENDING
    plan: Plan | None = None
    results: list[Result] = Field(default_factory=list)
    review: ReviewRecord | None = None
    # 受限重规划：已执行的重规划次数 + 逐轮审计记录（进 checkpoint，resume 不会突破上限）
    replan_count: int = 0
    replans: list[ReplanRecord] = Field(default_factory=list)
    messages: list[Message] = Field(default_factory=list)
    steps: int = 0
    tokens_used: int = 0
    agent_stats: dict[str, AgentStats] = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)
    final_output: str | None = None
    error: str | None = None
    # 运行时预留账本：并发 worker 在 LLM await 前先占步数，不落 checkpoint。
    _account_lock: asyncio.Lock = PrivateAttr(default_factory=asyncio.Lock)
    _reserved_steps: int = PrivateAttr(default=0)
    _reserved_tokens: int = PrivateAttr(default=0)
    # 用户在服务层显式调用 cancel 时置位；RunContext 据此区分用户取消（发布终态事件）
    # 与非用户取消（关停/内部取消 → 只标记 interrupted，不发布 task.cancelled）。
    _user_cancel_requested: bool = PrivateAttr(default=False)

    def set_status(self, status: TaskStatus) -> None:
        self.task.status = status
        self.task.updated_at = utcnow()
