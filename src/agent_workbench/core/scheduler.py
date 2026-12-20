"""Scheduler：监督式派发，Semaphore 钳制并发子 Agent 数.

按 depends_on 拓扑分波派发——下游子任务只在其全部依赖完成后启动；
同一波内沿用 Semaphore 限并发与 TaskGroup 兄弟取消。每个子任务一完成即写回
state.results（调用方不得再次 extend），失败时已完成的兄弟结果不丢。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from agent_workbench.core.models import Result, SubTask
from agent_workbench.core.state import State

if TYPE_CHECKING:
    from agent_workbench.agents.base import WorkerAgent


def _first_group_exception(group: BaseExceptionGroup[BaseException]) -> BaseException:
    """展开 BaseExceptionGroup：优先返回首个非取消异常，否则返回首个取消异常."""
    leaves: list[BaseException] = []
    pending: list[BaseException] = [group]
    while pending:
        current = pending.pop(0)
        if isinstance(current, BaseExceptionGroup):
            pending[0:0] = list(current.exceptions)
        else:
            leaves.append(current)
    for exc in leaves:
        if not isinstance(exc, asyncio.CancelledError):
            return exc
    return leaves[0] if leaves else group


class Scheduler:
    def __init__(
        self,
        workers: dict[str, WorkerAgent],
        concurrency: int,
        on_result: Callable[[State, Result], Awaitable[None]] | None = None,
    ) -> None:
        self._workers = workers
        self._semaphore = asyncio.Semaphore(concurrency)
        # 每个子任务完成即回调（服务层借此落 checkpoint + 任务仓库）
        self._on_result = on_result

    @property
    def workers(self) -> frozenset[str]:
        return frozenset(self._workers)

    async def execute(self, state: State, subtasks: list[SubTask]) -> list[Result]:
        unknown = sorted({st.assignee for st in subtasks} - self._workers.keys())
        if unknown:
            raise ValueError(f"no worker registered for assignee(s): {', '.join(unknown)}")

        async def run_one(subtask: SubTask) -> Result:
            worker = self._workers[subtask.assignee]
            async with self._semaphore:
                # WorkerAgent 位于 strict 范围外（follow_imports=skip，边界为 Any）；
                # 用显式注解把返回值收口为协议类型 Result。
                result: Result = await worker.run_subtask(state, subtask)
            state.results.append(result)
            if self._on_result is not None:
                await self._on_result(state, result)
            return result

        remaining = {st.id: st for st in subtasks}
        # resume 场景：依赖可能已在先前的运行中完成（存在于 state.results）
        done = {r.subtask_id for r in state.results}
        ordered: list[Result] = []
        while remaining:
            wave = [st for st in remaining.values() if all(dep in done for dep in st.depends_on)]
            if not wave:
                blocked = ", ".join(sorted(remaining))
                raise ValueError(f"subtask dependencies cannot be satisfied: {blocked}")
            try:
                async with asyncio.TaskGroup() as tg:
                    tasks = [tg.create_task(run_one(st)) for st in wave]
            except BaseExceptionGroup as eg:
                raise _first_group_exception(eg) from eg
            for st, task in zip(wave, tasks, strict=True):
                ordered.append(task.result())
                done.add(st.id)
                del remaining[st.id]
        return ordered
