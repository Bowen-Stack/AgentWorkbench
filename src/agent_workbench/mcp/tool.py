"""MCP：MCP 工具 → Tool 适配器（步骤 1.4）.

把 MCP server 暴露的工具（`ToolDefinition`，含 name/description/inputSchema）
适配为 AgentWorkbench 的 `Tool` 子类，从而注册进 `ToolRegistry` 后**自动继承
六层安全治理**（L3 审批 / L4 出网 / L5 白名单 / L6 沙箱），零额外治理代码。

核心设计（面试可讲）：

1. **动态类生成**：AgentWorkbench 的 `Tool` 用类属性（`name`/`args_model`/`risk`/
   `allowed_roles`）描述工具，而 MCP 工具的这些值是运行时才从 server 拿到的。
   适配器用 `type` + `pydantic.create_model` 在运行时生成一个 `Tool` 子类，
   把 MCP 的 name/description/inputSchema 固化到类属性上，`run` 闭包捕获
   对 MCP client 的调用。

2. **JSON Schema → pydantic**：MCP 工具的 `inputSchema` 是 JSON Schema，
   pydantic 的 `model_json_schema` 输出也是 JSON Schema。适配器把 MCP 的
   inputSchema 交给 `pydantic.create_model`，生成等价的 args_model，从而
   复用 `ToolRegistry` 现有的参数校验（`model_validate` + ValidationError）。

3. **治理同构**：适配后的 MCP 工具与 builtin 工具在 `ToolRegistry` 眼里完全
   同构——同一个 `schema`、同一个 `call`、同一套错误码。这就是「广度补进来，
   深度不掉队」：第三方工具进来后，不是裸奔接入，而是落入既有的六层防线。

边界说明：六层防线治理的是「模型发起的工具调用」；MCP server 进程本身是
受信任的扩展代码（信任边界在进程外，不在这些防线内）。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pydantic

from agent_workbench.core.models import RiskLevel
from agent_workbench.core.tool import Tool
from agent_workbench.mcp.client import CallToolResult, ToolDefinition

# 调用 MCP 工具的签名：接收工具名与参数，返回结构化结果（text + isError）的协程
MCPToolCallable = Callable[[str, dict[str, Any]], Awaitable[CallToolResult]]


def _json_schema_to_model(name: str, schema: dict[str, Any]) -> type[pydantic.BaseModel]:
    """把 MCP 工具的 inputSchema 转成 pydantic 模型.

     MCP inputSchema 是 JSON Schema（含 `properties`/`required`）。`pydantic.create_model`
     接受 `(**field_definitions)`，其中每个字段定义可为 `(type, default)` 或带
     FieldInfo。这里做保守转换：仅提取 `properties` 里的字段名与类型，
    无默认值时用 `...`（必填）。类型未知时回退为 `Any`，保证不因 schema
     复杂而拒绝加载（参数校验仍由 pydantic 兜底）。
    """
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    fields: dict[str, Any] = {}
    for field_name, field_schema in properties.items():
        py_type = _json_type_to_python(field_schema)
        if field_name in required:
            fields[field_name] = (py_type, ...)
        else:
            # 保留 JSON Schema default 供本地 schema/调用方检查；registry 用 exclude_unset，
            # 未显式提供的字段不会以 null 发往 server。
            fields[field_name] = (py_type, field_schema.get("default"))
    return pydantic.create_model(name, **fields)


def _json_type_to_python(field_schema: dict[str, Any]) -> type:
    """JSON Schema 基础类型 → Python 类型（保守映射）."""
    type_map: dict[str, type] = {
        "string": str,
        "integer": int,
        "number": float,
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    declared = field_schema.get("type")
    return type_map.get(declared, Any) if isinstance(declared, str) else Any


def create_mcp_tool(  # noqa: PLR0913 -- 参数均为可选治理配置，非坏味道
    definition: ToolDefinition,
    call: MCPToolCallable,
    *,
    risk: RiskLevel = "high",
    allowed_roles: frozenset[str] | None = None,
    timeout_s: float = 30.0,
    name_prefix: str = "mcp",
    custom_accessible: bool = False,
) -> type[Tool]:
    """把 MCP 工具定义动态生成为 Tool 子类.

    生成的类名与工具名对齐（含前缀，避免与 builtin 工具重名），
    `run` 闭包捕获 `call` 与 `definition.name`，执行时转发给 MCP client。

    SEC：第三方 MCP 工具默认 `risk="high"`（fail-closed）——外部 server 暴露的
    工具能力未知，默认需人工审批；仅当调用方明确信任某工具时才显式降为 `low`。
    """
    allowed_roles = allowed_roles if allowed_roles is not None else frozenset()
    args_model = _json_schema_to_model(f"{definition.name}_args", definition.inputSchema)
    tool_name = f"{name_prefix}.{definition.name}"

    async def run(self: Tool, **kwargs: Any) -> str:
        result = await call(definition.name, kwargs)
        # MCP 工具返回 isError=true 时必须抛异常，不能当正常内容交给模型
        if result.isError:
            raise RuntimeError(f"MCP tool {definition.name} returned error: {result.text()}")
        return result.text()

    namespace: dict[str, Any] = {
        "name": tool_name,
        "description": definition.description or definition.name,
        "args_model": args_model,
        "risk": risk,
        "allowed_roles": allowed_roles,
        # MCP 工具默认不对自定义 Agent 开放。第三方 server 暴露的工具能力未知、
        # risk 默认 high，此前 custom_accessible 继承基类默认 True，自定义 Agent 的
        # allowlist 分支只看该标志而不看角色，等于绕过 allowed_roles 的角色白名单。
        "custom_accessible": custom_accessible,
        "timeout_s": timeout_s,
        "run": run,
        "__module__": __name__,
    }
    return type(f"{name_prefix.capitalize()}{definition.name}", (Tool,), namespace)
