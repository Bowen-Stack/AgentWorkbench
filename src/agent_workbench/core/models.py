"""协议模型：消息 / 工具调用 / 事件 / 任务（计划书，一次定形）.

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
    """工具治理失败的机器可读原因：事件按原因拆分，不再字符串匹配."""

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
    # native 协议实际收发的名字（点号已替换为下划线）；随 ToolCall 保存，
    # 下一轮序列化 assistant 历史时无需依赖当前工具列表反推，避免映射丢失。
    wire_name: str | None = None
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
    # 输入/输出 token 拆分（旧录制文件/部分端点可能缺失，默认 0）
    input_tokens: int = 0
    output_tokens: int = 0


class StreamChunk(BaseModel):
    """流式生成的一个增量片段：token 级输出协议.

    - `delta`：本次新增的文本（可为空，例如仅带 usage 的末段）。
    - `tokens`：截至本段累计 token 数（末段携带；中间段可为 0）。
    - `done`：是否为最后一段（流结束标记）。
    """

    delta: str = ""
    tokens: int = 0
    done: bool = False


class EventType(StrEnum):
    AGENT_STARTED = "agent.started"
    AGENT_STEP = "agent.step"
    MODEL_CALLED = "model.called"
    PLAN_REVISED = "plan.revised"
    AGENT_STREAM = "agent.stream"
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
    EGRESS_BLOCKED = "egress.blocked"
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
    # 运行编号：每次 start / resume 递增；旧事件补齐该字段时按第 1 次运行处理。
    # 客户端据此区分「上一次运行」与「当前运行」的终态事件（末次运行结束事件在末尾）。
    run: int = 1
    ts: datetime = Field(default_factory=utcnow)


class TaskStatus(StrEnum):
    """执行轴：只描述流程是否跑完，不承载质量结论（双轴拆分）."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # 进程重启后未到终态的任务标记为 interrupted，可经 resume 续跑
    INTERRUPTED = "interrupted"


class QualityStatus(StrEnum):
    """质量轴：与执行轴正交，独立表达评审结论。

    绝不再把质量结论塞回 TaskStatus——否则「流程跑完」与「质量合格」
    混为一谈，污染评测成功率。取值双轴设计一致：

    - NOT_EVALUATED：尚未评审（run 模式无 Reviewer / 历史不可比较数据）
    - PASSED：评审通过
    - FAILED：达到最大评审轮次仍未通过
    - NEEDS_HUMAN_REVIEW：需人工介入（状态机择一，避免组合爆炸）
    """

    NOT_EVALUATED = "not_evaluated"
    PASSED = "passed"
    FAILED = "failed"
    NEEDS_HUMAN_REVIEW = "needs_human_review"


TERMINAL_TASK_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})


class Task(BaseModel):
    id: str = Field(default_factory=new_id)
    title: str
    goal: str
    mode: Literal["run", "research"] = "run"
    status: TaskStatus = TaskStatus.PENDING
    quality_status: QualityStatus = QualityStatus.NOT_EVALUATED
    # 当前（或最近一次）运行编号，与 AgentEvent.run 对应；旧任务默认 1。
    run: int = 1
    # 失败是否可重试（模型/网络等临时错误可经 resume 续跑；逻辑/预算失败不可重试）。
    error_retryable: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SubTask(BaseModel):
    # L21：子任务 id 限字母数字/下划线/连字符，1..64 字符，非法 id 在规划阶段即被拒绝
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    kind: Literal["research", "code", "review", "report"]
    description: str
    assignee: Literal["researcher", "coder", "reviewer"]
    depends_on: list[str] = Field(default_factory=list)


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
        _check_dependencies(subtasks)
        return subtasks


def _check_dependencies(subtasks: list[SubTask]) -> None:
    """depends_on 必须指向存在的子任务，且整体无环（Kahn 拓扑排序）."""
    known = {st.id for st in subtasks}
    for st in subtasks:
        unknown = sorted({dep for dep in st.depends_on if dep not in known})
        if unknown:
            raise ValueError(
                f"subtask '{st.id}' depends on unknown subtask id(s): {', '.join(unknown)}"
            )
    dependents: dict[str, list[str]] = {st.id: [] for st in subtasks}
    indegree = {st.id: len(set(st.depends_on)) for st in subtasks}
    for st in subtasks:
        for dep in set(st.depends_on):
            dependents[dep].append(st.id)
    ready = [sid for sid, degree in indegree.items() if degree == 0]
    resolved = 0
    while ready:
        current = ready.pop()
        resolved += 1
        for nxt in dependents[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    if resolved != len(subtasks):
        cyclic = sorted(sid for sid, degree in indegree.items() if degree > 0)
        raise ValueError(f"subtask depends_on contains a cycle: {', '.join(cyclic)}")


class Citation(BaseModel):
    url: str
    excerpt: str = ""
    verified: bool | None = None
    selector: str | None = None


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


class ReviewRecord(BaseModel):
    """评审结论落 State：轮数 / 是否通过 / 最后一轮意见."""

    rounds: int = 0
    approved: bool = False
    comments: str = ""


class ReplanRecord(BaseModel):
    """一次受限重规划的审计记录（第几轮、触发时的评审意见、保留/新增的子任务 id）."""

    round: int
    reason: str
    kept_subtask_ids: list[str] = Field(default_factory=list)
    new_subtask_ids: list[str] = Field(default_factory=list)


class AgentStats(BaseModel):
    """按 agent 的用量记账；全局 steps/tokens_used 仍是任务级汇总."""

    steps: int = 0
    tokens: int = 0


class ApprovalRequest(BaseModel):
    id: str = Field(default_factory=new_id)
    task_id: str
    tool_call: ToolCall
    created_at: datetime = Field(default_factory=utcnow)


class AgentPhase(StrEnum):
    """Agent 执行状态机."""

    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
