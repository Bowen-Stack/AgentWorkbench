"""MCP：传输抽象（步骤 1.2）.

MCP 官方定义两种 transport：

- **stdio**：以子进程启动 MCP server，通过其 stdin/stdout 交换 JSON-RPC 消息，
  每条消息一行（换行分帧）。这是本地 MCP server（如 filesystem、git）的标准形态。
- **streamable-http**：MCP server 作为 HTTP 服务，客户端 POST JSON-RPC 请求，
  响应通过 SSE（Server-Sent Events）流式返回（或直接 JSON 返回）。这是远程
  server 的标准形态。

本模块抽象出统一的 `Transport` 协议：上层（`client.py`）只调用
`send(request) -> Response`，不感知底层是子进程还是 HTTP。两种 transport 都支持
**注入假实现**（`stdio` 可注入假 reader/writer，HTTP 可注入假 client），
因此离线可测、可回放，延续项目「离线可跑」原则。

设计要点（面试可讲）：
- **换行分帧**是 stdio transport 的核心：JSON-RPC 消息可能含换行，因此约定
  每条消息「序列化后不换行 + 以 \\n 结尾」，读端按行切分，天然免去长度前缀。
- **SSE 分帧**是 streamable-http 的核心：`event: message\ndata: {json}\n\n`，
  一个响应可能跨多个 SSE chunk，需按空行聚合。
"""

from __future__ import annotations

import asyncio
import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

import httpx
import structlog

from agent_workbench.mcp.rpc import Notification, Request, Response, decode, encode

_logger = structlog.get_logger()

# MCP stdio 单行读取上限：从默认 64KiB 提高到 4MiB，避免大工具结果直接断连；
# 超过上限的行由 _BoundedLineReader 丢弃并继续读取下一行，不中断连接。
_STDIO_LINE_LIMIT = 4 * 1024 * 1024
_STDIO_READ_CHUNK = 65_536


class _BoundedLineReader:
    """按行读取 StreamReader，超长行丢弃后继续，不抛 LimitOverrunError 断连."""

    def __init__(self, stream: asyncio.StreamReader, max_bytes: int) -> None:
        self._stream = stream
        self._max_bytes = max_bytes
        self._buffer = bytearray()
        self._discarding = False

    async def __call__(self) -> bytes:
        while True:
            if not self._discarding:
                newline = self._buffer.find(b"\n")
                if newline != -1:
                    line = bytes(self._buffer[: newline + 1])
                    del self._buffer[: newline + 1]
                    if len(line) > self._max_bytes:
                        _logger.warning(
                            "mcp stdio line exceeded limit; discarded",
                            limit=self._max_bytes,
                        )
                        continue
                    return line
                if len(self._buffer) > self._max_bytes:
                    _logger.warning(
                        "mcp stdio line exceeded limit; discarding until newline",
                        limit=self._max_bytes,
                    )
                    self._buffer.clear()
                    self._discarding = True
            chunk = await self._stream.read(_STDIO_READ_CHUNK)
            if not chunk:
                if self._discarding:
                    return b""
                line = bytes(self._buffer)
                self._buffer.clear()
                return line
            self._buffer.extend(chunk)
            if self._discarding:
                newline = self._buffer.find(b"\n")
                if newline == -1:
                    self._buffer.clear()
                else:
                    del self._buffer[: newline + 1]
                    self._discarding = False


class TransportError(Exception):
    """transport 层错误：子进程退出、连接失败、消息格式非法等."""


class Transport(ABC):
    """统一传输接口：上层只依赖 send()，不感知底层."""

    @abstractmethod
    async def send(self, request: Request) -> Response:
        """发送请求并等待对应 id 的响应；transport 层负责分帧与 id 匹配."""

    @abstractmethod
    async def send_notification(self, notification: Notification) -> None:
        """发送通知（无响应）；transport 层只负责写入，不读响应."""

    @abstractmethod
    async def close(self) -> None:
        """释放底层资源（关闭子进程 / 断开 HTTP 连接）."""


# ---- stdio transport ----


class StdioTransport(Transport):
    """stdio transport：子进程 + 换行分帧.

    reader/writer 默认用 asyncio subprocess 的管道；测试时可注入假的
    `readline`/`write` 可调用对象，避免真的起子进程。
    """

    # 单次读行超时（秒）。server 挂起/僵死时不永久阻塞调用方，
    # 由上层 ToolRegistry 的 wait_for 兜底取消，这里再给一层读侧保护。
    _READ_TIMEOUT_S = 30.0
    # M5：close() 时等待子进程优雅退出的宽限期（秒）
    _TERMINATE_GRACE_S = 5.0

    def __init__(
        self,
        readline: Any,
        write: Any,
        proc: asyncio.subprocess.Process | None = None,
        drain: Any = None,
    ) -> None:
        self._readline = readline
        self._write = write
        self._proc = proc
        self._drain = drain
        self._closed = False
        # 单 reader + 请求路由——所有响应由同一个后台 reader 读取，
        # 按 request.id 分发到对应的 Future，消除并发请求互吞响应的问题。
        self._pending: dict[str | int, asyncio.Future[Response]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._reader_exit_reason: str = "unknown"

    def _ensure_reader(self) -> None:
        """确保后台 reader 正在运行（懒启动）."""
        if self._reader_task is None or self._reader_task.done():
            self._reader_task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        """后台 reader：持续读取 stdout，按 request.id 路由到等待中的 Future."""
        try:
            while not self._closed:
                try:
                    line = await asyncio.wait_for(self._readline(), self._READ_TIMEOUT_S)
                except TimeoutError:
                    # 超时不退出——可能只是暂时没有数据
                    continue
                except (ValueError, asyncio.LimitOverrunError) as exc:
                    # 注入的 readline 或底层实现报告超长行：丢弃并继续，不断开连接
                    _logger.warning(
                        "mcp stdio overlong line discarded",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    continue
                except Exception as exc:  # noqa: BLE001 -- wake waiters with the cause
                    self._reader_exit_reason = f"{type(exc).__name__}"
                    _logger.warning("mcp stdio reader failed", error=f"{type(exc).__name__}: {exc}")
                    break
                if not line:
                    self._reader_exit_reason = "server closed stdout"
                    break
                try:
                    message = decode(line.decode("utf-8").rstrip("\n"))
                except Exception as exc:  # noqa: BLE001 -- malformed frames must not kill the reader
                    _logger.warning(
                        "mcp stdio message decoding failed",
                        error=f"{type(exc).__name__}: {exc}",
                        # 第三方 server 的 stdout 可能夹带敏感内容：只记录长度，不记录内容
                        line_length=len(line),
                    )
                    continue
                if isinstance(message, Response) and message.id in self._pending:
                    future = self._pending.pop(message.id)
                    if not future.done():
                        future.set_result(message)
        finally:
            # reader 任何退出路径（含取消）都要叫醒等待中的请求，携带退出原因
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(
                        TransportError(f"stdio reader terminated ({self._reader_exit_reason})")
                    )
            self._pending.clear()

    async def _write_and_drain(self, data: bytes) -> None:
        await self._write(data)
        # M5：写入后 drain，避免大消息在背压时丢失
        if self._drain is not None:
            await self._drain()

    async def send(self, request: Request) -> Response:
        if self._closed:
            raise TransportError("transport closed")
        self._ensure_reader()
        # 注册 Future，由后台 reader 路由响应
        future: asyncio.Future[Response] = asyncio.Future()
        self._pending[request.id] = future
        try:
            # 单行编码 + 换行结尾（换行分帧，见模块 docstring）
            payload = encode(request) + "\n"
            await self._write_and_drain(payload.encode("utf-8"))
            return await asyncio.wait_for(future, self._READ_TIMEOUT_S)
        except TimeoutError:
            raise TransportError("stdio server timed out without response") from None
        finally:
            # CancelledError 属于 BaseException，也必须清理，避免取消后 pending Future 泄漏。
            self._pending.pop(request.id, None)

    async def send_notification(self, notification: Notification) -> None:
        if self._closed:
            raise TransportError("transport closed")
        payload = encode(notification) + "\n"
        await self._write_and_drain(payload.encode("utf-8"))

    async def close(self) -> None:
        """M5：取消并回收后台 reader，再终止子进程（先关 stdin，等宽限期，再 kill）."""
        self._closed = True
        reader = self._reader_task
        self._reader_task = None
        if reader is not None and not reader.done():
            reader.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await reader
        if self._proc is None or self._proc.returncode is not None:
            return
        if self._proc.stdin is not None:
            self._proc.stdin.close()
        try:
            await asyncio.wait_for(self._proc.wait(), self._TERMINATE_GRACE_S)
            return
        except TimeoutError:
            pass
        self._proc.kill()
        await self._proc.wait()


# MCP stdio server 是第三方子进程：默认不继承父进程环境，只透传运行所必需的系统变量。
# 之前默认继承全部 env，等于把 AW_LLM_API_KEY / DASHSCOPE_API_KEY 等密钥交给每个
# 通过 npx/uvx 启动的 server，属于信任边界越界。
_ENV_ALLOWLIST = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "TMPDIR",
)


def minimal_subprocess_env(source: Mapping[str, str] | None = None) -> dict[str, str]:
    """返回只含系统运行必需变量的最小环境（白名单）."""
    env = os.environ if source is None else source
    # Windows 的 os.environ 是大小写不敏感的，但普通 dict 不是；统一大写匹配
    upper = {k.upper(): v for k, v in env.items()}
    return {name: upper[name] for name in _ENV_ALLOWLIST if name in upper}


async def stdio_transport(command: list[str]) -> StdioTransport:
    """启动子进程 MCP server，返回基于其 stdin/stdout 的 transport.

    子进程只拿到最小白名单环境变量，不继承 LLM API key 等敏感配置。
    """
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        # M5：stderr 不再 PIPE（否则 server 大量输出会写满管道挂死），直接丢弃
        stderr=asyncio.subprocess.DEVNULL,
        env=minimal_subprocess_env(),
        limit=max(_STDIO_LINE_LIMIT, 65_536),
    )
    if proc.stdout is None or proc.stdin is None:
        await proc.wait()
        raise TransportError("failed to open stdio pipes for MCP server")
    stdout = proc.stdout
    stdin = proc.stdin

    async def _write(data: bytes) -> None:
        # StreamWriter.write 是同步方法；StdioTransport 期望可 await 的 write
        stdin.write(data)

    return StdioTransport(
        readline=_BoundedLineReader(stdout, _STDIO_LINE_LIMIT),
        write=_write,
        proc=proc,
        drain=stdin.drain,
    )


# ---- streamable-http transport ----


class HttpTransport(Transport):
    """streamable-http transport：HTTP POST + SSE/JSON 响应.

    `post` 为注入的 HTTP 客户端（签名 `async (url, body: str) -> str`），
    返回响应体文本（可能是纯 JSON，也可能是 SSE 文本流）。
    测试时注入假 post，避免真实网络。生产路径持有 httpx 客户端，close 时关闭。
    """

    def __init__(self, url: str, post: Any, client: httpx.AsyncClient | None = None) -> None:
        self._url = url
        self._post = post
        self._client = client
        self._closed = False

    async def send(self, request: Request) -> Response:
        if self._closed:
            raise TransportError("transport closed")
        body = encode(request)
        raw = await self._post(self._url, body)
        return _parse_http_response(raw, request.id)

    async def send_notification(self, notification: Notification) -> None:
        if self._closed:
            raise TransportError("transport closed")
        await self._post(self._url, encode(notification))

    async def close(self) -> None:
        self._closed = True
        if self._client is not None:
            await self._client.aclose()


def _parse_http_response(raw: str, expected_id: str | int) -> Response:
    """解析 HTTP 响应体：纯 JSON 或 SSE 文本流，提取匹配 id 的响应."""
    stripped = raw.strip()
    if stripped.startswith("{"):
        # 纯 JSON 响应
        message = decode(stripped)
        if isinstance(message, Response) and message.id == expected_id:
            return message
        raise TransportError("http response id mismatch")

    # SSE 文本流：按空行切分事件块（L8：统一 CRLF/LF 行结束，再切分），提取 data 行
    normalized = stripped.replace("\r\n", "\n").replace("\r", "\n")
    for block in normalized.split("\n\n"):
        data_lines = [line for line in block.split("\n") if line.startswith("data:")]
        if not data_lines:
            continue
        payload = "\n".join(line[len("data:") :].strip() for line in data_lines)
        if not payload:
            continue
        message = decode(payload)
        if isinstance(message, Response) and message.id == expected_id:
            return message

    raise TransportError("no matching response in SSE stream")


async def http_transport(url: str) -> HttpTransport:
    """基于 httpx 的 streamable-http transport（生产路径）."""
    client = httpx.AsyncClient()

    async def post(_url: str, body: str) -> str:
        resp = await client.post(
            _url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        resp.raise_for_status()
        return resp.text

    return HttpTransport(url=url, post=post, client=client)
