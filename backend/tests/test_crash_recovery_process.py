"""真进程级崩溃恢复回归（FUNC-04）：OS 硬杀子进程 → 新进程 resume.

与 test_persistence.py 中同进程 `runner.cancel()` 的模拟不同，这里用独立 Python
子进程运行真实 app lifespan，在三个关键点硬杀（Windows TerminateProcess /
POSIX SIGKILL），再起新进程调用 resume，验证：
- 规划后未派发：plan 只在 checkpoint（仓库行没有），resume 不重新规划；
- s1 完成后：resume 不重跑已完成子任务（researcher 零调用），coder 只跑未完成部分；
- 评审中：resume 不重跑任何 worker，只重做汇总 + 评审。
"""

from __future__ import annotations

import asyncio
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agent_workbench.config import Settings
from agent_workbench.core.models import TaskStatus
from agent_workbench.memory.checkpoint import CheckpointStore
from agent_workbench.memory.persistence import TaskRepository

_HARNESS = Path(__file__).with_name("crash_harness.py")


class _Child:
    def __init__(self, *args: str) -> None:
        self.proc = subprocess.Popen(  # noqa: S603 -- 固定解释器 + 仓库内 harness，参数由测试构造
            [sys.executable, str(_HARNESS), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._lines: queue.Queue[str] = queue.Queue()
        self._stderr: list[str] = []
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.put(line.rstrip("\r\n"))
        self._lines.put("__EOF__")

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr.append(line.rstrip("\r\n"))

    def stderr_text(self) -> str:
        return "\n".join(self._stderr)

    def wait_for(self, prefix: str, timeout: float = 30.0) -> str:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"timed out waiting for {prefix!r}; stderr:\n{self.stderr_text()}"
                )
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line == "__EOF__":
                raise AssertionError(
                    f"child exited before printing {prefix!r}; stderr:\n{self.stderr_text()}"
                )
            if line.startswith(prefix):
                return line

    def wait(self, timeout: float = 20.0) -> int:
        return self.proc.wait(timeout=timeout)

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()  # TerminateProcess on Windows / SIGKILL on POSIX：无清理机会
        self.proc.wait(timeout=15)


def _wait_blocked(log_path: Path, role: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log_path.is_file():
            lines = log_path.read_text(encoding="utf-8").splitlines()
            if f"BLOCKED {role}" in lines:
                return
        time.sleep(0.02)
    raise AssertionError(
        f"child never reached block point for {role}; log:\n"
        + (log_path.read_text(encoding="utf-8") if log_path.is_file() else "<missing>")
    )


def _settings(artifacts: Path) -> Settings:
    return Settings(
        _env_file=None,
        artifacts_dir=artifacts,
        checkpoint_db=artifacts / "checkpoints.db",
        state_db=artifacts / "workbench.db",
        llm_api_key=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("crash_point", "block_role"),
    [
        ("after_plan", "researcher"),
        ("after_s1", "coder"),
        ("review", "reviewer"),
    ],
)
async def test_real_process_kill_then_resume(  # noqa: PLR0915 -- 端到端断言步骤多
    tmp_path: Path, crash_point: str, block_role: str
) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    log = tmp_path / "calls.log"

    child = _Child(
        "--mode",
        "start",
        "--artifacts",
        str(artifacts),
        "--log",
        str(log),
        "--block-role",
        block_role,
    )
    try:
        tid = child.wait_for("TASK_ID=").split("=", 1)[1]
        child.wait_for("STARTED")
        _wait_blocked(log, block_role)
        assert child.proc.poll() is None  # 阻塞在目标点，而不是已崩溃退出
    finally:
        child.kill()  # 硬杀：没有 lifespan shutdown、没有 finalize

    # 进程已死：直接检查磁盘上的两个持久化源
    # Windows 上硬杀后文件锁/WAL 释放可能略有延迟，重试几次读连接
    settings = _settings(artifacts)

    async def _load_persisted() -> tuple[Any, Any]:
        last_exc: Exception | None = None
        for _ in range(40):
            try:
                row = await TaskRepository(settings.state_db).load(tid)
                snap = await CheckpointStore(settings.checkpoint_db).latest(tid)
                return row, snap
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                await asyncio.sleep(0.05)
        assert last_exc is not None
        raise last_exc

    persisted, snapshot = await _load_persisted()
    assert persisted is not None and snapshot is not None
    assert persisted.task.status is TaskStatus.RUNNING  # 来不及落 interrupted
    assert snapshot.plan is not None
    if crash_point == "after_plan":
        # 正是双源不一致场景：规划完成后只写了 checkpoint，仓库行还没有 plan
        assert persisted.plan is None
        assert snapshot.results == []
    elif crash_point == "after_s1":
        assert [r.subtask_id for r in snapshot.results] == ["s1"]
        assert [r.subtask_id for r in persisted.results] == ["s1"]
    else:
        assert sorted(r.subtask_id for r in snapshot.results) == ["s1", "s2"]

    calls_before = log.read_text(encoding="utf-8").splitlines()

    resumed = _Child(
        "--mode",
        "resume",
        "--artifacts",
        str(artifacts),
        "--log",
        str(log),
        "--task-id",
        tid,
    )
    try:
        result_line = resumed.wait_for("RESULT=", timeout=45.0)
        rc = resumed.wait()
    finally:
        resumed.kill()
    assert rc == 0, resumed.stderr_text()
    result = json.loads(result_line.split("=", 1)[1])
    calls_after = log.read_text(encoding="utf-8").splitlines()[len(calls_before) :]
    resumed_calls = [line.split(" ", 1)[1] for line in calls_after if line.startswith("CALL ")]

    # 恢复后的任务完整收口，且状态落盘
    assert result["status"] == "completed", result
    assert result["quality_status"] == "passed", result
    assert result["results"] == ["s1", "s2"], result
    assert result["review_approved"] is True, result
    assert result["has_report"] is True, result
    assert result["persisted_status"] == "completed"
    assert result["persisted_quality"] == "passed"
    assert result["persisted_results"] == ["s1", "s2"]
    assert result["persisted_plan"] is True
    assert result["persisted_review"] is True

    # 各崩溃点的恢复语义
    assert "supervisor:plan" not in resumed_calls, resumed_calls
    if crash_point == "after_plan":
        assert any(c.startswith("researcher:") for c in resumed_calls), resumed_calls
    elif crash_point == "after_s1":
        assert not any(c.startswith("researcher:") for c in resumed_calls), resumed_calls
        assert "coder:work" in resumed_calls, resumed_calls
    else:
        assert not any(c.startswith("researcher:") for c in resumed_calls), resumed_calls
        assert not any(c.startswith("coder:") for c in resumed_calls), resumed_calls
        assert "supervisor:aggregate" in resumed_calls, resumed_calls
        assert any(c.startswith("reviewer:") for c in resumed_calls), resumed_calls
