"""Scheduler（§5.2.5）：监督式派发，Semaphore 钳制并发子 Agent 数."""

from __future__ import annotations

import asyncio

from app.agents.base import WorkerAgent
from app.core.models import Result, SubTask
from app.core.state import State


class Scheduler:
    def __init__(self, workers: dict[str, WorkerAgent], concurrency: int) -> None:
        self._workers = workers
        self._semaphore = asyncio.Semaphore(concurrency)

    async def execute(self, state: State, subtasks: list[SubTask]) -> list[Result]:
        async def run_one(subtask: SubTask) -> Result:
            worker = self._workers.get(subtask.assignee)
            if worker is None:
                raise ValueError(f"no worker registered for assignee '{subtask.assignee}'")
            async with self._semaphore:
                return await worker.run_subtask(state, subtask)

        return list(await asyncio.gather(*(run_one(st) for st in subtasks)))
