"""协议模型测试：字段定形、序列化往返."""

from __future__ import annotations

from agent_workbench.core.models import (
    AgentEvent,
    EventType,
    Message,
    Task,
    TaskStatus,
    ToolCall,
)


def test_tool_call_defaults() -> None:
    call = ToolCall(name="builtin.read_artifact", arguments={"path": "a.md"})
    assert call.id
    assert call.result is None
    assert call.risk_level is None
    assert call.approval is None


def test_message_roundtrip() -> None:
    message = Message(
        role="assistant",
        content="调用工具",
        tool_calls=[ToolCall(name="t", arguments={"x": 1})],
    )
    restored = Message.model_validate_json(message.model_dump_json())
    assert restored == message


def test_event_roundtrip_and_seq() -> None:
    event = AgentEvent(task_id="t1", type=EventType.TOOL_CALLED, seq=3, payload={"name": "x"})
    restored = AgentEvent.model_validate_json(event.model_dump_json())
    assert restored == event
    assert restored.type is EventType.TOOL_CALLED


def test_task_defaults() -> None:
    task = Task(title="标题", goal="目标")
    assert task.status is TaskStatus.PENDING
    assert task.created_at <= task.updated_at
