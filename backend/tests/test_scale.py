"""规模化 / 卫生验收：/07/08/09/10、、、.

- 增量统计与旧全量扫描语义等价
- 有界内存历史下 SSE 从 EventStore 回放
- writer 故障经 /readyz 暴露
- gc 保留期清理
- LLM 延迟 / token 明细 / 成本估算
- 导入 api.main 无副作用
- 数据目录相对仓库根解析
- local 沙箱超时杀进程树并回收管道
- tests.helpers 从任意 cwd 可导入
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sse_starlette.sse import AppStatus

from agent_workbench.api.container import AppContainer
from agent_workbench.api.main import create_app
from agent_workbench.api.service import TaskService, TimedProvider
from agent_workbench.config import Settings
from agent_workbench.core.models import EventType, LLMResponse, ReviewVerdict, TaskStatus, utcnow
from agent_workbench.llm.mock import MockProvider, demo_script
from agent_workbench.observability.metrics import LLMMetrics
from agent_workbench.tools.sandbox.runner import SandboxRunPythonTool

_BACKEND = Path(__file__).resolve().parents[1]
_REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _reset_sse_exit_event():
    # sse-starlette 的全局退出事件绑定首个使用它的事件循环；跨用例必须重置
    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        artifacts_dir=tmp_path,
        checkpoint_db=tmp_path / "ck.db",
        llm_api_key=None,
        **overrides,
    )


async def _wait_for(check: Callable[[], Awaitable[bool]], timeout_s: float = 8.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not await check():  # noqa: ASYNC110 -- 轮询持久化/落盘状态，无事件可订阅
            await asyncio.sleep(0.02)


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _run_to_completion(service: TaskService, task_id: str) -> None:
    await service.start(task_id)

    async def _done() -> bool:
        return service.get(task_id).task.status is TaskStatus.COMPLETED

    await _wait_for(_done)
    await service.runners[task_id]
    # 收尾协程异步落盘：等它结束，避免与删除/gc 竞争
    if service._finalizers:
        await asyncio.gather(*tuple(service._finalizers), return_exceptions=True)


# ---- 增量统计与旧全量扫描语义等价 ----


async def test_stats_incremental_matches_full_scan(tmp_path: Path) -> None:
    container = AppContainer(_settings(tmp_path))
    await container.startup()
    service = container.service
    try:
        task = await service.create("t", "跑通循环", "run")
        await _run_to_completion(service, task.id)
        stats = service.stats()

        # 旧语义参考实现：全量扫描历史（迁移前的 stats 逻辑）
        history = container.bus.history(task.id)
        totals = {
            "events": len(history),
            "tool_calls": 0,
            "injections": 0,
            "egress_blocked": 0,
            "approvals": 0,
        }
        per_agent: dict[str, dict[str, int]] = {}
        latencies: list[dict[str, Any]] = []
        recent: list[dict[str, Any]] = []
        for event in history:
            kind = event.type.value
            if kind == EventType.TOOL_CALLED.value:
                totals["tool_calls"] += 1
            elif kind == EventType.INJECTION_BLOCKED.value:
                totals["injections"] += 1
            elif kind == EventType.EGRESS_BLOCKED.value:
                totals["egress_blocked"] += 1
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
            if kind == EventType.TOOL_RESULT.value and event.payload.get("duration_ms") is not None:
                latencies.append(
                    {"name": event.payload.get("name"), "ms": event.payload["duration_ms"]}
                )
            recent.append({"task_id": task.id, "type": kind, "seq": event.seq})
        for key, value in totals.items():
            assert stats[key] == value, key
        assert stats["per_agent"] == per_agent
        assert stats["latencies"] == latencies[-12:]
        assert [
            (i["task_id"], i["type"], i["seq"])
            for i in sorted(stats["recent"], key=lambda i: i["seq"])
        ] == [
            # recent 窗口语义是「最新 14 条」；真流式（AW2-P2-008）后事件总数
            # 远超 14，全量扫描参考实现必须取尾部而非头部。
            (i["task_id"], i["type"], i["seq"])
            for i in sorted(recent[-14:], key=lambda i: i["seq"])
        ]
        states = list(service.states.values())
        assert stats["tokens"] == sum(s.tokens_used for s in states)
        assert stats["steps"] == sum(s.steps for s in states)
        assert f"aw_events {len(history)}" in service.metrics()
    finally:
        await container.shutdown()


# ---- 有界内存历史 + SSE 从 EventStore 回放 ----


async def test_sse_replay_from_store_beyond_memory(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, history_limit=2))
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        # agent.stream 仅内存/SSE 广播，不落盘（AW-P2-003）：用实时订阅记录 stream
        # 序号，落盘等价与回放连续性断言只约束审计事件（瞬态信号允许缺席）。
        probe = app.state.bus.subscribe(tid)
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        await app.state.service.runners[tid]
        stream_seqs: set[int] = set()
        while not probe.empty():
            event = probe.get_nowait()
            if event.type is EventType.AGENT_STREAM:
                stream_seqs.add(event.seq)
        app.state.bus.unsubscribe(tid, probe)
        assert stream_seqs  # 流式任务确实产生过瞬态 stream 事件

        async def _persisted() -> bool:
            stored = await app.state.container.event_store.load(tid)
            return len(stored) == app.state.bus.counters(tid)["events"] - len(stream_seqs)

        await _wait_for(_persisted)
        assert len(app.state.bus.history(tid)) == 2  # 内存只留最近 2 条

        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        ids = [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]
        # 审计事件全量回放、无缺口；stream 序号按设计缺席
        assert ids == [seq for seq in range(1, ids[-1] + 1) if seq not in stream_seqs]
        assert "event: agent.started" in body
        assert "event: task.completed" in body
        assert app.state.bus._subscribers.get(tid, []) == []  # finally 清理

        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", headers={"Last-Event-ID": "1"}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        ids = [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]
        assert ids[0] == 2


# ---- / writer 故障经 /readyz 暴露 ----


async def test_readyz_reports_writer_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        bus = app.state.bus

        def broken(event: Any) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(bus, "_append_trace", broken)
        await bus.publish("probe", EventType.AGENT_STEP)

        async def _failed() -> bool:
            return bus.health()["failures"] > 0

        await _wait_for(_failed)
        resp = await client.get("/readyz")
        assert resp.status_code == 200  # writer 仍存活（记录并继续）
        writer = resp.json()["checks"]["bus_writer"]
        assert writer["alive"] is True
        assert writer["failures"] >= 1
        assert "disk full" in writer["last_error"]


async def test_readyz_db_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:

        async def _not_writable() -> bool:
            return False

        monkeypatch.setattr(app.state.container.repository, "writable", _not_writable)
        resp = await client.get("/readyz")
        assert resp.status_code == 503
        assert resp.json()["status"] == "not_ready"
        assert resp.json()["checks"]["db_writable"] is False


# ---- gc 保留期清理 ----


async def test_gc_retention(tmp_path: Path) -> None:
    container = AppContainer(_settings(tmp_path, retention_days=30))
    await container.startup()
    service = container.service
    try:
        old = await service.create("old", "g", "run")
        await _run_to_completion(service, old.id)
        fresh = await service.create("fresh", "g", "run")
        await _run_to_completion(service, fresh.id)
        pending = await service.create("pending", "g", "run")

        aged = utcnow() - timedelta(days=40)
        service.get(old.id).task.updated_at = aged
        service.get(pending.id).task.updated_at = aged  # 非终态：永不清理
        assert (tmp_path / old.id).is_dir()

        report = await service.gc()
        assert report == {"removed": [old.id], "retention_days": 30}
        assert not (tmp_path / old.id).exists()  # 产物目录一并清理
        assert await container.repository.load(old.id) is None
        assert await container.event_store.load(old.id) == []
        assert service.get(fresh.id).task.status is TaskStatus.COMPLETED
        assert service.get(pending.id).task.status is TaskStatus.PENDING

        assert (await service.gc(retention_days=100))["removed"] == []
    finally:
        await container.shutdown()


async def test_delete_cleans_artifacts_and_longterm_memory(tmp_path: Path) -> None:
    """AW3-02：删除任务同时清理产物目录与引用该任务的长期记忆条目."""
    from agent_workbench.memory.longterm import MemoryItem  # noqa: PLC0415

    container = AppContainer(_settings(tmp_path))
    await container.startup()
    service = container.service
    try:
        task = await service.create("t", "g", "run")
        await _run_to_completion(service, task.id)
        assert (tmp_path / task.id).is_dir()
        await container.longterm_memory.add(
            MemoryItem(content="任务结论", task_id=task.id, tags=["task_conclusion"])
        )
        await container.longterm_memory.add(MemoryItem(content="无关条目", task_id="other"))
        await service.delete(task.id)
        assert not (tmp_path / task.id).exists()
        remaining = await container.longterm_memory.all()
        assert [item.task_id for item in remaining] == ["other"]
    finally:
        await container.shutdown()


async def test_delete_allows_interrupted_and_pending_but_not_running(tmp_path: Path) -> None:
    from agent_workbench.api.service import TaskConflict  # noqa: PLC0415
    from agent_workbench.core.models import Task  # noqa: PLC0415
    from agent_workbench.core.state import State  # noqa: PLC0415

    container = AppContainer(_settings(tmp_path))
    await container.startup()
    service = container.service
    try:
        pending = await service.create("pending", "g", "run")
        await service.delete(pending.id)
        assert pending.id not in service.states

        interrupted = await service.create("interrupted", "g", "run")
        state = service.get(interrupted.id)
        state.set_status(TaskStatus.INTERRUPTED)
        await container.repository.save(state)
        (tmp_path / interrupted.id / "research").mkdir(parents=True)
        await service.delete(interrupted.id)
        assert not (tmp_path / interrupted.id).exists()

        running_state = State(task=Task(title="running", goal="g"))
        running_state.set_status(TaskStatus.RUNNING)
        service.states[running_state.task.id] = running_state
        await container.repository.save(running_state)
        with pytest.raises(TaskConflict, match="running"):
            await service.delete(running_state.task.id)
        assert running_state.task.id in service.states
    finally:
        await container.shutdown()


async def test_gc_cleans_orphan_dirs_and_expired_memory(tmp_path: Path) -> None:
    """定期清理：孤儿产物目录（超保留期）与过期记忆条目一并移除."""
    import sqlite3  # noqa: PLC0415

    from agent_workbench.core.models import utcnow as _utcnow  # noqa: PLC0415
    from agent_workbench.memory.longterm import MemoryItem  # noqa: PLC0415

    container = AppContainer(_settings(tmp_path, retention_days=30))
    await container.startup()
    service = container.service
    try:
        orphan = tmp_path / ("f" * 32)
        orphan.mkdir()
        trace = orphan / "trace.jsonl"
        trace.write_text("{}\n", encoding="utf-8")
        old_ts = (utcnow() - timedelta(days=40)).timestamp()
        os.utime(trace, (old_ts, old_ts))
        foreign = tmp_path / "not-a-task-dir"
        foreign.mkdir()

        expired = MemoryItem(
            content="expired",
            created_at=utcnow() - timedelta(days=200),
            expires_at=utcnow() - timedelta(days=1),
        )
        fresh = MemoryItem(content="fresh", task_id="live-task")
        await container.longterm_memory.add(expired)
        await container.longterm_memory.add(fresh)

        report = await service.gc()
        assert report == {"removed": [], "retention_days": 30}
        assert not orphan.exists()
        assert foreign.exists()
        db = sqlite3.connect(tmp_path / "longterm_memory.db")
        try:
            rows = db.execute("SELECT content FROM memory_items").fetchall()
        finally:
            db.close()
        assert [r[0] for r in rows] == ["fresh"]
    finally:
        await container.shutdown()


# ---- LLM 延迟 / token 明细 / 成本估算 ----


async def test_llm_latency_and_cost_in_stats(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, cost_per_1k_tokens=2.0))
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        await app.state.service.runners[tid]

        stats = (await client.get("/api/v1/stats")).json()
        assert stats["llm"]["calls"] == 2  # demo_script：一次工具调用 + 一次总结
        assert stats["llm"]["avg_ms"] >= 0
        assert stats["llm"]["tokens"] == stats["tokens"]
        assert len(stats["llm"]["recent"]) == 2
        assert stats["cost_per_1k_tokens"] == 2.0
        assert stats["cost_estimate"] == round(stats["tokens"] / 1000 * 2.0, 6)

        steps = [e for e in app.state.bus.history(tid) if e.type is EventType.AGENT_STEP]
        assert [e.payload["tokens"] for e in steps] == [120, 80]
        assert all("duration_ms" in e.payload for e in steps)
        assert "aw_llm_calls 2" in (await client.get("/metrics")).text


async def test_timed_provider_records_structured_calls() -> None:
    metrics = LLMMetrics()
    inner = MockProvider([LLMResponse(content='{"approved": true, "comments": ""}', tokens=9)])
    provider = TimedProvider(inner, "t" * 32, metrics)
    verdict = await provider.generate_structured([], ReviewVerdict)
    assert isinstance(verdict, ReviewVerdict)
    assert verdict.approved is True
    summary = metrics.summary()
    assert summary["calls"] == 1
    assert summary["max_ms"] >= 0
    metrics.forget("t" * 32)
    assert metrics.summary()["calls"] == 0


# ---- 导入 api.main 无副作用 ----


async def test_global_task_concurrency_is_bounded(tmp_path: Path) -> None:
    """AW_MAX_CONCURRENT_TASKS：同时运行的 runner 不超过槽位数，超出排队后仍完成."""
    app = create_app(_settings(tmp_path, max_concurrent_tasks=1))
    active = 0
    peak = 0

    class TrackingProvider(MockProvider):
        async def generate(self, messages, tools=None):  # type: ignore[no-untyped-def]
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.02)
                return await super().generate(messages, tools=tools)
            finally:
                active -= 1

    app.state.container.provider_factory = lambda settings, mode: TrackingProvider(
        script=demo_script()
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        task_ids: list[str] = []
        for index in range(2):
            created = await client.post("/api/v1/tasks", json={"title": f"t{index}", "goal": "g"})
            tid = created.json()["id"]
            task_ids.append(tid)
            started = await client.post(f"/api/v1/tasks/{tid}/start")
            assert started.status_code == 200

        async def _completed(tid: str) -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        for tid in task_ids:
            await _wait_for(lambda tid=tid: _completed(tid))
            await app.state.service.runners[tid]
        assert peak == 1
        assert all(app.state.states[tid].task.status is TaskStatus.COMPLETED for tid in task_ids)
        assert app.state.service._run_slots._value == 1


def test_import_main_has_no_side_effects(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    code = (
        "import pathlib, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import agent_workbench.api.main as m\n"
        "assert 'app' not in vars(m), 'eager app instance at import time'\n"
        "assert not pathlib.Path(sys.argv[2]).exists(), 'import created data dir'\n"
        "assert m.app.title == 'AgentWorkbench'\n"
        "assert m.app is m.app\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("AW_")}
    env["AW_ARTIFACTS_DIR"] = str(data_dir)
    proc = subprocess.run(  # noqa: S603 -- 测试子进程：sys.executable + 固定参数
        [sys.executable, "-c", code, str(_BACKEND), str(data_dir)],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---- 数据目录相对仓库根解析 ----


def test_relative_data_dirs_resolve_to_repo_root(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=Path("artifacts"), llm_api_key=None)
    assert settings.artifacts_dir.is_absolute()
    assert settings.artifacts_dir == _REPO_ROOT / "artifacts"
    assert settings.checkpoint_db == _REPO_ROOT / "artifacts" / "checkpoints.db"
    assert settings.state_db == _REPO_ROOT / "artifacts" / "workbench.db"
    custom = Settings(artifacts_dir=tmp_path, checkpoint_db=Path("custom/ck.db"), llm_api_key=None)
    assert custom.checkpoint_db == (_REPO_ROOT / "custom" / "ck.db").resolve()
    assert custom.state_db == tmp_path / "workbench.db"


# ---- local 沙箱超时杀进程树并回收管道 ----


async def test_local_sandbox_timeout_kills_process_tree(tmp_path: Path) -> None:
    tid = "a" * 32
    workdir = tmp_path / tid / "sandbox"
    workdir.mkdir(parents=True)
    (workdir / "child.py").write_text(
        "import pathlib, time\n"
        "while True:\n"
        "    pathlib.Path('child.beat').write_text('beat')\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    tool = SandboxRunPythonTool(tmp_path, mode="local", timeout_s=2)
    code = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, 'child.py'])\n"
        "time.sleep(60)\n"
    )
    with pytest.raises(TimeoutError):
        await tool.run(task_id=tid, code=code)
    beat = workdir / "child.beat"
    assert beat.is_file()
    before = beat.stat().st_mtime_ns
    await asyncio.sleep(0.5)
    assert beat.stat().st_mtime_ns == before  # 孙进程随进程树被杀，心跳停止
    # 管道已回收、事件循环健康：后续沙箱调用仍可用
    result = await tool.run(task_id="b" * 32, code="print('ok')")
    assert "ok" in result


# ---- tests.helpers 从任意 cwd 可导入 ----


def test_helpers_importable_from_foreign_cwd(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AW_")}
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(  # noqa: S603 -- 测试子进程：sys.executable + 固定参数
        [
            sys.executable,
            "-m",
            "pytest",
            str(_BACKEND / "tests" / "test_sandbox.py"),
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
