"""MessageBus 测试：seq 单调、订阅广播、单消费者落盘 trace.jsonl.

有界历史 + 增量计数器、writer 异常存活、有界订阅队列。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import AgentEvent, EventType


async def test_seq_monotonic_and_history(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        for _ in range(3):
            await bus.publish("t1", EventType.AGENT_STEP)
        await bus.publish("t2", EventType.AGENT_STEP)
        assert [e.seq for e in bus.history("t1")] == [1, 2, 3]
        assert [e.seq for e in bus.history("t2")] == [1]
        assert [e.seq for e in bus.events_after("t1", 1)] == [2, 3]
    finally:
        await bus.stop()


async def test_subscriber_receives_events(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        queue = bus.subscribe("t1")
        event = await bus.publish("t1", EventType.TOOL_CALLED, payload={"name": "x"})
        received = queue.get_nowait()
        assert received == event
        bus.unsubscribe("t1", queue)
        await bus.publish("t1", EventType.TOOL_RESULT)
        assert queue.empty()
    finally:
        await bus.stop()


async def test_trace_jsonl_written_serially(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    for index in range(5):
        await bus.publish("t1", EventType.AGENT_STEP, payload={"step": index})
    await bus.stop()

    trace = tmp_path / "t1" / "trace.jsonl"
    assert trace.is_file()
    lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [line["seq"] for line in lines] == [1, 2, 3, 4, 5]
    assert all(line["task_id"] == "t1" for line in lines)


# ---- 有界历史 + 增量计数器 ----


async def test_history_bounded_but_counters_full(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path, history_limit=3)
    await bus.start()
    try:
        for _ in range(6):
            await bus.publish("t1", EventType.AGENT_STEP, payload={"tokens": 5})
        assert [e.seq for e in bus.history("t1")] == [4, 5, 6]
        assert [e.seq for e in bus.events_after("t1", 0)] == [4, 5, 6]
        counters = bus.counters("t1")
        assert counters["events"] == 6
        assert counters["steps"] == 6
        assert counters["tokens"] == 30
        assert bus.totals()["events"] == 6
    finally:
        await bus.stop()


async def test_incremental_counters_match_full_scan(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        plan = [
            (EventType.AGENT_STARTED, "supervisor", {}),
            (EventType.AGENT_STEP, "supervisor", {"tokens": 7}),
            (EventType.TOOL_CALLED, "supervisor", {"name": "x"}),
            (EventType.TOOL_RESULT, "supervisor", {"name": "x", "duration_ms": 12}),
            (EventType.INJECTION_BLOCKED, "researcher", {}),
            (EventType.EGRESS_BLOCKED, "coder", {}),
            (EventType.APPROVAL_REQUIRED, "coder", {}),
            (EventType.AGENT_COMPLETED, "researcher", {}),
            (EventType.TASK_COMPLETED, None, {}),
        ]
        published = []
        for type_, agent, payload in plan:
            published.append(await bus.publish("t1", type_, agent=agent, payload=payload))
        totals = bus.totals()
        assert totals["events"] == len(published)
        assert totals["tool_calls"] == sum(e.type is EventType.TOOL_CALLED for e in published)
        assert totals["injections"] == sum(e.type is EventType.INJECTION_BLOCKED for e in published)
        assert totals["egress_blocked"] == sum(
            e.type is EventType.EGRESS_BLOCKED for e in published
        )
        assert totals["approvals"] == sum(e.type is EventType.APPROVAL_REQUIRED for e in published)
        assert totals["steps"] == sum(e.type is EventType.AGENT_STEP for e in published)
        assert totals["tokens"] == 7
        assert bus.per_agent()["supervisor"] == {"steps": 1, "tools": 1, "done": 0}
        assert bus.per_agent()["researcher"] == {"steps": 0, "tools": 0, "done": 1}
        assert bus.latencies() == [{"name": "x", "ms": 12}]
        recent = bus.recent_events()
        assert len(recent) == len(published)
        assert recent[0]["type"] == "task.completed"
        assert {item["seq"] for item in recent} == {e.seq for e in published}
    finally:
        await bus.stop()


async def test_forget_subtracts_totals_and_resets_seq(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        await bus.publish("t1", EventType.TOOL_CALLED)
        await bus.publish("t2", EventType.TOOL_CALLED)
        await bus.publish("t2", EventType.INJECTION_BLOCKED)
        bus.forget("t1")
        assert bus.totals()["events"] == 2
        assert bus.totals()["tool_calls"] == 1
        assert bus.history("t1") == []
        assert bus.counters("t1")["events"] == 0
        event = await bus.publish("t1", EventType.AGENT_STEP)
        assert event is not None
        assert event.seq == 1
    finally:
        await bus.stop()


async def test_load_history_rebuilds_counters_and_trims(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path, history_limit=2)
    events = [
        AgentEvent(task_id="t1", type=EventType.AGENT_STEP, seq=i, payload={"tokens": 3})
        for i in range(1, 6)
    ]
    bus.load_history("t1", events)
    assert [e.seq for e in bus.history("t1")] == [4, 5]
    assert bus.counters("t1")["events"] == 5
    assert bus.totals()["tokens"] == 15
    bus.load_history("t1", events)  # 重复加载不重复计数
    assert bus.totals()["events"] == 5
    assert bus.totals()["tokens"] == 15


# ---- 有界订阅队列（drop-oldest） ----


async def test_subscriber_queue_drops_oldest(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path, subscriber_queue_size=2)
    await bus.start()
    try:
        queue = bus.subscribe("t1")
        for _ in range(4):
            await bus.publish("t1", EventType.AGENT_STEP)
        assert [queue.get_nowait().seq for _ in range(2)] == [3, 4]
        assert queue.empty()
    finally:
        await bus.stop()


# ---- writer 异常不致死 ----


async def test_stream_events_are_not_persisted_per_token(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    await bus.publish("t1", EventType.AGENT_STREAM, payload={"delta": "a"})
    await bus.publish("t1", EventType.AGENT_STREAM, payload={"delta": "b"})
    await bus.publish("t1", EventType.AGENT_STEP, payload={"step": 1})
    await bus.stop()

    assert [event.seq for event in bus.history("t1")] == [1, 2, 3]
    lines = (tmp_path / "t1" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["type"] == "agent.step"


async def test_write_queue_is_bounded_and_drops_oldest(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path, write_queue_size=2)
    for index in range(4):
        await bus.publish("t1", EventType.AGENT_STEP, payload={"step": index})
    assert bus.health()["dropped"] == 2
    await bus.start()
    await bus.stop()
    lines = (tmp_path / "t1" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["payload"]["step"] for line in lines] == [2, 3]


async def test_terminal_event_is_never_dropped_when_write_queue_is_full(tmp_path: Path) -> None:
    """回归：普通队列满时丢最旧，但终态事件必须落盘且排在最后。"""
    bus = MessageBus(tmp_path, write_queue_size=2)
    for index in range(4):
        await bus.publish("t1", EventType.AGENT_STEP, payload={"step": index})
    assert bus.health()["dropped"] == 2

    await bus.publish("t1", EventType.TASK_COMPLETED, payload={"output": "done"})
    # 终态事件不经过有界队列，不计入 dropped
    assert bus.health()["dropped"] == 2

    await bus.start()
    await bus.flush()
    lines = (tmp_path / "t1" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    types = [json.loads(line)["type"] for line in lines]
    assert "task.completed" in types
    assert types[-1] == "task.completed"
    await bus.stop()


async def test_consecutive_write_failures_make_bus_not_ready(tmp_path: Path) -> None:
    class BrokenSink:
        async def append(self, event: AgentEvent) -> None:
            raise OSError("db down")

    bus = MessageBus(tmp_path, event_sink=BrokenSink(), write_failure_threshold=2)
    await bus.start()
    await bus.publish("t1", EventType.AGENT_STEP)
    await bus.publish("t1", EventType.AGENT_STEP)
    await bus.stop()
    health = bus.health()
    assert health["failures"] == 2
    assert health["consecutive_failures"] == 2
    assert health["retries"] == 2
    assert health["ready"] is False


async def test_writer_survives_trace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()
    appended: list[AgentEvent] = []

    class Sink:
        async def append(self, event: AgentEvent) -> None:
            appended.append(event)

    bus._event_sink = Sink()

    def broken(event: AgentEvent) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(bus, "_append_trace", broken)
    try:
        await bus.publish("t1", EventType.AGENT_STEP)
        await bus.publish("t1", EventType.AGENT_STEP)
        await bus.stop()  # 排空 writer，确保两条都已处理
        health = bus.health()
        assert health["failures"] == 2
        assert health["last_error"] is not None
        assert "disk full" in health["last_error"]
        assert len(appended) == 2  # trace 失败不拖累 EventStore
    finally:
        await bus.stop()


async def test_writer_survives_sink_failure(tmp_path: Path) -> None:
    bus = MessageBus(tmp_path)
    await bus.start()

    class BrokenSink:
        async def append(self, event: AgentEvent) -> None:
            raise OSError("db locked")

    bus._event_sink = BrokenSink()
    try:
        await bus.publish("t1", EventType.AGENT_STEP)
        await bus.publish("t1", EventType.AGENT_STEP)
        assert bus.writer_alive
        await bus.stop()
        assert bus.health()["failures"] == 2
        trace = tmp_path / "t1" / "trace.jsonl"
        assert len(trace.read_text(encoding="utf-8").splitlines()) == 2  # sink 失败不拖累 trace
    finally:
        await bus.stop()


async def test_history_window_tasks_are_bounded_with_lru_eviction(tmp_path: Path) -> None:
    """AW3-04：内存事件窗口任务数有上限，超出按 LRU 驱逐（回放仍走 EventStore）."""
    bus = MessageBus(tmp_path, history_limit=2, history_max_tasks=2)
    await bus.start()
    try:
        for task_id in ("t1", "t2", "t3"):
            await bus.publish(task_id, EventType.AGENT_STEP, payload={"tokens": 1})
            await bus.publish(task_id, EventType.AGENT_STEP, payload={"tokens": 1})
        assert list(bus._history) == ["t2", "t3"]
        assert bus.history("t1") == []
        # 驱逐只影响窗口展示；累计计数仍然完整
        assert bus.counters("t1")["events"] == 2
        assert bus.totals()["events"] == 6
        event = await bus.publish("t1", EventType.AGENT_STEP)
        assert event is not None and event.seq == 3
        assert list(bus._history) == ["t3", "t1"]
    finally:
        await bus.stop()
