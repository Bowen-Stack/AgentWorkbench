"""沙箱测试：local 降级模式确定性验证；docker 模式需 daemon（不可用则 skip）.

docker 模式的禁网/只读/资源上限断言在 daemon 可用时执行；
本机无 daemon 时按计划书 §15 走 local 降级（能力降级已在工具输出中声明）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from app.config import Settings
from app.core.bus import MessageBus
from app.core.loop import Orchestrator
from app.core.models import EventType, Task, TaskStatus, ToolCall
from app.core.state import State
from app.llm.mock import MockProvider
from app.llm.provider import LLMResponse
from app.security.policy import ApprovalGate
from app.tools import build_registry
from app.tools.sandbox.runner import SandboxRunPythonTool

from tests.helpers import docker_available


async def test_local_sandbox_runs_and_writes_artifact(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=10)
    result = await tool.run(
        task_id="t1", code="print('hello sandbox')\nopen('out.txt', 'w').write('data')"
    )
    assert "hello sandbox" in result
    assert "local 降级模式" in result
    assert (tmp_path / "t1" / "sandbox" / "out.txt").read_text(encoding="utf-8") == "data"


async def test_local_sandbox_timeout_kill(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=1)
    with pytest.raises(TimeoutError):
        await tool.run(task_id="t2", code="import time; time.sleep(30)")


async def test_sandbox_high_risk_forces_approval(tmp_path: Path) -> None:
    settings = Settings(
        artifacts_dir=tmp_path, llm_api_key=None, sandbox_mode="local", approval_timeout_s=0
    )
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        provider = MockProvider(
            script=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(
                            name="sandbox.run_python",
                            arguments={"task_id": "t3", "code": "print(1)"},
                        )
                    ],
                    tokens=50,
                ),
                LLMResponse(content="不应到达", tokens=10),
            ]
        )
        gate = ApprovalGate(bus, settings.approval_timeout_s)
        orchestrator = Orchestrator(
            provider, build_registry(settings), bus, settings, gate, role="coder"
        )
        state = State(task=Task(title="t", goal="g"))
        await orchestrator.run(state)
        assert state.task.status is TaskStatus.FAILED
        assert "approval timeout" in (state.error or "")
        types = [e.type for e in bus.history(state.task.id)]
        assert EventType.APPROVAL_REQUIRED in types
        assert not (tmp_path / "t3" / "sandbox" / "code.py").exists()
    finally:
        await bus.stop()


async def test_sandbox_approved_then_executes(tmp_path: Path) -> None:
    settings = Settings(
        artifacts_dir=tmp_path, llm_api_key=None, sandbox_mode="local", approval_timeout_s=5
    )
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        provider = MockProvider(
            script=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(
                            name="sandbox.run_python",
                            arguments={"task_id": "t4", "code": "print('approved run')"},
                        )
                    ],
                    tokens=50,
                ),
                LLMResponse(content="沙箱执行完成。", tokens=20),
            ]
        )
        gate = ApprovalGate(bus, settings.approval_timeout_s)
        orchestrator = Orchestrator(
            provider, build_registry(settings), bus, settings, gate, role="coder"
        )
        state = State(task=Task(title="t", goal="g"))
        runner = asyncio.create_task(orchestrator.run(state))
        while gate.pending_request(state.task.id) is None:
            await asyncio.sleep(0.01)
        request = gate.pending_request(state.task.id)
        assert gate.decide(state.task.id, request.id, True)
        await runner

        assert state.task.status is TaskStatus.COMPLETED
        tool_result = next(
            e.payload["result"] for e in bus.history(state.task.id) if e.type is EventType.TOOL_RESULT
        )
        assert "approved run" in tool_result
    finally:
        await bus.stop()


@pytest.mark.skipif(not docker_available(), reason="Docker daemon unavailable")
async def test_docker_sandbox_network_none(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="docker", timeout_s=90)
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('example.com', 80), timeout=3)\n"
        "    print('NET_OK')\n"
        "except OSError:\n"
        "    print('NET_BLOCKED')\n"
    )
    result = await tool.run(task_id="td", code=code)
    assert "NET_BLOCKED" in result
    assert "network=none" in result
