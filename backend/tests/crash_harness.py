"""真进程崩溃恢复测试的子进程驱动（由 test_crash_recovery_process.py 启动）.

在独立 OS 进程中运行 app lifespan + ASGI 请求：
- mode=start：创建并启动一个 research 任务；到达指定阻塞点时写日志并永久挂起，
  由父进程硬杀（TerminateProcess / SIGKILL）模拟真实崩溃。
- mode=resume：启动后调用 resume，轮询到终态，把结果以 RESULT=<json> 打到 stdout。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.models import LLMResponse, Message
from agent_workbench.llm.mock import MockProvider, research_script


class HarnessProvider(MockProvider):
    """按角色脚本响应的 MockProvider；记录每次调用到日志文件，可在指定角色挂起."""

    def __init__(self, log_path: Path, block_role: str | None) -> None:
        super().__init__(by_role=research_script())
        self._log_path = log_path
        self._block_role = block_role
        self._blocked = False
        self.calls: list[str] = []
        # 阻塞前等待持久化前置条件（例如 s1 已落库），由 harness 注入
        self.ready: Any = None

    def _log(self, line: str) -> None:
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        role = self._detect_role(messages)
        last = messages[-1].content if messages else ""
        if "请输出任务拆解计划 JSON" in last:
            marker = "plan"
        elif "请基于以上结果撰写" in last:
            marker = "aggregate"
        elif "请输出评审结论 JSON" in last:
            marker = "review-json"
        else:
            marker = "work"
        call = f"{role}:{marker}"
        self.calls.append(call)
        self._log(f"CALL {call}")
        if self._block_role == role and not self._blocked:
            if self.ready is not None:
                await self.ready()
            self._blocked = True
            self._log(f"BLOCKED {role}")
            await asyncio.Event().wait()
        return await super().generate(messages, tools)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["start", "resume"], required=True)
    parser.add_argument("--artifacts", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--block-role", default="")
    parser.add_argument("--task-id", default="")
    return parser.parse_args()


def _emit(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


async def _run(args: argparse.Namespace) -> int:  # noqa: PLR0915
    artifacts = Path(args.artifacts)
    settings = Settings(
        _env_file=None,
        artifacts_dir=artifacts,
        checkpoint_db=artifacts / "checkpoints.db",
        state_db=artifacts / "workbench.db",
        llm_api_key=None,
        # 单并发保证子任务按 s1 → s2 顺序执行，崩溃点可确定复现
        concurrency=1,
    )
    provider = HarnessProvider(Path(args.log), args.block_role or None)
    app = create_app(settings)
    app.state.container.provider_factory = lambda s, m: provider

    async def _ready_for_block() -> None:
        """等到该崩溃点要求的数据已经真正落盘（两个持久化源均可见）后再阻塞."""
        while True:
            container = app.state.container
            for tid in list(app.state.states):
                snapshot = await container.checkpoint.latest(tid)
                persisted = await container.repository.load(tid)
                if snapshot is None or persisted is None:
                    continue
                if args.block_role == "researcher":
                    if snapshot.plan is not None:
                        return
                elif args.block_role == "coder":
                    if (
                        snapshot.plan is not None
                        and len(snapshot.results) >= 1
                        and len(persisted.results) >= 1
                    ):
                        return
                elif args.block_role == "reviewer":
                    if len(snapshot.results) >= 2 and len(persisted.results) >= 2:
                        return
                else:
                    return
            await asyncio.sleep(0.02)

    if args.block_role:
        provider.ready = _ready_for_block
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            if args.mode == "start":
                created = await client.post(
                    "/api/v1/tasks",
                    json={"title": "crash-test", "goal": "调研趋势", "mode": "research"},
                )
                created.raise_for_status()
                tid = created.json()["id"]
                _emit(f"TASK_ID={tid}")
                started = await client.post(f"/api/v1/tasks/{tid}/start")
                started.raise_for_status()
                _emit("STARTED")
                # 等待父进程在阻塞点硬杀；正常不会走到这里退出
                await asyncio.Event().wait()
                return 0

            tid = args.task_id
            resumed = await client.post(f"/api/v1/tasks/{tid}/resume")
            if resumed.status_code != 200:
                _emit(f"RESUME_FAILED={resumed.status_code}:{resumed.text}")
                return 2
            service = app.state.service
            deadline = time.monotonic() + 30
            while True:
                state = service.states[tid]
                if state.task.status.value in ("completed", "failed", "cancelled"):
                    break
                if time.monotonic() > deadline:
                    _emit("TIMEOUT waiting for terminal state")
                    return 3
                await asyncio.sleep(0.02)
            # 等 runner 的 done 回调 → finalize 落盘（终态必须先到仓库）
            persisted = None
            while time.monotonic() < deadline:
                await asyncio.sleep(0.02)
                if service._finalizers:
                    await asyncio.gather(*tuple(service._finalizers), return_exceptions=True)
                persisted = await app.state.container.repository.load(tid)
                if persisted is not None and persisted.task.status.value == state.task.status.value:
                    break
            result = {
                "status": state.task.status.value,
                "quality_status": state.task.quality_status.value,
                "phase": state.phase.value,
                "results": sorted(r.subtask_id for r in state.results),
                "review_approved": state.review.approved if state.review is not None else None,
                "has_report": bool(state.final_output),
                "error": state.error,
                "calls": provider.calls,
                "persisted_status": persisted.task.status.value if persisted else None,
                "persisted_quality": (persisted.task.quality_status.value if persisted else None),
                "persisted_results": (
                    sorted(r.subtask_id for r in persisted.results) if persisted else []
                ),
                "persisted_plan": persisted.plan is not None if persisted else False,
                "persisted_review": (
                    persisted.review.approved if persisted and persisted.review else None
                ),
            }
            _emit("RESULT=" + json.dumps(result, ensure_ascii=True))
            return 0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    args = _parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
