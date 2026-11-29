"""sandbox.run_python（§9.2 L6）：每任务独立沙箱，高风险强制审批.

docker 模式：network none / read-only + tmpfs / 内存与 CPU 上限 / no-new-privileges /
超时 kill / 任务结束即 remove，任务间零共享。
local 模式（AW_SANDBOX_MODE=local，能力降级声明）：subprocess + 超时杀进程树
（Windows taskkill /T，POSIX 进程组 killpg）并回收管道，
无禁网与文件系统隔离——仅用于无 Docker 环境的开发验证。
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool
from agent_workbench.tools.builtin.artifacts import resolve_safe

_TASK_ID_RE = re.compile(r"[0-9a-f]{32}")


class RunPythonArgs(BaseModel):
    code: str = Field(description="要执行的 Python 代码")


class SandboxRunPythonTool(Tool):
    name = "sandbox.run_python"
    description = "在每任务独立沙箱中执行 Python 代码（docker 模式禁网；高风险，需审批）"
    args_model = RunPythonArgs
    risk = "high"
    allowed_roles = frozenset({"coder"})
    context_fields = frozenset({"task_id"})

    def __init__(
        self,
        artifacts_dir: Path,
        mode: str = "docker",
        mem_limit: str = "512m",
        timeout_s: int = 120,
        image: str = "python:3.12-slim",
    ) -> None:
        self._root = Path(artifacts_dir)
        self._mode = mode
        self._mem_limit = mem_limit
        self._timeout_s = timeout_s
        self._image = image
        # 实例属性遮蔽基类 ClassVar：沙箱超时按构造参数动态设定（code 执行上限 + 5s 余量）
        self.timeout_s = float(timeout_s + 5)  # type: ignore[misc]

    # args_model 驱动参数（code），task_id 来自 context_fields；见 core/tool.py 说明
    async def run(self, task_id: str, code: str) -> str:  # type: ignore[override]
        if not _TASK_ID_RE.fullmatch(task_id):
            raise ValueError(f"invalid task_id (expected 32 hex chars): {task_id!r}")
        workdir = resolve_safe(self._root, f"{task_id}/sandbox")
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "code.py").write_text(code, encoding="utf-8")
        if self._mode == "docker":
            output = await asyncio.to_thread(self._run_docker, workdir)
        else:
            output = await self._run_local(workdir)
        files = sorted(
            str(p.relative_to(workdir)) for p in workdir.rglob("*") if p.name != "code.py"
        )
        return f"{output}\nartifacts({task_id}/sandbox): {files or '(none)'}"

    async def _run_local(self, workdir: Path) -> str:
        # REL-08：POSIX 用独立进程组，超时可整组 kill；Windows 走 taskkill /T
        extra: dict[str, Any] = {} if sys.platform == "win32" else {"start_new_session": True}
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "code.py",
            cwd=workdir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **extra,
        )
        try:
            # AW-10：流式读取 stdout/stderr，到上限即截断，避免进程输出撑爆内存
            stdout_chunks: list[bytes] = []
            stderr_chunks: list[bytes] = []
            MAX_STDOUT = 4000
            MAX_STDERR = 2000

            async def read_stream(stream: asyncio.StreamReader, chunks: list[bytes], limit: int) -> int:
                total = 0
                while True:
                    chunk = await stream.read(4096)
                    if not chunk:
                        break
                    remaining = limit - total
                    if remaining > 0:
                        chunks.append(chunk[:remaining])
                    total += len(chunk)
                return total

            stdout_task = asyncio.create_task(read_stream(proc.stdout, stdout_chunks, MAX_STDOUT))
            stderr_task = asyncio.create_task(read_stream(proc.stderr, stderr_chunks, MAX_STDERR))
            try:
                # 同时等待流读取完毕与进程退出，否则 returncode 可能仍是 None
                await asyncio.wait_for(
                    asyncio.gather(stdout_task, stderr_task, proc.wait()), self._timeout_s
                )
            except TimeoutError:
                await self._kill_tree(proc)
                raise
            stdout = b"".join(stdout_chunks)
            stderr = b"".join(stderr_chunks)
            return (
                f"exit={proc.returncode} (local 降级模式：无禁网隔离)\n"
                f"stdout:\n{stdout.decode(errors='replace')[:4000]}\n"
                f"stderr:\n{stderr.decode(errors='replace')[:2000]}"
            )
        finally:
            # 异常或取消时确保子进程与管道被回收
            if proc.returncode is None:
                await self._kill_tree(proc)

    async def _kill_tree(self, proc: asyncio.subprocess.Process) -> None:
        """REL-08：超时杀进程树并回收管道（避免 unclosed transport 告警）.

        Windows：taskkill /PID <pid> /T /F；taskkill 不可用时降级为只杀直接子进程。
        POSIX：killpg 整组（创建时 start_new_session=True）。
        局限：Windows 上脱离进程树的孙进程（如经服务/计划任务启动）taskkill 可能覆盖不到。
        """
        if sys.platform == "win32":
            taskkill = shutil.which("taskkill")
            if taskkill is not None:
                killer = await asyncio.create_subprocess_exec(
                    taskkill,
                    "/PID",
                    str(proc.pid),
                    "/T",
                    "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await killer.wait()
            else:
                with suppress(ProcessLookupError):
                    proc.kill()
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                with suppress(ProcessLookupError):
                    proc.kill()
        # communicate() 读完并关闭 stdout/stderr 管道，回收子进程
        try:
            await asyncio.wait_for(proc.communicate(), 5)
        except TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    def _run_docker(self, workdir: Path) -> str:
        import docker  # 无官方 stub，由 pyproject [tool.mypy.overrides] ignore_missing_imports 处理

        client = docker.from_env()
        container = client.containers.create(
            self._image,
            command=["python", "/work/code.py"],
            network_mode="none",
            read_only=True,
            tmpfs={"/tmp": "size=64m"},  # noqa: S108 -- 容器内 tmpfs 挂载点，非宿主机临时文件
            mem_limit=self._mem_limit,
            nano_cpus=int(0.5 * 1e9),
            pids_limit=128,
            user="65534:65534",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            # SEC-08：禁用共享 IPC 命名空间 + 限制文件句柄，防止跨容器 IPC 与 fd 耗尽
            ipc_mode="private",
            ulimits=[
                {"name": "nofile", "soft": 1024, "hard": 4096},
                {"name": "nproc", "soft": 128, "hard": 256},
            ],
            working_dir="/work",
            volumes={str(workdir): {"bind": "/work", "mode": "rw"}},
        )
        exit_code: int | None = None
        try:
            container.start()
            try:
                exit_code = container.wait(timeout=self._timeout_s)["StatusCode"]
            except Exception as exc:  # docker-py 超时异常类型不一，一律 kill
                container.kill()
                raise TimeoutError(f"sandbox exceeded {self._timeout_s}s") from exc
            # AW-10：流式读取日志，到上限即截断
            log_stream = container.logs(stdout=True, stderr=True, stream=True)
            log_chunks: list[bytes] = []
            log_size = 0
            MAX_LOG = 6000
            for chunk in log_stream:
                remaining = MAX_LOG - log_size
                if remaining <= 0:
                    break
                data = chunk if isinstance(chunk, bytes) else chunk.encode()
                log_chunks.append(data[:remaining])
                log_size += len(data)
            logs = b"".join(log_chunks).decode(errors="replace")
        finally:
            container.remove(force=True)
            # L1：释放 docker-py 客户端持有的连接池，避免每次沙箱任务泄漏 HTTP 连接
            close = getattr(client, "close", None)
            if close is not None:
                close()
        return f"exit={exit_code} (docker: network=none, read-only)\n{logs[:6000]}"
