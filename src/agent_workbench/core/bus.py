"""MessageBus：进程内广播 + 单消费者落盘.

事件 append-only：seq 按 task 单调递增；落盘由唯一 writer 协程串行执行，
订阅者（SSE / CLI）只读广播队列。轨迹文件 artifacts/{task_id}/trace.jsonl。
writer 同时把事件追加到注入的 EventSink（EventStore），trace 保持不变。
内存历史每任务只保留最近 history_limit 条（EventStore 是全量来源，
SSE 回放更旧的 seq 由服务层读 EventStore）；统计走 publish 时更新的增量计数器。
writer 捕获落盘异常、记录并继续，健康状态经 health 供 /readyz 暴露。
订阅队列有界，溢出时丢弃最旧事件（客户端可用 Last-Event-ID 回放补齐）。
"""

from __future__ import annotations

import asyncio
import heapq
import os
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import structlog

from agent_workbench.core.models import TERMINAL_EVENT_TYPES, AgentEvent, EventType
from agent_workbench.security.redact import redact_storage_payload

logger = structlog.get_logger()

# 增量计数器键（per-task 与全局同构）
COUNTER_KEYS = (
    "events",
    "tool_calls",
    "injections",
    "egress_blocked",
    "approvals",
    "steps",
    "tokens",
    "budget_exceeded",
    "approval_timeout",
)

_TYPE_COUNTERS: dict[EventType, str] = {
    EventType.TOOL_CALLED: "tool_calls",
    EventType.INJECTION_BLOCKED: "injections",
    EventType.EGRESS_BLOCKED: "egress_blocked",
    EventType.APPROVAL_REQUIRED: "approvals",
    EventType.AGENT_STEP: "steps",
    EventType.BUDGET_EXCEEDED: "budget_exceeded",
    EventType.APPROVAL_TIMEOUT: "approval_timeout",
}

_RECENT_LIMIT = 14
_LATENCY_LIMIT = 12


class EventSink(Protocol):
    """事件持久化汇（由 api 层注入 EventStore 实现，core 不反向依赖 memory）."""

    async def append(self, event: AgentEvent) -> None: ...

    # M2：可选批量接口；实现时 writer 攒批落库，缺失时回退逐条 append
    async def append_many(self, events: list[AgentEvent]) -> None: ...


def _zero_counters() -> dict[str, int]:
    return dict.fromkeys(COUNTER_KEYS, 0)


class MessageBus:
    def __init__(  # noqa: PLR0913 -- 队列与健康阈值均为独立运行治理配置
        self,
        artifacts_dir: Path,
        event_sink: EventSink | None = None,
        *,
        history_limit: int = 500,
        history_max_tasks: int = 512,
        subscriber_queue_size: int = 256,
        max_subscribers: int = 500,
        write_queue_size: int = 10_000,
        write_failure_threshold: int = 50,
        trace_max_bytes: int = 10 * 1024 * 1024,
        enricher: Callable[[AgentEvent], None] | None = None,
    ) -> None:
        self._artifacts_dir = Path(artifacts_dir)
        self._event_sink = event_sink
        self._history_limit = history_limit
        self._max_history_tasks = max(1, history_max_tasks)
        self._subscriber_queue_size = subscriber_queue_size
        self._max_subscribers = max(1, max_subscribers)
        # 发布前富化事件载荷（api 层注入，把 LLM 延迟/tokens 挂到 agent.step）
        self._enricher = enricher
        self._seq: dict[str, int] = {}
        self._run: dict[str, int] = {}
        # 只保留有限个任务的近期事件窗口（LRU 驱逐；更旧回放走 EventStore）
        self._history: OrderedDict[str, deque[AgentEvent]] = OrderedDict()
        self._terminal: set[str] = set()
        self._subscribers: dict[str, list[asyncio.Queue[AgentEvent]]] = {}
        self._write_queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue(
            maxsize=write_queue_size
        )
        # 终态事件（completed/failed/cancelled）不进有界队列，避免背压时
        # 被「丢最旧」策略丢掉导致 trace/事件库缺少终态。它们走单独的无界积压，
        # 由 writer 优先落盘（每任务终态数量有界，内存风险可忽略）。
        self._terminal_backlog: deque[AgentEvent] = deque()
        self._terminal_idle = asyncio.Event()
        self._terminal_idle.set()
        self._write_failure_threshold = write_failure_threshold
        # 单个 trace.jsonl 的上限（0=不轮转）；超过后把当前文件滚到 trace.jsonl.1
        self._trace_max_bytes = max(0, trace_max_bytes)
        self._writer_task: asyncio.Task[None] | None = None
        self._write_failures = 0
        self._consecutive_write_failures = 0
        self._write_retries = 0
        self._dropped_writes = 0
        self._last_write_error: str | None = None
        self._counters: dict[str, dict[str, int]] = {}
        self._totals: dict[str, int] = _zero_counters()
        self._per_agent: dict[str, dict[str, dict[str, int]]] = {}
        self._latencies: deque[dict[str, Any]] = deque(maxlen=_LATENCY_LIMIT)
        self._recent: list[tuple[datetime, int, dict[str, Any]]] = []
        self._recent_tiebreak = 0

    async def start(self) -> None:
        if self._writer_task is None:
            self._writer_task = asyncio.create_task(self._writer())

    async def stop(self) -> None:
        task = self._writer_task
        if task is not None:
            await self._write_queue.put(None)
            if not task.cancelled():
                try:
                    await task
                except Exception:  # writer 残余异常只记录，不阻塞关停
                    logger.exception("bus writer terminated with error")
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
        run = self._run.get(task_id, 1)
        event = AgentEvent(
            task_id=task_id, type=type, agent=agent, payload=payload or {}, seq=seq, run=run
        )
        if self._enricher is not None:
            self._enricher(event)
        if type in TERMINAL_EVENT_TYPES:
            self._terminal.add(task_id)
        history = self._history.get(task_id)
        if history is None:
            history = deque(maxlen=self._history_limit)
            self._history[task_id] = history
        else:
            self._history.move_to_end(task_id)
        history.append(event)
        self._evict_history()
        self._count_event(task_id, event)
        # 逐事件日志降为 DEBUG，避免事件循环里高频 INFO 输出
        logger.debug("event", task_id=task_id, type=type.value, seq=seq, agent=agent)
        # token 级 stream 只广播/留内存：每 token 落盘会放大会计 I/O。
        # seq 仍连续；Last-Event-ID 从 DB 回填时只保证非 stream 审计事件。
        if type in TERMINAL_EVENT_TYPES:
            self._terminal_backlog.append(event)
            self._terminal_idle.clear()
        elif type is not EventType.AGENT_STREAM:
            try:
                self._write_queue.put_nowait(event)
            except asyncio.QueueFull:
                dropped = self._write_queue.get_nowait()
                self._write_queue.task_done()
                if dropped is None:
                    # 关停哨兵不可丢：放回队尾、改丢本条事件，否则 writer 永不退出
                    self._write_queue.put_nowait(None)
                else:
                    self._write_queue.put_nowait(event)
                self._dropped_writes += 1
                logger.warning(
                    "event write queue full; oldest event dropped",
                    task_id=task_id,
                    dropped_seq=dropped.seq if dropped is not None else None,
                    dropped_total=self._dropped_writes,
                )
        for queue in self._subscribers.get(task_id, []):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # 慢客户端丢弃最旧事件保最新；缺口可经 Last-Event-ID 回放补齐
                queue.get_nowait()
                queue.put_nowait(event)
        return event

    def subscribe(self, task_id: str) -> asyncio.Queue[AgentEvent]:
        # 全局 SSE 连接上限——每个连接持有一个 Queue，无界增长会耗尽内存/FD
        if self.active_subscribers() >= self._max_subscribers:
            raise RuntimeError("too many concurrent event stream subscribers")
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue(maxsize=self._subscriber_queue_size)
        self._subscribers.setdefault(task_id, []).append(queue)
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue[AgentEvent]) -> None:
        subscribers = self._subscribers.get(task_id, [])
        if queue in subscribers:
            subscribers.remove(queue)

    def begin_run(self, task_id: str) -> int:
        """开始新一次运行：运行编号递增（首次为 1），并返回该编号.

        同时清除终态封口标记，允许失败任务/中断任务再次发布事件。
        """
        current = max(self._run.get(task_id, 0), self._history_run(task_id))
        self._run[task_id] = current + 1 if current > 0 else 1
        self._terminal.discard(task_id)
        return self._run[task_id]

    def _history_run(self, task_id: str) -> int:
        history = self._history.get(task_id)
        return max((e.run for e in history), default=0) if history else 0

    def current_run(self, task_id: str) -> int:
        return self._run.get(task_id, 1)

    def set_run(self, task_id: str, run: int) -> None:
        self._run[task_id] = max(self._run.get(task_id, 1), run)

    def set_seq(self, task_id: str, seq: int) -> None:
        """抬高任务事件序号下限（启动时取 trace 与数据库两者的最大值）."""
        self._seq[task_id] = max(self._seq.get(task_id, 0), seq)

    def terminal_published(self, task_id: str) -> bool:
        return task_id in self._terminal

    def active_subscribers(self) -> int:
        """当前订阅中的事件流连接数（SSE 等）."""
        return sum(len(queues) for queues in self._subscribers.values())

    def events_after(self, task_id: str, seq: int, run: int | None = None) -> list[AgentEvent]:
        return [
            e
            for e in self._history.get(task_id, ())
            if e.seq > seq and (run is None or e.run == run)
        ]

    def history(self, task_id: str, run: int | None = None) -> list[AgentEvent]:
        events = list(self._history.get(task_id, ()))
        if run is not None:
            return [e for e in events if e.run == run]
        return events

    def load_aggregates(
        self,
        per_task: dict[str, dict[str, int]],
        totals: dict[str, int],
        per_task_agents: dict[str, dict[str, dict[str, int]]],
    ) -> None:
        """注入数据库聚合得到的累计计数（避免启动扫描全部事件重建）."""
        zero = _zero_counters()
        self._counters = {task_id: {**zero, **counters} for task_id, counters in per_task.items()}
        self._totals = {**zero, **totals}
        self._per_agent = {
            task_id: {agent: dict(slot) for agent, slot in agents.items()}
            for task_id, agents in per_task_agents.items()
        }

    def load_history(
        self,
        task_id: str,
        events: list[AgentEvent],
        *,
        counters: dict[str, int] | None = None,
        agent_counters: dict[str, dict[str, int]] | None = None,
    ) -> None:
        """启动时从 EventStore 恢复历史窗口；seq/run 续接，终态标记不恢复.

        不恢复终态标记是有意为之：interrupted/failed 任务 resume 后还要继续发布事件。
        - 未传 counters：按给定事件重建该任务计数器（测试/离线场景）；
        - 传入 counters：计数器来自数据库聚合查询，本方法只恢复内存历史窗口与
          recent/latency 观测，不重复累计。
        内存历史每任务只保留最近 history_limit 条，任务数超过 history_max_tasks
        时按 LRU 驱逐最早任务的窗口（回放仍由 EventStore 兜底）。
        """
        if counters is None:
            if task_id in self._counters:
                self.forget(task_id)
            for event in events:
                self._count_event(task_id, event)
        else:
            zero = _zero_counters()
            self._counters[task_id] = {**zero, **counters}
            if agent_counters is not None:
                self._per_agent[task_id] = {
                    agent: dict(slot) for agent, slot in agent_counters.items()
                }
            for event in events[-self._history_limit :]:
                self._observe_event(task_id, event)
        self._history[task_id] = deque(events[-self._history_limit :], maxlen=self._history_limit)
        self._history.move_to_end(task_id)
        self._evict_history()
        self._seq[task_id] = max((e.seq for e in events), default=0)
        self._run[task_id] = max((e.run for e in events), default=1)
        self._terminal.discard(task_id)

    def _evict_history(self) -> None:
        while len(self._history) > self._max_history_tasks:
            self._history.popitem(last=False)

    def reopen(self, task_id: str) -> None:
        """resume 时清除终态标记，允许同一任务继续发布事件."""
        self._terminal.discard(task_id)

    def forget(self, task_id: str) -> None:
        """删除任务的全部内存状态，并从全局计数器中扣除该任务份额."""
        counters = self._counters.pop(task_id, None)
        if counters is not None:
            for key, value in counters.items():
                self._totals[key] -= value
        self._per_agent.pop(task_id, None)
        self._history.pop(task_id, None)
        self._seq.pop(task_id, None)
        self._run.pop(task_id, None)
        self._terminal.discard(task_id)
        self._subscribers.pop(task_id, None)
        self._latencies = deque(
            (item for item in self._latencies if item["task_id"] != task_id),
            maxlen=self._latencies.maxlen,
        )
        self._recent = [item for item in self._recent if item[2]["task_id"] != task_id]
        heapq.heapify(self._recent)

    # ---- 增量统计（/stats 与 /metrics 不再全量扫描历史） ----

    def counters(self, task_id: str) -> dict[str, int]:
        return dict(self._counters.get(task_id, _zero_counters()))

    def totals(self, task_ids: set[str] | None = None) -> dict[str, int]:
        """累计事件计数；传入 task_ids 时只汇总这些任务（用户维度统计）."""
        if task_ids is None:
            return dict(self._totals)
        totals = _zero_counters()
        for task_id in task_ids:
            for key, value in self._counters.get(task_id, {}).items():
                totals[key] += value
        return totals

    def per_agent(self, task_ids: set[str] | None = None) -> dict[str, dict[str, int]]:
        merged: dict[str, dict[str, int]] = {}
        for task_id, agents in self._per_agent.items():
            if task_ids is not None and task_id not in task_ids:
                continue
            for agent, slot in agents.items():
                target = merged.setdefault(agent, {"steps": 0, "tools": 0, "done": 0})
                for key, value in slot.items():
                    target[key] += value
        return merged

    def latencies(self, task_ids: set[str] | None = None) -> list[dict[str, Any]]:
        return [
            {"name": item["name"], "ms": item["ms"]}
            for item in self._latencies
            if task_ids is None or item["task_id"] in task_ids
        ]

    def recent_events(self, task_ids: set[str] | None = None) -> list[dict[str, Any]]:
        ordered = sorted(self._recent, key=lambda item: (item[0], item[1]), reverse=True)
        return [
            item[2] for item in ordered if task_ids is None or item[2].get("task_id") in task_ids
        ]

    def _count_event(self, task_id: str, event: AgentEvent) -> None:
        counters = self._counters.setdefault(task_id, _zero_counters())
        counters["events"] += 1
        self._totals["events"] += 1
        key = _TYPE_COUNTERS.get(event.type)
        if key is not None:
            counters[key] += 1
            self._totals[key] += 1
        if event.type is EventType.AGENT_STEP:
            tokens = event.payload.get("tokens")
            if isinstance(tokens, int):
                counters["tokens"] += tokens
                self._totals["tokens"] += tokens
        if event.agent:
            slot = self._per_agent.setdefault(task_id, {}).setdefault(
                event.agent, {"steps": 0, "tools": 0, "done": 0}
            )
            if event.type is EventType.AGENT_STEP:
                slot["steps"] += 1
            elif event.type is EventType.TOOL_CALLED:
                slot["tools"] += 1
            elif event.type is EventType.AGENT_COMPLETED:
                slot["done"] += 1
        self._observe_event(task_id, event)

    def _observe_event(self, task_id: str, event: AgentEvent) -> None:
        """只更新延迟/最近事件观测窗口，不触碰累计计数器."""
        if event.type is EventType.TOOL_RESULT and event.payload.get("duration_ms") is not None:
            self._latencies.append(
                {
                    "task_id": task_id,
                    "name": event.payload.get("name"),
                    "ms": event.payload["duration_ms"],
                }
            )
        self._recent_tiebreak += 1
        heapq.heappush(
            self._recent,
            (
                event.ts,
                self._recent_tiebreak,
                {
                    "task_id": task_id,
                    "type": event.type.value,
                    "agent": event.agent,
                    "seq": event.seq,
                    "ts": event.ts.isoformat(),
                },
            ),
        )
        if len(self._recent) > _RECENT_LIMIT:
            heapq.heappop(self._recent)

    # ---- 落盘 writer（异常不致死） ----

    @property
    def writer_alive(self) -> bool:
        return self._writer_task is not None and not self._writer_task.done()

    def health(self) -> dict[str, Any]:
        consecutive = self._consecutive_write_failures
        return {
            "alive": self.writer_alive,
            "ready": self.writer_alive and consecutive < self._write_failure_threshold,
            "failures": self._write_failures,
            "consecutive_failures": consecutive,
            "retries": self._write_retries,
            "dropped": self._dropped_writes,
            "last_error": self._last_write_error,
        }

    async def flush(self) -> None:
        """等待排队事件全部落盘；删除任务前调用，避免迟到写入复活行."""
        await self._write_queue.join()
        await self._terminal_idle.wait()

    async def _persist_event(self, event: AgentEvent) -> None:  # noqa: PLR0912
        if event.type is EventType.AGENT_STREAM:
            return
        # 落盘/落库用脱敏载荷（不截断）；内存与 SSE 保留实时载荷
        safe_payload = await asyncio.to_thread(redact_storage_payload, event.payload)
        stored = event.model_copy(update={"payload": safe_payload})
        failed = False
        # 单路失败重试一次；两路独立兜底，最终失败才计入连续失败与健康门禁。
        for attempt in range(2):
            try:
                await asyncio.to_thread(self._append_trace, stored)
            except Exception as exc:  # noqa: BLE001 -- 落盘失败必须记录并继续
                if attempt == 0:
                    self._write_retries += 1
                else:
                    failed = True
                    self._record_write_failure(event, exc)
            else:
                break
        if self._event_sink is not None:
            for attempt in range(2):
                try:
                    await self._event_sink.append(stored)
                except Exception as exc:  # noqa: BLE001 -- 落库失败必须记录并继续
                    if attempt == 0:
                        self._write_retries += 1
                    else:
                        failed = True
                        self._record_write_failure(event, exc)
                else:
                    break
        if not failed:
            self._consecutive_write_failures = 0

    async def _drain_terminal_backlog(self) -> None:
        while self._terminal_backlog:
            terminal_event = self._terminal_backlog.popleft()
            await self._persist_event(terminal_event)
        self._terminal_idle.set()

    async def _writer(self) -> None:
        while True:
            # 先按序排空普通队列，再落盘终态积压：终态不得越过更早的事件
            # （否则 trace/事件库顺序变成 seq5 在 seq3 之前），但也不会被丢弃。
            try:
                event = self._write_queue.get_nowait()
            except asyncio.QueueEmpty:
                if self._terminal_backlog:
                    await self._drain_terminal_backlog()
                    continue
                try:
                    event = await asyncio.wait_for(self._write_queue.get(), timeout=0.05)
                except TimeoutError:
                    continue
            try:
                if event is None:
                    # 关停哨兵：先把积压终态事件落完再退出
                    await self._drain_terminal_backlog()
                    return
                await self._persist_event(event)
            finally:
                self._write_queue.task_done()

    def _record_write_failure(self, event: AgentEvent, exc: Exception) -> None:
        self._write_failures += 1
        self._consecutive_write_failures += 1
        self._last_write_error = f"{type(exc).__name__}: {exc}"
        # L18：logger.exception 只能在异常处理器内取到 traceback，此处把异常显式传入
        logger.error(
            "event persistence failed; writer continues",
            task_id=event.task_id,
            seq=event.seq,
            error=self._last_write_error,
            exc_info=exc,
        )

    def _append_trace(self, event: AgentEvent) -> None:
        task_dir = self._artifacts_dir / event.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        # model_dump_json 已是 UTF-8 JSON，省去 loads/dumps 往返
        line = event.model_dump_json() + "\n"
        trace = task_dir / "trace.jsonl"
        if self._trace_max_bytes > 0:
            try:
                size = trace.stat().st_size
            except OSError:
                size = 0
            if size > 0 and size + len(line.encode("utf-8")) > self._trace_max_bytes:
                os.replace(trace, task_dir / "trace.jsonl.1")
        with trace.open("a", encoding="utf-8") as fh:
            fh.write(line)
