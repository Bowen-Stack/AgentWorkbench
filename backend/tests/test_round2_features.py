"""第二轮数据/记忆/回放/服务端列表与分项费用回归."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from agent_workbench.agents.supervisor_ops import persist_memory
from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    AgentEvent,
    EventType,
    ReviewRecord,
    Task,
    TaskStatus,
)
from agent_workbench.core.state import State
from agent_workbench.memory.longterm import LongTermMemory, MemoryItem
from agent_workbench.memory.persistence import EventStore, TaskRepository
from agent_workbench.security.retention import purge_expired_replay_records
from tests.helpers import wait_until


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "artifacts_dir": tmp_path,
        "checkpoint_db": tmp_path / "ck.db",
        "llm_api_key": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),  # type: ignore[arg-type]
        base_url="http://test",
    )


async def test_memory_api_lists_deletes_and_clears(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    memory = app.state.container.longterm_memory
    async with app.router.lifespan_context(app), _client(app) as client:
        first = MemoryItem(content="记忆一", task_id="t1", agent="supervisor")
        second = MemoryItem(content="记忆二", task_id="t2", agent="supervisor")
        await memory.add(first)
        await memory.add(second)

        listed = await client.get("/api/v1/memories")
        assert listed.status_code == 200
        items = listed.json()
        assert {item["id"] for item in items} == {first.id, second.id}

        deleted = await client.delete(f"/api/v1/memories/{first.id}")
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"
        assert (await client.delete(f"/api/v1/memories/{first.id}")).status_code == 404
        assert len((await client.get("/api/v1/memories")).json()) == 1

        await memory.add(MemoryItem(content="记忆三", task_id="t3", agent="supervisor"))
        cleared = await client.delete("/api/v1/memories")
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] == 2
        assert (await client.get("/api/v1/memories")).json() == []


async def test_memory_is_only_persisted_after_review_approval(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db")
    state = State(task=Task(title="t", goal="g"))

    await persist_memory(state, "未评审结论", longterm=memory)
    state.review = ReviewRecord(rounds=1, approved=False, comments="需修订")
    await persist_memory(state, "未通过结论", longterm=memory)
    assert await memory.all() == []

    state.review = ReviewRecord(rounds=2, approved=True, comments="")
    await persist_memory(state, "通过结论", longterm=memory)
    items = await memory.all()
    assert len(items) == 1
    assert "通过结论" in items[0].content


async def test_trace_file_rotates_at_size_limit(tmp_path: Path) -> None:
    task_id = "a" * 32
    bus = MessageBus(tmp_path, trace_max_bytes=250)
    await bus.start()
    try:
        for index in range(12):
            await bus.publish(
                task_id,
                EventType.AGENT_STEP,
                agent="supervisor",
                payload={"step": index, "content": "x" * 20},
            )
        await bus.flush()
    finally:
        await bus.stop()
    task_dir = tmp_path / task_id
    trace = task_dir / "trace.jsonl"
    backup = task_dir / "trace.jsonl.1"
    assert trace.is_file()
    assert backup.is_file()
    assert trace.stat().st_size <= 250
    assert backup.stat().st_size <= 250
    # 轮转文件仍可解析为完整事件行
    for line in backup.read_text(encoding="utf-8").splitlines():
        assert json.loads(line)["task_id"] == task_id


def test_replay_record_retention_purges_only_expired_records(tmp_path: Path) -> None:
    replay = tmp_path / "llm_replay.jsonl"
    now = datetime(2026, 12, 20, tzinfo=UTC)
    records = [
        {"role": "supervisor", "step": 1, "ts": (now - timedelta(days=60)).isoformat()},
        {"role": "supervisor", "step": 2, "ts": (now - timedelta(days=1)).isoformat()},
        {"role": "supervisor", "step": 3},  # 旧记录无时间戳：保留
    ]
    replay.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    removed = purge_expired_replay_records(replay, 30, now=now)
    assert removed == 1
    remaining = [json.loads(line) for line in replay.read_text(encoding="utf-8").splitlines()]
    assert [r["step"] for r in remaining] == [2, 3]

    assert purge_expired_replay_records(tmp_path / "missing.jsonl", 30, now=now) == 0
    assert purge_expired_replay_records(replay, 0, now=now) == 0

    old_only = tmp_path / "old.jsonl"
    old_only.write_text(
        json.dumps({"step": 1, "ts": (now - timedelta(days=90)).isoformat()}) + "\n",
        encoding="utf-8",
    )
    assert purge_expired_replay_records(old_only, 30, now=now) == 1
    assert not old_only.exists()


async def test_gc_purges_expired_replay_records(tmp_path: Path) -> None:
    replay = tmp_path / "replay.jsonl"
    old = {"role": "supervisor", "step": 1, "ts": "2000-01-01T00:00:00+00:00"}
    replay.write_text(json.dumps(old) + "\n", encoding="utf-8")
    app = create_app(_settings(tmp_path, llm_replay_file=replay, replay_retention_days=30))
    async with app.router.lifespan_context(app):
        result = await app.state.service.gc()
    assert result["replay_purged"] == 1
    assert not replay.exists()


async def test_replay_endpoint_exports_model_and_tool_steps(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "调研趋势", "mode": "research"}
        )
        task_id = created.json()["id"]
        await client.post(f"/api/v1/tasks/{task_id}/start")
        state = app.state.states[task_id]
        await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
        await app.state.bus.flush()

        response = await client.get(f"/api/v1/tasks/{task_id}/replay")
        assert response.status_code == 200
        body = response.json()
        assert body["task_id"] == task_id
        assert body["task"]["id"] == task_id
        kinds = {step["kind"] for step in body["steps"]}
        assert {"model_call", "tool_call"} <= kinds
        model_steps = [step for step in body["steps"] if step["kind"] == "model_call"]
        tool_steps = [step for step in body["steps"] if step["kind"] == "tool_call"]
        assert all(step["ts"] for step in model_steps)
        assert any(isinstance(step["tokens"], int) and step["tokens"] > 0 for step in model_steps)
        assert any(step["duration_ms"] is not None for step in model_steps)
        assert any(step["name"] == "browser.fetch_page" for step in tool_steps)
        assert any(step["status"] == "ok" for step in tool_steps)
        assert any(isinstance(step["duration_ms"], int) for step in tool_steps)
        assert body["summary"]["model_calls"] == len(model_steps)
        assert body["summary"]["tool_calls"] == len(tool_steps)
        assert body["summary"]["tokens"] > 0

        # 覆盖全部模型调用：Supervisor 规划/汇总与 Reviewer 直接调用也出现在导出中
        stats = (await client.get("/api/v1/stats")).json()
        assert len(model_steps) == stats["llm"]["calls"] == 7
        assert {step["agent"] for step in model_steps} == {
            "supervisor",
            "researcher",
            "coder",
            "reviewer",
        }
        assert sum(1 for step in model_steps if step["agent"] == "supervisor") == 2
        assert sum(1 for step in model_steps if step["agent"] == "reviewer") == 2
        assert body["summary"]["tokens"] == stats["llm"]["tokens"] == stats["tokens"] == 880
        assert all(step["step"] is not None for step in model_steps)
        assert all(isinstance(step["duration_ms"], int) for step in model_steps)

        assert (await client.get("/api/v1/tasks/missing/replay")).status_code == 404


async def test_replay_export_falls_back_to_agent_step_for_legacy_tasks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    state = State(task=Task(title="legacy", goal="g", status=TaskStatus.COMPLETED))
    # 构造旧版任务：只有 agent.step 计量事件，没有 model.called
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    await repo.save(state)
    await store.append(
        AgentEvent(
            task_id=state.task.id,
            type=EventType.AGENT_STEP,
            agent="researcher",
            seq=1,
            payload={
                "step": 1,
                "tokens": 120,
                "input_tokens": 100,
                "output_tokens": 20,
                "duration_ms": 15,
                "model": "legacy-model",
                "tool_calls": [],
            },
        )
    )
    await repo.aclose()
    await store.aclose()

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        response = await client.get(f"/api/v1/tasks/{state.task.id}/replay")
        assert response.status_code == 200
        body = response.json()
        assert body["summary"]["model_calls"] == 1
        assert body["summary"]["tokens"] == 120
        assert body["summary"]["input_tokens"] == 100
        assert body["summary"]["output_tokens"] == 20
        assert body["summary"]["model_duration_ms"] == 15
        step = body["steps"][0]
        assert step["kind"] == "model_call"
        assert step["agent"] == "researcher"
        assert step["model"] == "legacy-model"


async def test_task_list_supports_server_filters_and_sorting(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        research_a = (
            await client.post(
                "/api/v1/tasks", json={"title": "r1", "goal": "g", "mode": "research"}
            )
        ).json()["id"]
        run_b = (
            await client.post("/api/v1/tasks", json={"title": "r2", "goal": "g", "mode": "run"})
        ).json()["id"]
        research_c = (
            await client.post(
                "/api/v1/tasks", json={"title": "r3", "goal": "g", "mode": "research"}
            )
        ).json()["id"]
        await client.post(f"/api/v1/tasks/{run_b}/start")
        await wait_until(lambda: app.state.states[run_b].task.status in TERMINAL_TASK_STATUSES)

        research_only = (await client.get("/api/v1/tasks", params={"mode": "research"})).json()
        assert [t["id"] for t in research_only] == [research_a, research_c]

        desc = (
            await client.get("/api/v1/tasks", params={"mode": "research", "sort": "created_desc"})
        ).json()
        assert [t["id"] for t in desc] == [research_c, research_a]

        completed = (await client.get("/api/v1/tasks", params={"status": "completed"})).json()
        assert [t["id"] for t in completed] == [run_b]

        assert (await client.get("/api/v1/tasks", params={"mode": "bad"})).status_code == 422


async def test_split_cost_pricing_metrics_and_degradation_flags(tmp_path: Path) -> None:
    app = create_app(
        _settings(
            tmp_path,
            cost_input_per_1k_tokens=3.0,
            cost_output_per_1k_tokens=6.0,
            sandbox_mode="local",
            browser_mode="fake",
        )
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        container = app.state.container
        container.llm_metrics.record(
            "t" * 32, 10, 1500, model="m1", input_tokens=1000, output_tokens=500
        )
        container.runtime_health.mark("sandbox", "image missing token=secret123456")
        stats = (await client.get("/api/v1/stats")).json()
        assert stats["cost_estimate"] == 6.0
        assert stats["llm"]["by_model"]["m1"]["cost_estimate"] == 6.0
        assert stats["llm"]["by_model"]["m1"]["input_tokens"] == 1000
        assert stats["llm"]["by_model"]["m1"]["output_tokens"] == 500
        codes = {item["code"] for item in stats["degradations"]}
        assert {"mock_llm", "fake_browser", "local_sandbox", "sandbox_unavailable"} <= codes
        assert "secret123456" not in stats["runtime_health"]["sandbox"]
        assert "***redacted***" in stats["runtime_health"]["sandbox"]
        metrics = (await client.get("/metrics")).text
        assert 'aw_llm_model_calls{model="m1"} 1' in metrics
        assert "aw_llm_estimated_cost 6.0" in metrics
