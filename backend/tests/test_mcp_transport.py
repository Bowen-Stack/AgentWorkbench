"""MCP：transport 抽象测试（步骤 1.2）.

用假 reader/writer（stdio）与假 post（http）验证分帧逻辑，不起真实子进程、不发真实网络。
"""

from __future__ import annotations

import asyncio
import sys

import pytest

from agent_workbench.mcp.rpc import Request, Response
from agent_workbench.mcp.transport import (
    HttpTransport,
    StdioTransport,
    TransportError,
    _parse_http_response,
    minimal_subprocess_env,
    stdio_transport,
)

# ---- stdio：换行分帧 ----


@pytest.mark.asyncio
async def test_stdio_roundtrip() -> None:
    written: list[bytes] = []
    # 预置一条响应行
    lines = [b'{"jsonrpc":"2.0","id":1,"result":"ok"}\n']

    async def readline() -> bytes:
        return lines.pop(0) if lines else b""

    async def write(data: bytes) -> None:
        written.append(data)

    transport = StdioTransport(readline=readline, write=write)
    resp = await transport.send(Request(id=1, method="ping"))

    assert resp.result == "ok"
    # 写入的是单行 + 换行结尾
    assert written == [b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n']


@pytest.mark.asyncio
async def test_stdio_skips_notification_before_response() -> None:
    """并发场景：先收到通知（无 id），跳过它继续读到匹配响应."""
    lines = [
        b'{"jsonrpc":"2.0","method":"notifications/foo"}\n',
        b'{"jsonrpc":"2.0","id":5,"result":"after"}\n',
    ]

    async def readline() -> bytes:
        return lines.pop(0) if lines else b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    resp = await transport.send(Request(id=5, method="ping"))
    assert resp.result == "after"


@pytest.mark.asyncio
async def test_stdio_server_closed_raises() -> None:
    async def readline() -> bytes:
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    with pytest.raises(TransportError):
        await transport.send(Request(id=1, method="ping"))


@pytest.mark.asyncio
async def test_stdio_send_after_close_raises() -> None:
    async def readline() -> bytes:
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    await transport.close()
    with pytest.raises(TransportError):
        await transport.send(Request(id=1, method="ping"))


@pytest.mark.asyncio
async def test_stdio_reader_exit_reason_surfaces_to_pending_request() -> None:
    """C-H-003：读取失败/退出原因必须传递给等待中的请求，而不是通用断言."""
    started = asyncio.Event()

    async def readline() -> bytes:
        started.set()
        await asyncio.sleep(3600)
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    sender = asyncio.create_task(transport.send(Request(id=1, method="ping")))
    await started.wait()
    transport._reader_task.cancel()
    with pytest.raises(TransportError) as exc_info:
        await sender
    assert "stdio reader terminated" in str(exc_info.value)


async def test_stdio_cancellation_removes_pending_future() -> None:
    async def readline() -> bytes:
        await asyncio.sleep(3600)
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    sender = asyncio.create_task(transport.send(Request(id=42, method="ping")))
    await asyncio.sleep(0)
    assert 42 in transport._pending
    sender.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sender
    assert transport._pending == {}
    transport._reader_task.cancel()


@pytest.mark.asyncio
async def test_stdio_invalid_line_is_skipped_and_logged(capsys: pytest.CaptureFixture[str]) -> None:
    lines = [b"not-json\r\n", b'{"jsonrpc":"2.0","id":6,"result":"after"}\n']

    async def readline() -> bytes:
        return lines.pop(0) if lines else b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    response = await transport.send(Request(id=6, method="ping"))
    assert response.result == "after"
    assert "message decoding failed" in capsys.readouterr().out


# ---- http：SSE / JSON 解析 ----


@pytest.mark.asyncio
async def test_http_plain_json_roundtrip() -> None:
    async def post(url: str, body: str) -> str:
        assert body == '{"jsonrpc":"2.0","id":2,"method":"ping"}'
        return '{"jsonrpc":"2.0","id":2,"result":"ok"}'

    transport = HttpTransport(url="http://x", post=post)
    resp = await transport.send(Request(id=2, method="ping"))
    assert resp.result == "ok"


@pytest.mark.asyncio
async def test_http_sse_stream_parsing() -> None:
    async def post(url: str, body: str) -> str:
        return 'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":"from-sse"}\n\n'

    transport = HttpTransport(url="http://x", post=post)
    resp = await transport.send(Request(id=3, method="ping"))
    assert resp.result == "from-sse"


def test_parse_sse_multi_chunk_aggregates() -> None:
    # 一个响应跨多个 data 行（SSE 规范允许）
    raw = 'event: message\ndata: {"jsonrpc":"2.0","id":9,\ndata: "result":"split"}\n\n'
    resp = _parse_http_response(raw, 9)
    assert resp.result == "split"


def test_parse_http_id_mismatch_raises() -> None:
    raw = '{"jsonrpc":"2.0","id":999,"result":"wrong"}'
    with pytest.raises(TransportError):
        _parse_http_response(raw, 1)


def test_parse_sse_no_match_raises() -> None:
    # SSE 里只有 id 不匹配的响应 → 无匹配
    raw = 'event: message\ndata: {"jsonrpc":"2.0","id":777,"result":"other"}\n\n'
    with pytest.raises(TransportError):
        _parse_http_response(raw, 1)


@pytest.mark.asyncio
async def test_http_send_after_close_raises() -> None:
    async def post(url: str, body: str) -> str:
        return "{}"

    transport = HttpTransport(url="http://x", post=post)
    await transport.close()
    with pytest.raises(TransportError):
        await transport.send(Request(id=1, method="ping"))


# ---- Response 类型导入应可用 ----


def test_response_model_available() -> None:
    resp = Response(id=1, result="x")
    assert resp.result == "x"


# ---- stdio 子进程环境隔离（MCP server 是第三方进程）----


def test_minimal_subprocess_env_strips_secrets() -> None:
    env = minimal_subprocess_env(
        {
            "PATH": "/usr/bin",
            "HOME": "/home/u",
            "AW_LLM_API_KEY": "sk-secret",
            "DASHSCOPE_API_KEY": "sk-secret",
            "AWS_SECRET_ACCESS_KEY": "secret",
        }
    )
    assert env == {"PATH": "/usr/bin", "HOME": "/home/u"}


@pytest.mark.asyncio
async def test_stdio_transport_does_not_leak_parent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AW_LLM_API_KEY", "sk-test-should-not-leak")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test-should-not-leak")
    server = (
        "import json, os, sys\n"
        "line = sys.stdin.readline()\n"
        "req = json.loads(line)\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {"
        "'aw_key': 'AW_LLM_API_KEY' in os.environ, "
        "'dashscope_key': 'DASHSCOPE_API_KEY' in os.environ, "
        "'has_path': bool(os.environ.get('PATH'))}}), flush=True)\n"
        "sys.stdin.readline()\n"
    )
    transport = await stdio_transport([sys.executable, "-c", server])
    try:
        resp = await transport.send(Request(id=1, method="ping"))
    finally:
        await transport.close()
    assert resp.result == {"aw_key": False, "dashscope_key": False, "has_path": True}


@pytest.mark.asyncio
async def test_stdio_overlong_line_error_is_discarded_and_reader_continues(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AW3-08/注入 reader：超长行异常丢弃该行后继续读取后续响应."""
    calls = 0

    async def readline() -> bytes:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("Separator is not found, and chunk exceed the limit")
        if calls == 2:
            return b'{"jsonrpc":"2.0","id":7,"result":"after"}\n'
        await asyncio.sleep(3600)
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    try:
        response = await transport.send(Request(id=7, method="ping"))
        assert response.result == "after"
        assert "overlong line discarded" in capsys.readouterr().out
    finally:
        await transport.close()


@pytest.mark.asyncio
async def test_stdio_real_subprocess_accepts_large_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AW3-08：单行超过旧 64KB 上限仍可正常收发（默认上限已提高到 4MiB）."""
    server = (
        "import json, sys\n"
        "line = sys.stdin.readline()\n"
        "req = json.loads(line)\n"
        "print(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress', "
        "'params': {'data': 'x' * 100000}}), flush=True)\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': 'big-ok'}), flush=True)\n"
        "sys.stdin.readline()\n"
    )
    transport = await stdio_transport([sys.executable, "-c", server])
    try:
        resp = await transport.send(Request(id=1, method="ping"))
        assert resp.result == "big-ok"
        assert transport._reader_task is not None
    finally:
        await transport.close()


@pytest.mark.asyncio
async def test_stdio_real_subprocess_discards_overlong_line_and_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AW3-08：超过上限的超长行被丢弃，后续正常响应仍可读取，连接不断开."""
    from agent_workbench.mcp import transport as transport_module  # noqa: PLC0415

    monkeypatch.setattr(transport_module, "_STDIO_LINE_LIMIT", 512)
    server = (
        "import json, sys\n"
        "line = sys.stdin.readline()\n"
        "req = json.loads(line)\n"
        "print('y' * 5000, flush=True)\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': 'after-long'}), "
        "flush=True)\n"
        "sys.stdin.readline()\n"
    )
    transport = await stdio_transport([sys.executable, "-c", server])
    try:
        resp = await transport.send(Request(id=2, method="ping"))
        assert resp.result == "after-long"
    finally:
        await transport.close()


@pytest.mark.asyncio
async def test_stdio_close_cancels_and_reaps_reader_task() -> None:
    """AW3-23：close 取消并回收后台读取任务，等待中的请求得到 TransportError."""
    started = asyncio.Event()

    async def readline() -> bytes:
        started.set()
        await asyncio.sleep(3600)
        return b""

    async def write(data: bytes) -> None:
        return None

    transport = StdioTransport(readline=readline, write=write)
    sender = asyncio.create_task(transport.send(Request(id=1, method="ping")))
    await started.wait()
    reader = transport._reader_task
    assert reader is not None
    await transport.close()
    assert reader.done()
    assert transport._reader_task is None
    with pytest.raises(TransportError):
        await sender
