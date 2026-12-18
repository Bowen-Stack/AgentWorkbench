"""MCP：MCP 工具 → Tool 适配器测试（步骤 1.4）.

验证 JSON Schema → pydantic 转换、参数校验、以及适配后的工具在 ToolRegistry
里与 builtin 工具同构（走同一套 schema/call 治理链）。
"""

from __future__ import annotations

import pydantic
import pytest

from agent_workbench.core.models import ToolCall, ToolErrorCode
from agent_workbench.core.registry import ToolContext, ToolRegistry
from agent_workbench.mcp.client import CallToolResult, ToolDefinition
from agent_workbench.mcp.tool import _json_schema_to_model, create_mcp_tool


def _add_definition() -> ToolDefinition:
    return ToolDefinition(
        name="add",
        description="add two numbers",
        inputSchema={
            "type": "object",
            "properties": {
                "a": {"type": "integer"},
                "b": {"type": "integer"},
            },
            "required": ["a", "b"],
        },
    )


# ---- JSON Schema → pydantic ----


def test_json_schema_to_model_basic() -> None:
    model = _json_schema_to_model("add_args", _add_definition().inputSchema)
    inst = model(a=1, b=2)
    assert inst.a == 1
    assert inst.b == 2


def test_json_schema_required_field() -> None:
    model = _json_schema_to_model("add_args", _add_definition().inputSchema)
    with pytest.raises(pydantic.ValidationError):
        model(a=1)  # 缺必填 b


def test_json_schema_optional_field() -> None:
    schema = {
        "type": "object",
        "properties": {"opt": {"type": "string"}},
        "required": [],
    }
    model = _json_schema_to_model("m", schema)
    assert model().opt is None  # 可选字段默认为 None


def test_json_schema_unknown_type_falls_back_to_any() -> None:
    schema = {
        "type": "object",
        "properties": {"x": {"type": "unknown-thing"}},
        "required": ["x"],
    }
    model = _json_schema_to_model("m", schema)
    assert model(x={"anything": 1}).x == {"anything": 1}


def test_json_schema_type_mapping() -> None:
    schema = {
        "type": "object",
        "properties": {
            "s": {"type": "string"},
            "i": {"type": "integer"},
            "f": {"type": "number"},
            "b": {"type": "boolean"},
            "arr": {"type": "array"},
            "obj": {"type": "object"},
        },
        "required": ["s", "i", "f", "b", "arr", "obj"],
    }
    model = _json_schema_to_model("m", schema)
    inst = model(s="x", i=1, f=1.5, b=True, arr=[1], obj={})
    assert isinstance(inst.s, str)
    assert isinstance(inst.i, int)
    assert isinstance(inst.f, float)
    assert isinstance(inst.b, bool)
    assert isinstance(inst.arr, list)
    assert isinstance(inst.obj, dict)


# ---- create_mcp_tool ----


@pytest.mark.asyncio
async def test_mcp_tool_run_forwards_to_callable() -> None:
    calls: list[tuple[str, dict]] = []

    async def call(name: str, args: dict) -> CallToolResult:
        calls.append((name, args))
        return CallToolResult(content=[{"type": "text", "text": "3"}])

    tool_cls = create_mcp_tool(_add_definition(), call)
    assert tool_cls.name == "mcp.add"
    assert tool_cls.description == "add two numbers"

    tool = tool_cls()
    result = await tool.run(a=1, b=2)
    assert result == "3"
    assert calls == [("add", {"a": 1, "b": 2})]


def test_mcp_tool_schema_generation() -> None:
    tool_cls = create_mcp_tool(_add_definition(), _noop_call)
    schema = tool_cls.schema()
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "mcp.add"
    # schema 里应包含参数（来自 pydantic model_json_schema）
    assert "a" in schema["function"]["parameters"]["properties"]


def test_mcp_tool_risk_and_roles() -> None:
    tool_cls = create_mcp_tool(
        _add_definition(),
        _noop_call,
        risk="high",
        allowed_roles=frozenset({"supervisor"}),
    )
    assert tool_cls.risk == "high"
    assert tool_cls.allowed_roles == frozenset({"supervisor"})


# ---- 与 ToolRegistry 同构（关键：治理链复用） ----


@pytest.mark.asyncio
async def test_mcp_tool_registers_in_registry_and_governed() -> None:
    """适配后的 MCP 工具注册进 ToolRegistry，走与 builtin 完全一致的治理链."""
    tool_cls = create_mcp_tool(
        _add_definition(), _noop_call, allowed_roles=frozenset({"researcher"})
    )
    registry = ToolRegistry()
    registry.register(tool_cls())

    # 白名单：researcher 可见，supervisor 不可见
    assert len(registry.tools_for("researcher")) == 1
    assert len(registry.tools_for("supervisor")) == 0

    # 越权调用被拒绝（NOT_PERMITTED），不触碰 run
    call = ToolCall(name="mcp.add", arguments={"a": 1, "b": 2})
    result = await registry.call("supervisor", call, ToolContext(task_id="t", role="supervisor"))
    assert result.error_code is ToolErrorCode.NOT_PERMITTED


@pytest.mark.asyncio
async def test_mcp_tool_invalid_args_rejected_by_registry() -> None:
    """参数校验复用 ToolRegistry 的 model_validate：缺参 → INVALID_ARGUMENTS."""
    tool_cls = create_mcp_tool(
        _add_definition(), _noop_call, allowed_roles=frozenset({"researcher"})
    )
    registry = ToolRegistry()
    registry.register(tool_cls())

    call = ToolCall(name="mcp.add", arguments={"a": 1})  # 缺 b
    result = await registry.call("researcher", call, ToolContext(task_id="t", role="researcher"))
    assert result.error_code is ToolErrorCode.INVALID_ARGUMENTS


async def test_unset_optional_arguments_are_not_sent_as_null() -> None:
    definition = ToolDefinition(
        name="search",
        description="search",
        inputSchema={
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 25}},
        },
    )
    calls: list[dict] = []

    async def call(name: str, args: dict) -> CallToolResult:
        calls.append(args)
        return CallToolResult(content=[])

    tool_cls = create_mcp_tool(definition, call, allowed_roles=frozenset({"researcher"}))
    assert tool_cls.args_model().limit == 25
    registry = ToolRegistry()
    registry.register(tool_cls())
    result = await registry.call("researcher", ToolCall(name="mcp.search", arguments={}))
    assert result.error is None
    assert calls == [{}]


async def _noop_call(name: str, args: dict) -> CallToolResult:
    return CallToolResult(content=[{"type": "text", "text": ""}])
