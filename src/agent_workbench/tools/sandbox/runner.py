"""sandbox.run_python（L6）：每任务独立沙箱，高风险强制审批.

docker 模式：network none / read-only + tmpfs / 内存与 CPU 上限 / no-new-privileges /
超时 kill / 任务结束即 remove，任务间零共享。
错误口径：daemon 连接失败报「Docker sandbox service is unavailable」；基础镜像缺失且
拉取失败报「Docker sandbox image ... is not available and could not be pulled」，
两者保留原始异常类型/原因，便于部署时区分网络/镜像问题。
local 模式（AW_SANDBOX_MODE=local，能力降级声明）：subprocess + 超时杀进程树
（Windows taskkill /T，POSIX 进程组 killpg）并回收管道，
无禁网与文件系统隔离——仅用于无 Docker 环境的开发验证。
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import signal
import sys
import tarfile
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

import structlog
from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool
from agent_workbench.tools.builtin.artifacts import resolve_safe

if TYPE_CHECKING:
    from agent_workbench.observability.metrics import RuntimeHealth

_TASK_ID_RE = re.compile(r"[0-9a-f]{32}")
_SANDBOX_TMP = "/tmp"  # noqa: S108 -- isolated container mount, not a host temp path
_SANDBOX_SHM = "/dev/shm"  # noqa: S108 -- isolated in-container tmpfs
_TIMEOUT_EXIT = 124
_MAX_OUTPUT_FILES = 128
_CANCEL_CLEANUP_TIMEOUT_S = 15.0

logger = structlog.get_logger()


class _SandboxCancelled(Exception):
    """沙箱执行线程观察到取消信号（由外层协程转换为 CancelledError）."""


class RunPythonArgs(BaseModel):
    code: str = Field(description="要执行的 Python 代码")


class SandboxRunPythonTool(Tool):
    name = "sandbox.run_python"
    description = "在每任务独立沙箱中执行 Python 代码（docker 模式禁网；高风险，需审批）"
    args_model = RunPythonArgs
    risk = "high"
    allowed_roles = frozenset({"coder"})
    context_fields = frozenset({"task_id"})

    def __init__(  # noqa: PLR0913 -- 沙箱治理参数与可选运行时健康回调
        self,
        artifacts_dir: Path,
        mode: str = "docker",
        mem_limit: str = "512m",
        timeout_s: int = 120,
        image: str = "python:3.12-slim",
        *,
        runtime_health: RuntimeHealth | None = None,
    ) -> None:
        self._root = Path(artifacts_dir)
        self._runtime_health = runtime_health
        self._mode = mode
        self._mem_limit = mem_limit
        self._timeout_s = timeout_s
        self._image = image
        if mode == "docker" and "@sha256:" not in image:
            logger.warning(
                "sandbox image uses a mutable tag; production should pin @sha256 digest",
                image=image,
            )
        # 实例属性遮蔽基类 ClassVar：沙箱超时按构造参数动态设定（code 执行上限 + 5s 余量）
        self.timeout_s = float(timeout_s + 5)  # type: ignore[misc]

    # args_model 驱动参数（code），task_id 来自 context_fields；见 core/tool.py 说明
    async def run(self, task_id: str, code: str) -> str:  # type: ignore[override]
        if not _TASK_ID_RE.fullmatch(task_id):
            raise ValueError(f"invalid task_id (expected 32 hex chars): {task_id!r}")
        workdir = resolve_safe(self._root, f"{task_id}/sandbox")
        workdir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread((workdir / "code.py").write_text, code, encoding="utf-8")
        if self._mode == "docker":
            try:
                output = await self._run_docker_cancellable(workdir, task_id)
            except RuntimeError as exc:
                if self._runtime_health is not None:
                    self._runtime_health.mark("sandbox", str(exc))
                raise
            if self._runtime_health is not None:
                self._runtime_health.clear("sandbox")
        else:
            output = await self._run_local(workdir)
        files = await asyncio.to_thread(
            lambda: sorted(
                str(p.relative_to(workdir)) for p in workdir.rglob("*") if p.name != "code.py"
            )
        )
        return f"{output}\nartifacts({task_id}/sandbox): {files or '(none)'}"

    async def _run_docker_cancellable(self, workdir: Path, task_id: str) -> str:
        """在线程中执行 docker，同时把取消信号转成取消事件并等待容器/卷清理完成."""
        cancel_event = threading.Event()
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(None, self._run_docker, workdir, cancel_event, task_id)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            cancel_event.set()
            # 等执行线程 kill/remove 容器与卷后再向上抛取消，避免留下运行中容器
            try:
                await asyncio.wait_for(asyncio.shield(future), timeout=_CANCEL_CLEANUP_TIMEOUT_S)
            except (Exception, asyncio.CancelledError):  # noqa: BLE001 -- cleanup best-effort
                logger.warning(
                    "sandbox cancellation cleanup did not finish in time", task_id=task_id
                )
            raise

    async def _run_local(self, workdir: Path) -> str:
        # POSIX 用独立进程组，超时可整组 kill；Windows 走 taskkill /T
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
            # 流式读取 stdout/stderr，到上限即截断，避免进程输出撑爆内存
            stdout_chunks: list[bytes] = []
            stderr_chunks: list[bytes] = []
            MAX_STDOUT = 4000
            MAX_STDERR = 2000

            async def read_stream(
                stream: asyncio.StreamReader | None, chunks: list[bytes], limit: int
            ) -> int:
                if stream is None:
                    return 0
                total = 0
                # 读满 limit 即停止，不再继续把子进程的无限输出读进内存丢弃。
                # 旧实现 total 无界增长、读循环永不中断，一个 `while True: print(...)`
                # 会让读取任务持续运行到超时，白耗 CPU/内存。停止读取后子进程的 stdout
                # 管道会在写满时阻塞，由外层 wait_for(timeout) 触发 kill。
                while total < limit:
                    chunk = await stream.read(min(4096, limit - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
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
        """超时杀进程树并回收管道（避免 unclosed transport 告警）.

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

    def _run_docker(  # noqa: PLR0912, PLR0915 -- docker 生命周期与清理集中在一个事务块
        self,
        workdir: Path,
        cancel_event: threading.Event | None = None,
        task_id: str = "",
    ) -> str:
        import docker  # 无官方 stub，由 pyproject [tool.mypy.overrides] ignore_missing_imports 处理

        try:
            client = docker.from_env()
        except Exception as exc:
            raise RuntimeError(
                "Docker sandbox service is unavailable (cannot connect to Docker daemon): "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        ping = getattr(client, "ping", None)
        if callable(ping):
            try:
                ping()
            except Exception as exc:
                with suppress(Exception):
                    client.close()
                raise RuntimeError(
                    "Docker sandbox service is unavailable (cannot connect to Docker daemon): "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
        container = None
        volume = None
        exit_code: int | None = None
        logs = ""
        watcher_done = threading.Event()
        watcher: threading.Thread | None = None
        try:
            try:
                client.images.get(self._image)
            except docker.errors.ImageNotFound:
                try:
                    client.images.pull(self._image)
                except Exception as pull_exc:
                    raise RuntimeError(
                        f"Docker sandbox image '{self._image}' is not available locally "
                        f"and could not be pulled: {type(pull_exc).__name__}: {pull_exc}"
                    ) from pull_exc
            except docker.errors.DockerException as exc:
                raise RuntimeError(
                    "Docker sandbox service is unavailable (cannot connect to Docker daemon): "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            # Per-task anonymous-style volume: no host bind path is exposed to the daemon,
            # and the root filesystem can stay read-only.
            volume_name = f"aw-sandbox-{uuid4().hex}"
            volume = client.volumes.create(name=volume_name)
            container = client.containers.create(
                self._image,
                command=["sleep", str(self._timeout_s + 10)],
                network_mode="none",
                read_only=True,
                volumes={volume_name: {"bind": _SANDBOX_TMP, "mode": "rw"}},
                tmpfs={_SANDBOX_SHM: "size=16m"},
                mem_limit=self._mem_limit,
                nano_cpus=int(0.5 * 1e9),
                pids_limit=128,
                user="65534:65534",
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                ipc_mode="private",
                labels={"aw.sandbox.managed": "true", "aw.task_id": task_id},
                ulimits=[
                    {"name": "nofile", "soft": 1024, "hard": 4096},
                    {"name": "nproc", "soft": 128, "hard": 256},
                ],
            )
            container.start()
            if cancel_event is not None:
                watcher = threading.Thread(
                    target=_watch_cancel, args=(container, cancel_event, watcher_done), daemon=True
                )
                watcher.start()
            if cancel_event is not None and cancel_event.is_set():
                raise _SandboxCancelled()
            container.put_archive(_SANDBOX_TMP, _code_archive(workdir / "code.py"))
            if cancel_event is not None and cancel_event.is_set():
                raise _SandboxCancelled()
            result = container.exec_run(
                ["timeout", str(self._timeout_s), "python", f"{_SANDBOX_TMP}/code.py"],
                demux=True,
            )
            exit_code = result.exit_code
            stdout = result.output[0] or b""
            stderr = result.output[1] or b""
            logs = (stdout + stderr).decode(errors="replace")
            if cancel_event is not None and cancel_event.is_set():
                raise _SandboxCancelled()
            if exit_code == _TIMEOUT_EXIT:
                raise TimeoutError(f"sandbox exceeded {self._timeout_s}s")
            _copy_sandbox_output(container, workdir)
        except _SandboxCancelled:
            raise
        except docker.errors.ImageNotFound as exc:
            raise RuntimeError(
                f"Docker sandbox image '{self._image}' is not available: {exc}"
            ) from exc
        except docker.errors.DockerException as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise _SandboxCancelled() from exc
            raise RuntimeError(
                "Docker sandbox service is unavailable (Docker daemon or sandbox API error); "
                f"refusing to fall back to unsandboxed execution: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            active_error = sys.exc_info()[1]
            watcher_done.set()
            if watcher is not None:
                watcher.join(timeout=2)
            cleanup_errors: list[Exception] = []
            close = cast("Callable[[], object] | None", getattr(client, "close", None))
            cleanups: list[Callable[[], object]] = [
                lambda: container.remove(force=True) if container is not None else None,
                lambda: volume.remove(force=True) if volume is not None else None,
                lambda: close() if close is not None else None,
            ]
            for cleanup in cleanups:
                try:
                    cleanup()
                except Exception as exc:  # noqa: BLE001 -- continue every resource cleanup
                    cleanup_errors.append(exc)
            if cleanup_errors:
                detail = "; ".join(type(exc).__name__ for exc in cleanup_errors)
                if active_error is not None:
                    active_error.add_note(f"sandbox cleanup also failed: {detail}")
                else:
                    raise RuntimeError(f"sandbox cleanup failed: {detail}") from cleanup_errors[0]
        return f"exit={exit_code} (docker: network=none, read-only)\n{logs[:6000]}"


def _watch_cancel(container: Any, cancel_event: threading.Event, done: threading.Event) -> None:
    """后台线程：观测到取消信号时尽力 kill 容器，让阻塞的 exec_run 尽快返回."""
    while not done.wait(0.05):
        if cancel_event.is_set():
            try:
                container.kill()
            except Exception:
                logger.debug("sandbox kill on cancel failed", exc_info=True)
            return


def _code_archive(code_path: Path) -> bytes:
    buffer = io.BytesIO()
    data = code_path.read_bytes()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("code.py")
        info.size = len(data)
        info.mode = 0o444
        info.uid = info.gid = 65534
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _copy_sandbox_output(container: Any, workdir: Path) -> None:
    """Copy regular files only, with archive traversal and extraction-size guards."""
    stream, _stat = container.get_archive(_SANDBOX_TMP)
    payload = bytearray()
    for chunk in stream:
        payload.extend(chunk)
        if len(payload) > 64 * 1_048_576:
            raise ValueError("sandbox output archive exceeds 64 MiB")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:*") as archive:
        members = archive.getmembers()
        if len(members) > _MAX_OUTPUT_FILES:
            raise ValueError("sandbox output contains too many files")
        for member in members:
            path = PurePosixPath(member.name)
            parts = path.parts
            if parts and parts[0] in {"work", "tmp"}:
                parts = parts[1:]
            relative = Path(*parts)
            if not relative.parts or relative.parts == (".",) or relative.name == "code.py":
                continue
            if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
                raise ValueError("unsafe sandbox output archive entry")
            destination = resolve_safe(workdir, str(relative))
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if member.size > 16 * 1_048_576:
                raise ValueError("sandbox output file exceeds 16 MiB")
            source = archive.extractfile(member)
            if source is None:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read())
