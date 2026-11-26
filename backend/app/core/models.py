"""协议模型：消息 / 工具调用 / 事件 / 任务（计划书 §7.3，一次定形）.

协议层不依赖任何 LLM SDK 类型；SDK 只做「序列化 ↔ 协议模型」适配。
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

Role = Literal["system", "user", "assistant", "tool"]
RiskLevel = Literal["low", "high"]
ApprovalStatus = Literal["pending", "approved", "rejected", "timeout"]


class ToolErrorCode(StrEnum):
    """工具治理失败的机器可读原因（ARCH-05）：事件按原因拆分，不再字符串匹配."""

    NOT_PERMITTED = "not_permitted"
    INVALID_ARGUMENTS = "invalid_arguments"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    EXECUTION = "execution"
    EGRESS_BLOCKED = "egress_blocked"
    APPROVAL_REJECTED = "approval_rejected"


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid4().hex


class ToolCall(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: str | None = None
    error: str | None = None
    error_code: ToolErrorCode | None = None
    risk_level: RiskLevel | None = None
    approval: ApprovalStatus | None = None
    duration_ms: int | None = None
    tokens: int | None = None


class Message(BaseModel):
    role: Role
    content: str = ""
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None


class LLMResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = []
    tokens: int = 0


class EventType(StrEnum):
    AGENT_STARTED = "agent.started"
    AGENT_STEP = "agent.step"
    AGENT_COMPLETED = "agent.completed"
    AGENT_FAILED = "agent.failed"
    TOOL_CALLED = "tool.called"
    TOOL_RESULT = "tool.result"
    TOOL_FAILED = "tool.failed"
    STATE_TRANSITION = "state.transition"
    BUDGET_EXCEEDED = "budget.exceeded"
    APPROVAL_REQUIRED = "approval.required"
    APPROVAL_DECIDED = "approval.decided"
    APPROVAL_TIMEOUT = "approval.timeout"
    INJECTION_BLOCKED = "injection.blocked"
    TASK_COMPLETED = "task.completed"
    TASK_FAILED = "task.failed"
    TASK_CANCELLED = "task.cancelled"


TERMINAL_EVENT_TYPES = frozenset(
    {EventType.TASK_COMPLETED, EventType.TASK_FAILED, EventType.TASK_CANCELLED}
)


class AgentEvent(BaseModel):
    id: str = Field(default_factory=new_id)
    task_id: str
    type: EventType
    agent: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    seq: int = 0
    ts: datetime = Field(default_factory=utcnow)


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Task(BaseModel):
    id: str = Field(default_factory=new_id)
    title: str
    goal: str
    mode: Literal["run", "research"] = "run"
    status: TaskStatus = TaskStatus.PENDING
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SubTask(BaseModel):
    id: str
    kind: Literal["research", "code", "review", "report"]
    description: str
    assignee: Literal["researcher", "coder", "reviewer"]


MAX_SUBTASKS = 12


class Plan(BaseModel):
    subtasks: list[SubTask]
    termination_criterion: str

    @field_validator("subtasks")
    @classmethod
    def _check_subtasks(cls, subtasks: list[SubTask]) -> list[SubTask]:
        if not 1 <= len(subtasks) <= MAX_SUBTASKS:
            raise ValueError(f"subtasks must contain 1..{MAX_SUBTASKS} items")
        ids = [st.id for st in subtasks]
        if len(set(ids)) != len(ids):
            raise ValueError("subtask ids must be unique")
        return subtasks


class Citation(BaseModel):
    url: str
    excerpt: str = ""
    verified: bool | None = None


class Result(BaseModel):
    subtask_id: str
    agent: str
    summary: str
    content: str
    citations: list[Citation] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)


class ReviewVerdict(BaseModel):
    approved: bool
    comments: str = ""


class ApprovalRequest(BaseModel):
    id: str = Field(default_factory=new_id)
    task_id: str
    tool_call: ToolCall
    created_at: datetime = Field(default_factory=utcnow)


class AgentPhase(StrEnum):
    """Agent 执行状态机（§5.2.2）."""

    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
