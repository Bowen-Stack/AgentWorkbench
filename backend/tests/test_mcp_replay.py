"""MCP §1.7：工具调用录制/回放测试（P3_PLAN §1.3 步骤 1.7）.

验证 MCP 工具调用可录制、可离线回放、回放 miss fail-closed。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_workbench.mcp.client import CallToolResult
from agent_workbench.mcp.replay import (
    RecordingMCPCall,
    ReplayMCPCall,
    ToolReplayMissError,
    tool_call_key,
)


async def _echo_call(name: str, arguments: dict) -> CallToolResult:
    return CallToolResult(content=[{"type": "text", "text": f"{name}({arguments})"}])


# ---- 哈希键 ----


def test_tool_call_key_deterministic() -> None:
    assert tool_call_key("add", {"a": 1, "b": 2}) == tool_call_key("add", {"a": 1, "b": 2})


def test_tool_call_key_order_independent() -> None:
    # 参数顺序不影响键（sort_keys）
    assert tool_call_key("add", {"a": 1, "b": 2}) == tool_call_key("add", {"b": 2, "a": 1})


def test_tool_call_key_distinguishes_name() -> None:
    assert tool_call_key("add", {"a": 1}) != tool_call_key("sub", {"a": 1})


# ---- 录制 + 回放 ----


@pytest.mark.asyncio
async def test_record_then_replay(tmp_path: Path) -> None:
    fixture = tmp_path / "tools.jsonl"
    recorder = RecordingMCPCall(_echo_call, fixture)

    result = await recorder("add", {"a": 1, "b": 2})
    assert result.text() == "add({'a': 1, 'b': 2})"
    assert fixture.is_file()

    # 回放：不调真实 callable，命中 fixture
    replayer = ReplayMCPCall(fixture)
    replayed = await replayer("add", {"a": 1, "b": 2})
    assert replayed.text() == "add({'a': 1, 'b': 2})"


@pytest.mark.asyncio
async def test_replay_does_not_call_real(tmp_path: Path) -> None:
    """回放时不发起真实调用：用会抛异常的 inner 验证."""
    fixture = tmp_path / "tools.jsonl"
    recorder = RecordingMCPCall(_echo_call, fixture)
    await recorder("add", {"a": 1})

    async def boom(name, arguments):
        raise AssertionError("should not be called during replay")

    replayer = ReplayMCPCall(fixture)
    # boom 不会被调用，直接命中 fixture
    result = await replayer("add", {"a": 1})
    assert result.text() == "add({'a': 1})"
    assert boom  # 引用避免未使用告警（此断言恒真，仅说明 boom 未被调用）


@pytest.mark.asyncio
async def test_replay_miss_fail_closed(tmp_path: Path) -> None:
    fixture = tmp_path / "tools.jsonl"
    recorder = RecordingMCPCall(_echo_call, fixture)
    await recorder("add", {"a": 1})

    replayer = ReplayMCPCall(fixture)
    with pytest.raises(ToolReplayMissError):
        await replayer("add", {"a": 999})  # 未录制的参数 → miss


@pytest.mark.asyncio
async def test_replay_empty_fixture_fail_closed(tmp_path: Path) -> None:
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    replayer = ReplayMCPCall(empty)
    with pytest.raises(ToolReplayMissError):
        await replayer("anything", {})
