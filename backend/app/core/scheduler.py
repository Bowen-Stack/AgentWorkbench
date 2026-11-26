"""Scheduler（§5.2.5）：监督式派发，Semaphore 钳制并发子 Agent 数."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from app.core.models import Result, SubTask
from app.core.state import State

if TYPE_CHECKING:
    from app.agents.base import WorkerAgent


class Scheduler:
    def __init__(self, workers: dict[str, WorkerAgent], concurrency: int) -> None:
        self._workers = workers
        self._semaphore = asyncio.Semaphore(concurrency)

    @property
    def workers(self) -> frozenset[str]:
        return frozenset(self._workers)

    async def execute(self, state: State, subtasks: list[SubTask]) -> list[Result]:
        async def run_one(subtask: SubTask) -> Result:
            worker = self._workers.get(subtask.assignee)
            if worker is None:
                raise ValueError(f"no worker registered for assignee '{subtask.assignee}'")
            async with self._semaphore:
                # WorkerAgent 位于 strict 范围外（follow_imports=skip，边界为 Any）；
                # 用显式注解把返回值收口为协议类型 Result。
                result: Result = await worker.run_subtask(state, subtask)
                return result

        try:
            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(run_one(st)) for st in subtasks]
        except ExceptionGroup as eg:
            raise eg.exceptions[0] from eg
        return [task.result() for task in tasks]
