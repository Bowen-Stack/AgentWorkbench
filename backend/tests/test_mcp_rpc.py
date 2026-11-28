"""MCP §1.1：JSON-RPC 2.0 消息编解码层测试（P3_PLAN §1.3 步骤 1.1）.

覆盖三类消息的编码/解码、id 关联、标准错误码、非法输入的分支。
"""

from __future__ import annotations

import pytest

from agent_workbench.mcp.rpc import (
    ErrorCode,
    InvalidRequest,
    Notification,
    ParseError,
    Request,
    Response,
    RPCError,
    decode,
    encode,
    make_error,
    make_result,
)

# ---- 编码 ----


def test_encode_request_roundtrip() -> None:
    req = Request(id=1, method="tools/list", params={})
    assert encode(req) == '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'


def test_encode_notification_has_no_id() -> None:
    notif = Notification(method="notifications/initialized")
    data = encode(notif)
    assert '"id"' not in data
    assert '"method":"notifications/initialized"' in data


def test_encode_response_result() -> None:
    resp = make_result("abc", {"tools": []})
    data = encode(resp)
    assert '"id":"abc"' in data
    assert '"result":{"tools":[]}' in data


def test_encode_response_error() -> None:
    resp = make_error(7, ErrorCode.METHOD_NOT_FOUND, "method not found")
    data = encode(resp)
    assert '"id":7' in data
    assert '"code":-32601' in data
    assert '"message":"method not found"' in data


# ---- 解码：三类消息判别 ----


def test_decode_request() -> None:
    msg = decode('{"jsonrpc":"2.0","id":"x1","method":"tools/call","params":{"name":"n"}}')
    assert isinstance(msg, Request)
    assert msg.id == "x1"
    assert msg.method == "tools/call"
    assert msg.params == {"name": "n"}


def test_decode_notification() -> None:
    msg = decode('{"jsonrpc":"2.0","method":"notifications/initialized"}')
    assert isinstance(msg, Notification)
    assert msg.method == "notifications/initialized"


def test_decode_response_result() -> None:
    msg = decode('{"jsonrpc":"2.0","id":3,"result":"ok"}')
    assert isinstance(msg, Response)
    assert msg.id == 3
    assert msg.result == "ok"
    assert msg.error is None


def test_decode_response_error() -> None:
    msg = decode('{"jsonrpc":"2.0","id":3,"error":{"code":-32602,"message":"bad params"}}')
    assert isinstance(msg, Response)
    assert msg.error is not None
    assert msg.error.code == -32602


# ---- id 类型：str 与 int 都要支持 ----


@pytest.mark.parametrize("id_value", [1, "abc", 99])
def test_id_preserved_across_types(id_value: str | int) -> None:
    req = Request(id=id_value, method="ping")
    decoded = decode(encode(req))
    assert isinstance(decoded, Request)
    assert decoded.id == id_value


# ---- 标准错误码 ----


def test_error_codes_match_spec() -> None:
    assert ErrorCode.PARSE_ERROR == -32700
    assert ErrorCode.INVALID_REQUEST == -32600
    assert ErrorCode.METHOD_NOT_FOUND == -32601
    assert ErrorCode.INVALID_PARAMS == -32602
    assert ErrorCode.INTERNAL_ERROR == -32603


def test_rpc_error_carries_data() -> None:
    err = RPCError(code=-32602, message="bad params", data={"field": "name"})
    assert err.data == {"field": "name"}


# ---- 非法输入 ----


def test_decode_invalid_json_raises_parse_error() -> None:
    with pytest.raises(ParseError):
        decode("{not json")


def test_decode_non_object_raises_invalid_request() -> None:
    with pytest.raises(InvalidRequest):
        decode("[1,2,3]")


def test_decode_neither_request_nor_response() -> None:
    with pytest.raises(InvalidRequest):
        decode('{"jsonrpc":"2.0"}')


def test_make_error_with_null_id() -> None:
    resp = make_error(None, ErrorCode.PARSE_ERROR, "parse error")
    assert resp.id is None
    assert resp.error is not None
    assert resp.error.code == -32700
