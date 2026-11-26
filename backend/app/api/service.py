"""TaskService（ARCH-02）：任务生命周期的唯一业务入口，路由只做 HTTP 适配.

FUNC-04：创建 / 启动 / 子任务完成 / 终态都写任务仓库；runner 被取消视为
interrupted（可 resume）；resume 从仓库加载 plan/results，跳过已完成子任务。
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, Literal

import structlog

from app.agents.coder import Coder
from app.agents.researcher import Researcher
from app.agents.reviewer import Reviewer
from app.agents.supervisor import Supervisor
from app.core.loop import Orchestrator
from app.core.models import AgentPhase, EventType, Result, Task, TaskStatus
from app.core.scheduler import Scheduler
from app.core.state import State

if TYPE_CHECKING:
    from app.api.container import AppContainer
    from app.core.bus import MessageBus

logger = structlog.get_logger()


class TaskNotFound(Exception):
    """任务（或报告）不存在；路由映射为 404."""


class TaskConflict(Exception):
    """状态冲突（已启动 / 未在运行 / 不可 resume）；路由映射为 409."""


class TaskService:
    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self.states: dict[str, State] = {}
        self.runners: dict[str, asyncio.Task[State]] = {}
        self._finalizers: set[asyncio.Task[None]] = set()

    @property
    def bus(self) -> MessageBus:
        return self._c.bus

    # ---- 启动恢复（FUNC-04） ----

    async def load_persisted(self) -> None:
        """加载任务与事件历史；未到终态的任务标记为 interrupted."""
        interrupted = await self._c.repository.mark_interrupted()
        for state in await self._c.repository.load_all():
            self.states[state.task.id] = state
        for task_id, events in (await self._c.event_store.load_all()).items():
            self.bus.load_history(task_id, events)
        if interrupted:
            logger.info("tasks marked interrupted on startup", task_ids=interrupted)

    # ---- 查询 ----

    def get(self, task_id: str) -> State:
        state = self.states.get(task_id)
        if state is None:
            raise TaskNotFound("task not found")
        return state

    async def list(self) -> list[Task]:
        return [s.task for s in self.states.values()]

    def report(self, task_id: str) -> str:
        state = self.get(task_id)
        if state.final_output is None:
            raise TaskNotFound("report not ready")
        return state.final_output

    # ---- 生命周期 ----

    async def create(self, title: str, goal: str, mode: Literal["run", "research"]) -> Task:
        state = State(task=Task(title=title, goal=goal, mode=mode))
        self.states[state.task.id] = state
        await self._c.repository.save(state)
        return state.task

    async def start(self, task_id: str) -> Task:
        state = self.get(task_id)
        if state.task.status is not TaskStatus.PENDING:
            raise TaskConflict("task already started")
        state.set_status(TaskStatus.RUNNING)
        await self._c.repository.save(state)
        structlog.contextvars.bind_contextvars(task_id=task_id)
        self._launch(state)
        return state.task

    async def resume(self, task_id: str) -> Task:
        """FUNC-04：从仓库加载 plan/results，只续跑未完成的子任务."""
        current = self.get(task_id)
        runner = self.runners.get(task_id)
        if runner is not None and not runner.done():
            raise TaskConflict("task is running")
        if current.task.status is not TaskStatus.INTERRUPTED:
            raise TaskConflict("task is not interrupted")
        state = await self._c.repository.load(task_id)
        if state is None:
            raise TaskNotFound("task not found")
        # checkpoint 补充预算计数与消息历史；plan/results 以任务仓库为准
        snapshot = await self._c.checkpoint.latest(task_id)
        if snapshot is not None:
            state.messages = snapshot.messages
            state.steps = snapshot.steps
            state.tokens_used = snapshot.tokens_used
            state.artifacts = snapshot.artifacts
        state.phase = AgentPhase.PENDING
        state.set_status(TaskStatus.RUNNING)
        await self._c.repository.save(state)
        self.bus.reopen(task_id)
        self.states[task_id] = state
        structlog.contextvars.bind_contextvars(task_id=task_id)
        self._launch(state)
        return state.task

    def cancel(self, task_id: str) -> None:
        self.get(task_id)
        runner = self.runners.get(task_id)
        if runner is None or runner.done():
            raise TaskConflict("task not running")
        runner.cancel()

    def approve(self, task_id: str, approval_id: str, approved: bool) -> bool:
        self.get(task_id)
        return self._c.gate.decide(task_id, approval_id, approved)

    async def aclose(self) -> None:
        """关停：取消在跑任务并等待收尾落盘（interrupted 可续跑）."""
        for runner in self.runners.values():
            runner.cancel()
        if self.runners:
            await asyncio.gather(*self.runners.values(), return_exceptions=True)
        if self._finalizers:
            await asyncio.gather(*tuple(self._finalizers), return_exceptions=True)

    # ---- 编排装配 ----

    def _build_stack(self, mode: str) -> Supervisor | Orchestrator:
        settings = self._c.settings
        provider = self._c.shared_provider or self._c.provider_factory(settings, mode)
        if mode == "research":
            workers = {
                "researcher": Researcher(
                    provider, self._c.registry, self.bus, settings, self._c.gate
                ),
                "coder": Coder(provider, self._c.registry, self.bus, settings, self._c.gate),
            }
            return Supervisor(
                provider,
                self._c.registry,
                self.bus,
                settings,
                self._c.gate,
                Scheduler(workers, settings.concurrency, on_result=self._on_subtask_result),
                Reviewer(provider, self._c.registry, self.bus, settings, self._c.gate),
                self._c.checkpoint,
            )
        return Orchestrator(provider, self._c.registry, self.bus, settings, self._c.gate)

    def _launch(self, state: State) -> None:
        task_id = state.task.id
        stack = self._build_stack(state.task.mode)
        runner = asyncio.create_task(stack.run(state))
        runner.add_done_callback(lambda t, tid=task_id: self._on_runner_done(tid, t))
        self.runners[task_id] = runner

    async def _on_subtask_result(self, state: State, result: Result) -> None:
        """Scheduler 回调：每个子任务完成即落 checkpoint + 任务仓库（FUNC-04）."""
        await self._c.checkpoint.save(state)
        await self._c.repository.save(state)

    def _on_runner_done(self, task_id: str, runner: asyncio.Task[State]) -> None:
        if runner.cancelled():
            # 取消 / 崩溃 = 执行被外力中止：持久化为 interrupted，允许 resume
            state = self.states.get(task_id)
            if state is not None:
                state.set_status(TaskStatus.INTERRUPTED)
        else:
            exc = runner.exception()
            if exc is not None:
                logger.error(
                    "task runner escaped without terminal state", task_id=task_id, error=str(exc)
                )
        finalize = asyncio.create_task(self._finalize(task_id))
        self._finalizers.add(finalize)
        finalize.add_done_callback(self._finalizers.discard)

    async def _finalize(self, task_id: str) -> None:
        state = self.states.get(task_id)
        if state is None:
            return
        await self._c.checkpoint.save(state)
        await self._c.repository.save(state)

    # ---- 统计（原 create_app 内逻辑原样迁移） ----

    def stats(self) -> dict[str, Any]:
        settings = self._c.settings
        per_agent: dict[str, dict[str, int]] = {}
        latencies: list[dict[str, Any]] = []
        recent: list[dict[str, Any]] = []
        totals = {"events": 0, "tool_calls": 0, "injections": 0, "approvals": 0}
        for state in self.states.values():
            history = self.bus.history(state.task.id)
            totals["events"] += len(history)
            for event in history:
                kind = event.type.value
                if kind == EventType.TOOL_CALLED.value:
                    totals["tool_calls"] += 1
                elif kind == EventType.INJECTION_BLOCKED.value:
                    totals["injections"] += 1
                elif kind == EventType.APPROVAL_REQUIRED.value:
                    totals["approvals"] += 1
                if event.agent:
                    slot = per_agent.setdefault(event.agent, {"steps": 0, "tools": 0, "done": 0})
                    if kind == EventType.AGENT_STEP.value:
                        slot["steps"] += 1
                    elif kind == EventType.TOOL_CALLED.value:
                        slot["tools"] += 1
                    elif kind == EventType.AGENT_COMPLETED.value:
                        slot["done"] += 1
                if (
                    kind == EventType.TOOL_RESULT.value
                    and event.payload.get("duration_ms") is not None
                ):
                    latencies.append(
                        {"name": event.payload.get("name"), "ms": event.payload["duration_ms"]}
                    )
                recent.append(
                    {
                        "task_id": state.task.id,
                        "type": kind,
                        "agent": event.agent,
                        "seq": event.seq,
                        "ts": event.ts.isoformat(),
                    }
                )
        recent.sort(key=lambda item: item["ts"], reverse=True)
        statuses = [s.task.status.value for s in self.states.values()]
        return {
            "tasks": len(self.states),
            "completed": statuses.count("completed"),
            "running": statuses.count("running"),
            "failed": statuses.count("failed"),
            "tokens": sum(s.tokens_used for s in self.states.values()),
            "steps": sum(s.steps for s in self.states.values()),
            **totals,
            "per_agent": per_agent,
            "latencies": latencies[-12:],
            "recent": recent[:14],
            "uptime_s": round(time.monotonic() - self._c.started_at, 1),
            "budget_tokens": settings.budget_tokens,
            "max_steps": settings.max_steps,
            "concurrency": settings.concurrency,
        }

    def metrics(self) -> str:
        statuses = [s.task.status.value for s in self.states.values()]
        events = sum(len(self.bus.history(tid)) for tid in self.states)
        lines = [
            "# HELP aw_tasks Tasks known to this process",
            "# TYPE aw_tasks gauge",
            f"aw_tasks {len(self.states)}",
            f"aw_tasks_completed {statuses.count('completed')}",
            f"aw_tasks_running {statuses.count('running')}",
            f"aw_tasks_failed {statuses.count('failed')}",
            f"aw_tokens_used {sum(s.tokens_used for s in self.states.values())}",
            f"aw_steps {sum(s.steps for s in self.states.values())}",
            f"aw_events {events}",
        ]
        return "\n".join(lines) + "\n"
