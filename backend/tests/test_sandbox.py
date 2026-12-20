"""沙箱测试：local 降级模式确定性验证；docker 模式需 daemon（不可用则 skip）.

docker 模式的禁网/只读/资源上限断言在 daemon 可用时执行；
本机无 daemon 时按计划书走 local 降级（能力降级已在工具输出中声明）。
"""

from __future__ import annotations

import asyncio
import io
import os
import tarfile
from pathlib import Path

import docker
import pytest

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import Orchestrator
from agent_workbench.core.models import (
    EventType,
    LLMResponse,
    Task,
    TaskStatus,
    ToolCall,
    ToolErrorCode,
)
from agent_workbench.core.registry import ToolContext
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider
from agent_workbench.tools import build_registry, default_registry
from agent_workbench.tools.sandbox.runner import SandboxRunPythonTool, _copy_sandbox_output
from tests.helpers import docker_available


def test_sandbox_output_archive_rejects_traversal(tmp_path: Path) -> None:
    """C-E-002：归档产物提取必须拒绝 ../ 与符号链接，防止逃出任务目录."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        evil = tarfile.TarInfo("../../evil.txt")
        evil.size = 5
        archive.addfile(evil, io.BytesIO(b"pwned"))
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)

    class FakeContainer:
        def get_archive(self, path: str) -> tuple:
            return io.BytesIO(buffer.getvalue()), {}

    workdir = tmp_path / ("e" * 32) / "sandbox"
    workdir.mkdir(parents=True)
    try:
        _copy_sandbox_output(FakeContainer(), workdir)  # type: ignore[arg-type]
    except ValueError as exc:
        assert "unsafe sandbox output archive entry" in str(exc)
    else:
        raise AssertionError("unsafe archive was accepted")
    assert not (tmp_path.parent / "evil.txt").exists()
    assert list(workdir.iterdir()) == []


async def test_local_sandbox_runs_and_writes_artifact(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=10)
    task_id = "1" * 32
    result = await tool.run(
        task_id=task_id, code="print('hello sandbox')\nopen('out.txt', 'w').write('data')"
    )
    assert "hello sandbox" in result
    assert "local 降级模式" in result
    assert (tmp_path / task_id / "sandbox" / "out.txt").read_text(encoding="utf-8") == "data"


async def test_sandbox_rejects_traversal_task_id(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=10)
    for bad_id in ("../outside", "..", "a" * 31, "A" * 32, str(tmp_path.parent)):
        with pytest.raises(ValueError, match="invalid task_id"):
            await tool.run(task_id=bad_id, code="print('pwned')")
    assert not (tmp_path.parent / "outside").exists()
    entries = await asyncio.to_thread(lambda: list(tmp_path.iterdir()))
    assert entries == []


async def test_sandbox_task_id_injected_from_context(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None, sandbox_mode="local")
    registry = build_registry(settings)
    schema = next(
        s for s in registry.schemas_for("coder") if s["function"]["name"] == "sandbox.run_python"
    )
    assert "task_id" not in schema["function"]["parameters"]["properties"]

    call = ToolCall(
        name="sandbox.run_python",
        arguments={"code": "print(1)", "task_id": "../evil"},
    )
    result = await registry.call("coder", call, ToolContext(task_id="6" * 32, role="coder"))
    assert result.error is None
    assert (tmp_path / ("6" * 32) / "sandbox" / "code.py").is_file()
    assert not (tmp_path.parent / "evil").exists()


async def test_tool_error_codes(tmp_path: Path) -> None:
    registry = default_registry(tmp_path)
    denied = await registry.call(
        "researcher", ToolCall(name="sandbox.run_python", arguments={"code": "x"})
    )
    assert denied.error_code is ToolErrorCode.NOT_PERMITTED

    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=1)
    registry.register(tool)
    timed_out = await registry.call(
        "coder",
        ToolCall(name="sandbox.run_python", arguments={"code": "import time; time.sleep(5)"}),
        ToolContext(task_id="7" * 32, role="coder"),
    )
    assert timed_out.error_code is ToolErrorCode.TIMEOUT


async def test_local_sandbox_timeout_kill(tmp_path: Path) -> None:
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=1)
    with pytest.raises(TimeoutError):
        await tool.run(task_id="2" * 32, code="import time; time.sleep(30)")


async def test_local_sandbox_cancel_kills_process_tree(tmp_path: Path) -> None:
    """AW3-07：取消沙箱执行时尽快终止 local 子进程，不继续到代码结束."""
    task_id = "9" * 32
    workdir = tmp_path / task_id / "sandbox"
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=30)
    code = (
        "open('started.txt', 'w').write('1')\n"
        "import time\n"
        "time.sleep(10)\n"
        "open('late.txt', 'w').write('late')\n"
    )
    task = asyncio.create_task(tool.run(task_id=task_id, code=code))
    try:
        async with asyncio.timeout(10):
            while not (workdir / "started.txt").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
    await asyncio.sleep(0.3)
    assert not (workdir / "late.txt").exists()


@pytest.mark.skipif(
    os.name == "nt" or not docker_available(),
    reason="Linux container sandbox integration requires a Linux Docker daemon",
)
async def test_docker_sandbox_cancel_stops_container_and_cleans_volume(tmp_path: Path) -> None:
    """AW3-07：取消 docker 沙箱执行会 kill 容器并清理卷，不留运行中容器."""
    image = os.environ.get("AW_SANDBOX_IMAGE", "python:3.12-slim")
    client = docker.from_env()
    before_volumes = {v.name for v in client.volumes.list()}
    task_id = "c" * 32
    label_filter = {"label": f"aw.task_id={task_id}"}
    tool = SandboxRunPythonTool(tmp_path, mode="docker", timeout_s=60, image=image)
    code = (
        "open('/tmp/started', 'w').write('1')\n"
        "import time\n"
        "time.sleep(30)\n"
        "open('/tmp/late', 'w').write('late')\n"
    )
    task = asyncio.create_task(tool.run(task_id=task_id, code=code))
    try:
        async with asyncio.timeout(30):
            while not client.containers.list(filters=label_filter):  # noqa: ASYNC110
                await asyncio.sleep(0.1)
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            async with asyncio.timeout(20):
                await task
        assert client.containers.list(all=True, filters=label_filter) == []
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        # 兜底清理：测试失败时也不留下容器/卷
        for container in client.containers.list(all=True, filters=label_filter):
            container.remove(force=True)
        for volume in client.volumes.list():
            if volume.name not in before_volumes and volume.name.startswith("aw-sandbox-"):
                volume.remove(force=True)
        client.close()
    # 取消后的产物不应被复制出来
    assert not (tmp_path / task_id / "sandbox" / "late").exists()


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
                            arguments={"task_id": "3" * 32, "code": "print(1)"},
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
        assert not (tmp_path / ("3" * 32) / "sandbox" / "code.py").exists()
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
                            arguments={"task_id": "4" * 32, "code": "print('approved run')"},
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
        request = await gate.wait_pending(state.task.id)
        assert gate.decide(state.task.id, request.id, True)
        await runner

        assert state.task.status is TaskStatus.COMPLETED
        tool_result = next(
            e.payload["result"]
            for e in bus.history(state.task.id)
            if e.type is EventType.TOOL_RESULT
        )
        assert "approved run" in tool_result
    finally:
        await bus.stop()


@pytest.mark.skipif(
    os.name == "nt" or not docker_available(),
    reason="Linux container sandbox integration requires a Linux Docker daemon",
)
async def test_docker_sandbox_network_none(tmp_path: Path) -> None:
    image = os.environ.get("AW_SANDBOX_IMAGE", "python:3.12-slim")
    client = docker.from_env()
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        client.images.pull(image)
    finally:
        client.close()
    tool = SandboxRunPythonTool(tmp_path, mode="docker", timeout_s=90, image=image)
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('example.com', 80), timeout=3)\n"
        "    print('NET_OK')\n"
        "except OSError:\n"
        "    print('NET_BLOCKED')\n"
        "open('/tmp/out.txt', 'w').write('sandbox-artifact')\n"
    )
    result = await tool.run(task_id="d" * 32, code=code)
    assert "NET_BLOCKED" in result
    assert "network=none" in result
    # Archive-based sibling transfer also retrieves generated artifacts.
    assert (tmp_path / ("d" * 32) / "sandbox" / "out.txt").read_text(encoding="utf-8") == (
        "sandbox-artifact"
    )


async def test_docker_sandbox_distinguishes_daemon_and_image_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """补充需求：连接不上 Docker 与镜像缺失/下载失败给出不同明确错误."""
    tool = SandboxRunPythonTool(tmp_path, mode="docker", timeout_s=5)

    def no_daemon(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise docker.errors.DockerException("Error while fetching server API version")

    monkeypatch.setattr(docker, "from_env", no_daemon)
    with pytest.raises(RuntimeError, match="service is unavailable"):
        await tool.run(task_id="e" * 32, code="print(1)")

    class PingFailClient:
        def ping(self) -> None:
            raise docker.errors.DockerException("connection refused")

        def close(self) -> None:
            pass

    monkeypatch.setattr(docker, "from_env", PingFailClient)
    with pytest.raises(RuntimeError, match="cannot connect to Docker daemon"):
        await tool.run(task_id="e" * 32, code="print(1)")

    class MissingImageClient:
        class Images:
            @staticmethod
            def get(image: str) -> None:
                raise docker.errors.ImageNotFound("not found")

            @staticmethod
            def pull(image: str) -> None:
                raise docker.errors.APIError("pull failed: network unreachable")

        images = Images()

        def ping(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(docker, "from_env", MissingImageClient)
    with pytest.raises(RuntimeError, match=r"image .* could not be pulled"):
        await tool.run(task_id="e" * 32, code="print(1)")
