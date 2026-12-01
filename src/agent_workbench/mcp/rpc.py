"""MCP §1.1：JSON-RPC 2.0 消息编解码层（P3_PLAN §1.3 步骤 1.1）.

MCP 的传输承载 JSON-RPC 2.0 消息。本模块自研消息层的四个语义：

- **请求（Request）**：带 `id`，期待一个响应。
- **通知（Notification）**：无 `id`，不期待响应（如 `notifications/initialized`）。
- **响应（Response）**：分成功（`result`）与失败（`error`，带标准错误码）两类。
- **id 关联**：`id` 可以是 `str | int`，用于把并发响应匹配回发出请求的 future。

JSON-RPC 2.0 标准错误码（MCP 沿用）：
- `-32700` Parse error（非法 JSON）
- `-32600` Invalid Request（非合法请求对象）
- `-32601` Method not found
- `-32602` Invalid params
- `-32603` Internal error
- `-32000` 及以下：server 自定义错误

与项目协议层一致：本模块不依赖任何 SDK 类型，pydantic 模型即协议。
"""

from __future__ import annotations

import json
from enum import IntEnum
from typing import Any, Literal

from pydantic import BaseModel

# ---- 标准错误码（JSON-RPC 2.0 规范） ----


class ErrorCode(IntEnum):
    """JSON-RPC 2.0 标准错误码；负值为协议级，正值为 server 自定义."""

    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603


class RPCError(BaseModel):
    """错误对象（规范 §5.1）：code 必需，message 必需，data 可选."""

    code: int
    message: str
    data: Any | None = None


# ---- 消息模型 ----


class Request(BaseModel):
    """请求对象：method + 可选 params + 必需 id."""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int
    method: str
    params: dict[str, Any] | list[Any] | None = None


class Notification(BaseModel):
    """通知对象：method + 可选 params，**无 id**（不期待响应）."""

    jsonrpc: Literal["2.0"] = "2.0"
    method: str
    params: dict[str, Any] | list[Any] | None = None


class Response(BaseModel):
    """响应对象：成功带 `result`，失败带 `error`，二者互斥."""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None = None
    result: Any | None = None
    error: RPCError | None = None


# ---- 编解码 ----


def encode(obj: Request | Notification | Response) -> str:
    """把消息模型序列化为单行 JSON（JSON-RPC 要求每条消息一行，便于分帧）.

    `exclude_none=True`：params 为 None 时不输出 `"params":null`（JSON-RPC 中
    可省略的字段应省略，而非显式 null）。
    """
    return obj.model_dump_json(exclude_none=True)


def decode(line: str) -> Request | Notification | Response:
    """解析单行 JSON 为消息模型.

    依据「是否有 `id` 字段 + 是否有 `method` 字段」判别三种消息：
    - 有 `method` 且有 `id` → Request
    - 有 `method` 无 `id` → Notification
    - 无 `method` → Response（按有无 `error` 区分成功/失败）

    非法 JSON 抛出 ParseError（-32700），合法 JSON 但非对象抛出 InvalidRequest（-32600）。
    """
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ParseError(str(exc)) from exc

    if not isinstance(raw, dict):
        raise InvalidRequest("request must be a JSON object")

    if "method" in raw:
        if "id" in raw:
            return Request.model_validate(raw)
        return Notification.model_validate(raw)

    if "result" in raw or "error" in raw:
        return Response.model_validate(raw)

    raise InvalidRequest("message is neither a request nor a response")


# ---- 便捷构造 ----


def make_error(
    id: str | int | None, code: ErrorCode, message: str, data: Any | None = None
) -> Response:
    """构造错误响应；id 与出错请求对齐（无法解析出 id 时传 None）."""
    return Response(id=id, error=RPCError(code=int(code), message=message, data=data))


def make_result(id: str | int, result: Any) -> Response:
    """构造成功响应."""
    return Response(id=id, result=result)


class ParseError(Exception):
    """非法 JSON（-32700）；无法从中恢复 id."""


class InvalidRequest(Exception):
    """JSON 合法但非合法请求对象（-32600）."""
