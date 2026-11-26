"""MessageBus 测试：seq 单调、订阅广播、单消费者落盘 trace.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.bus import MessageBus
from app.core.models import EventType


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
