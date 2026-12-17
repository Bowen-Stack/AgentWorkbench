"""ToolRegistry 测试：白名单先于执行、参数校验、超时治理."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel

from agent_workbench.core.models import ToolCall, ToolErrorCode
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.core.tool import Tool


class EchoArgs(BaseModel):
    text: str


class EchoTool(Tool):
    name = "test.echo"
    description = "echo"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})

    async def run(self, text: str) -> str:
        return text


class SlowTool(Tool):
    name = "test.slow"
    description = "slow"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})
    timeout_s = 0.05

    async def run(self, text: str) -> str:
        await asyncio.sleep(1)
        return text


class FailingTool(Tool):
    name = "test.failing"
    description = "failing"
    args_model = EchoArgs
    allowed_roles = frozenset({"supervisor"})

    async def run(self, text: str) -> str:
        raise RuntimeError("internal secret: db password is hunter2")


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(EchoTool())
    registry.register(SlowTool())
    registry.register(FailingTool())
    return registry


async def test_whitelist_denies_other_role() -> None:
    registry = _registry()
    call = await registry.call("researcher", ToolCall(name="test.echo", arguments={"text": "hi"}))
    assert call.error is not None
    assert "not permitted" in call.error
    assert call.result is None


async def test_unknown_tool_denied() -> None:
    registry = _registry()
    call = await registry.call("supervisor", ToolCall(name="sandbox.run_python"))
    assert call.error is not None


async def test_invalid_arguments_rejected() -> None:
    registry = _registry()
    call = await registry.call("supervisor", ToolCall(name="test.echo", arguments={}))
    assert call.error is not None
    assert "invalid arguments" in call.error


async def test_timeout_governance() -> None:
    registry = _registry()
    call = await registry.call("supervisor", ToolCall(name="test.slow", arguments={"text": "x"}))
    assert call.error is not None
    assert "timed out" in call.error


async def test_tool_exception_does_not_leak_details_into_error() -> None:
    registry = _registry()
    call = await registry.call(
        "supervisor", ToolCall(name="test.failing", arguments={"text": "x"})
    )
    assert call.error == "tool execution failed"
    assert call.error_code is ToolErrorCode.EXECUTION
    # 异常类名与消息（可能含敏感信息）不得回灌进模型可见的 error 字段
    assert "RuntimeError" not in call.error
    assert "hunter2" not in call.error


async def test_success_records_duration_and_risk() -> None:
    registry = _registry()
    call = await registry.call("supervisor", ToolCall(name="test.echo", arguments={"text": "hi"}))
    assert call.result == "hi"
    assert call.error is None
    assert call.risk_level == "low"
    assert call.duration_ms is not None


def test_schemas_scoped_by_role() -> None:
    registry = _registry()
    assert [s["function"]["name"] for s in registry.schemas_for("supervisor")] == [
        "test.echo",
        "test.slow",
        "test.failing",
    ]
    assert registry.schemas_for("researcher") == []
