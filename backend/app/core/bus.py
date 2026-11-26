"""MessageBus（§5.2.3）：进程内广播 + 单消费者落盘.

事件 append-only：seq 按 task 单调递增；落盘由唯一 writer 协程串行执行，
订阅者（SSE / CLI）只读广播队列。轨迹文件 artifacts/{task_id}/trace.jsonl。
FUNC-04：writer 同时把事件追加到注入的 EventSink（EventStore），trace 保持不变。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Protocol

import structlog

from app.core.models import TERMINAL_EVENT_TYPES, AgentEvent, EventType

logger = structlog.get_logger()


class EventSink(Protocol):
    """事件持久化汇（由 api 层注入 EventStore 实现，core 不反向依赖 memory）."""

    async def append(self, event: AgentEvent) -> None: ...


class MessageBus:
    def __init__(self, artifacts_dir: Path, event_sink: EventSink | None = None) -> None:
        self._artifacts_dir = Path(artifacts_dir)
        self._event_sink = event_sink
        self._seq: dict[str, int] = {}
        self._history: dict[str, list[AgentEvent]] = {}
        self._terminal: set[str] = set()
        self._subscribers: dict[str, list[asyncio.Queue[AgentEvent]]] = {}
        self._write_queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()
        self._writer_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._writer_task is None:
            self._writer_task = asyncio.create_task(self._writer())

    async def stop(self) -> None:
        if self._writer_task is not None:
            await self._write_queue.put(None)
            await self._writer_task
            self._writer_task = None

    async def publish(
        self,
        task_id: str,
        type: EventType,
        agent: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AgentEvent | None:
        if task_id in self._terminal:
            logger.warning("event after terminal state dropped", task_id=task_id, type=type.value)
            return None
        seq = self._seq.get(task_id, 0) + 1
        self._seq[task_id] = seq
        event = AgentEvent(task_id=task_id, type=type, agent=agent, payload=payload or {}, seq=seq)
        if type in TERMINAL_EVENT_TYPES:
            self._terminal.add(task_id)
        self._history.setdefault(task_id, []).append(event)
        logger.info("event", task_id=task_id, type=type.value, seq=seq, agent=agent)
        await self._write_queue.put(event)
        for queue in self._subscribers.get(task_id, []):
            queue.put_nowait(event)
        return event

    def subscribe(self, task_id: str) -> asyncio.Queue[AgentEvent]:
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self._subscribers.setdefault(task_id, []).append(queue)
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue[AgentEvent]) -> None:
        subscribers = self._subscribers.get(task_id, [])
        if queue in subscribers:
            subscribers.remove(queue)

    def events_after(self, task_id: str, seq: int) -> list[AgentEvent]:
        return [e for e in self._history.get(task_id, []) if e.seq > seq]

    def history(self, task_id: str) -> list[AgentEvent]:
        return list(self._history.get(task_id, []))

    def load_history(self, task_id: str, events: list[AgentEvent]) -> None:
        """FUNC-04：启动时从 EventStore 恢复历史；seq 续接，终态标记不恢复.

        不恢复终态标记是有意为之：interrupted 任务 resume 后还要继续发布事件。
        """
        self._history[task_id] = list(events)
        self._seq[task_id] = max((e.seq for e in events), default=0)
        self._terminal.discard(task_id)

    def reopen(self, task_id: str) -> None:
        """resume 时清除终态标记，允许同一任务继续发布事件（FUNC-04）."""
        self._terminal.discard(task_id)

    async def _writer(self) -> None:
        while True:
            event = await self._write_queue.get()
            if event is None:
                return
            await asyncio.to_thread(self._append_trace, event)
            if self._event_sink is not None:
                await self._event_sink.append(event)

    def _append_trace(self, event: AgentEvent) -> None:
        task_dir = self._artifacts_dir / event.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(json.loads(event.model_dump_json()), ensure_ascii=False)
        with (task_dir / "trace.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
