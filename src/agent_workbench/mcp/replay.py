"""MCP：工具调用录制/回放（步骤 1.7）.

AgentWorkbench 的「离线可跑」原则要求：任何能力都能脱离真实外部依赖离线回归。

现有 `llm/replay.py` 的 record/replay 只覆盖 **LLM 轨迹**（`LLMResponse`），不覆盖
工具执行结果——因为 builtin 工具（fake 浏览器、本地文件写入）在回放时是确定性的。

但 MCP 工具调用**外部进程/网络服务**，回放时若 server 不在线就会失败。因此需要
一个对称的「工具结果录制/回放」层：

- **录制**：把 MCP `call_tool` 的真实结果（工具名 + 参数 + 结果）追加到 fixture。
- **回放**：按（工具名 + 参数哈希）命中 fixture 返回录制结果，不发起真实调用；
  miss 即报错（与 `ReplayMissError` 的 fail-closed 语义一致）。

设计要点（面试可讲）：
- **分层回放**：LLM 轨迹回放（管「模型想干什么」）与工具结果回放（管「工具
  实际返回什么」）是两层，正交组合才能做到「改 prompt 或改工具实现都能独立回归」。
- **fail-closed**：回放 miss 立即报错而非静默调用真实 server，避免「以为是离线
  回归、实际打到了真实外部服务」的假象。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agent_workbench.core.models import utcnow
from agent_workbench.mcp.client import CallToolResult
from agent_workbench.mcp.tool import MCPToolCallable


class ToolReplayMissError(Exception):
    """回放时找不到对应的工具结果（fail-closed）."""


def tool_call_key(name: str, arguments: dict[str, Any]) -> str:
    """工具调用的稳定哈希键（工具名 + 规范化参数）."""
    payload = json.dumps({"name": name, "arguments": arguments}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class RecordingMCPCall:
    """录制 MCP 工具调用：包装真实 callable，把结果追加到 fixture."""

    def __init__(self, inner: MCPToolCallable, path: Path) -> None:
        self._inner = inner
        self._path = Path(path)

    async def __call__(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        result = await self._inner(name, arguments)
        record = {
            "key": tool_call_key(name, arguments),
            "name": name,
            "arguments": arguments,
            "result": result.model_dump(),
            "ts": utcnow().isoformat(),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return result


class ReplayMCPCall:
    """回放 MCP 工具调用：按哈希键命中 fixture，miss 即报错."""

    def __init__(self, path: Path) -> None:
        self._index: dict[str, CallToolResult] = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            self._index[record["key"]] = CallToolResult.model_validate(record["result"])

    async def __call__(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        key = tool_call_key(name, arguments)
        if key not in self._index:
            raise ToolReplayMissError(f"no recorded tool result for {name} {arguments}")
        return self._index[key]
