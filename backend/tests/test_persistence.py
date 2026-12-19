"""轨道 B 回归：服务层 + 持久化 + interrupted + resume.

覆盖：schema 迁移版本管理、启动标记 interrupted、resume 跳过已完成子任务
（崩溃模拟 = 取消 runner）、重启后 SSE 回放、服务层 API parity。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest
from sse_starlette.sse import AppStatus

from agent_workbench.api.container import AppContainer
from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    TERMINAL_EVENT_TYPES,
    AgentEvent,
    AgentPhase,
    AgentStats,
    ApprovalRequest,
    EventType,
    LLMResponse,
    Message,
    Plan,
    QualityStatus,
    Result,
    ReviewRecord,
    SubTask,
    Task,
    TaskStatus,
    ToolCall,
)
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider, research_script
from agent_workbench.llm.provider import LLMUnavailableError
from agent_workbench.memory.checkpoint import CheckpointStore
from agent_workbench.memory.persistence import (
    MIGRATIONS,
    EventStore,
    TaskRepository,
    apply_migrations,
)


@pytest.fixture(autouse=True)
def _reset_sse_exit_event():
    # sse-starlette 的全局退出事件绑定首个使用它的事件循环；
    # function 级循环的测试之间必须重置，否则跨用例 SSE 报 different event loop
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
        while not await check():  # noqa: ASYNC110 -- poll real async persistence state
            await asyncio.sleep(0.02)


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _sample_plan() -> Plan:
    return Plan(
        subtasks=[
            SubTask(id="s1", kind="research", description="抓取", assignee="researcher"),
            SubTask(id="s2", kind="code", description="分析", assignee="coder"),
        ],
        termination_criterion="完成",
    )


class _GatedCoderProvider(MockProvider):
    """coder 的首次请求被闸门挡住：用于在第二个子任务中途模拟崩溃."""

    def __init__(self, gate: asyncio.Event) -> None:
        super().__init__(by_role=research_script())
        self._gate = gate

    async def generate(
        self, messages: list, tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        if self._is_coder(messages):
            await self._gate.wait()
        return await super().generate(messages, tools)

    @staticmethod
    def _is_coder(messages: list) -> bool:
        return bool(
            messages and messages[0].role == "system" and "[role:coder]" in messages[0].content
        )

    def role_request_count(self, role: str) -> int:
        return sum(
            1
            for messages, _ in self.requests
            if messages and messages[0].role == "system" and f"[role:{role}]" in messages[0].content
        )


# ---- schema 迁移与版本管理 ----


async def test_schema_migration_versioning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "state.db"
    repo = TaskRepository(db_path)
    state = State(task=Task(title="t", goal="g"))
    await repo.save(state)

    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
        row = await cursor.fetchone()
    assert row is not None
    assert row[0] == len(MIGRATIONS)

    # 模拟代码升级到 v2：追加一条迁移，旧库应原地升级且数据保留
    monkeypatch.setattr(
        "agent_workbench.memory.persistence.MIGRATIONS",
        (*MIGRATIONS, "ALTER TABLE tasks ADD COLUMN note TEXT;"),
    )
    await repo.save(state)
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == len(MIGRATIONS) + 1
        cursor = await db.execute("SELECT note FROM tasks WHERE id = ?", (state.task.id,))
        assert await cursor.fetchone() is not None
    restored = await repo.load(state.task.id)
    assert restored is not None
    assert restored.task.title == "t"

    # 库版本新于代码支持版本：拒绝打开
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="newer than supported"):
        await repo.load(state.task.id)


async def test_interrupted_migration_rolls_back_and_can_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """迁移脚本与版本更新必须同事务，中途失败不得留下半张表."""
    db_path = tmp_path / "atomic.db"
    broken = (
        "CREATE TABLE migration_one (id INTEGER PRIMARY KEY);",
        "CREATE TABLE migration_two (id INTEGER PRIMARY KEY); INVALID SQL;",
    )
    monkeypatch.setattr("agent_workbench.memory.persistence.MIGRATIONS", broken)
    async with aiosqlite.connect(db_path) as db:
        with pytest.raises(Exception, match="syntax"):
            await apply_migrations(db)
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('migration_one', 'migration_two')"
        )
        assert await cursor.fetchall() == []
        cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
        assert await cursor.fetchone() is None

    monkeypatch.setattr(
        "agent_workbench.memory.persistence.MIGRATIONS",
        (
            "CREATE TABLE migration_one (id INTEGER PRIMARY KEY);",
            "CREATE TABLE migration_two (id INTEGER PRIMARY KEY);",
        ),
    )
    async with aiosqlite.connect(db_path) as db:
        assert await apply_migrations(db) == 2
        cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
        row = await cursor.fetchone()
        assert row is not None and row[0] == 2


async def test_quality_status_migration_backfills_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """历史数据口径显式回填——带 REVIEW NOT PASSED 的旧 COMPLETED → failed，
    其余旧 COMPLETED → not_evaluated（不可比较），不能冒充 passed。"""
    db_path = tmp_path / "legacy.db"
    # 只取 v1（质量轴之前）模拟旧库；不能用 [:-1]——追加 v3 后会把 v2 也带进来
    v1_only = MIGRATIONS[:1]

    async def write_legacy() -> None:
        async with aiosqlite.connect(db_path) as db:
            assert await apply_migrations(db) == len(v1_only)  # 建 v1 schema + schema_version 表
            now = "2026-01-01T00:00:00+00:00"
            await db.execute(
                "INSERT INTO tasks (id, title, goal, mode, status, created_at, updated_at, "
                "final_output, error, plan_json, results_json, review_json, agent_stats_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "failed-task",
                    "t1",
                    "g",
                    "research",
                    "completed",
                    now,
                    now,
                    "未通过评审 [REVIEW NOT PASSED]\n...",
                    None,
                    None,
                    None,
                    None,
                    "{}",
                ),
            )
            await db.execute(
                "INSERT INTO tasks (id, title, goal, mode, status, created_at, updated_at, "
                "final_output, error, plan_json, results_json, review_json, agent_stats_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "passed-task",
                    "t2",
                    "g",
                    "research",
                    "completed",
                    now,
                    now,
                    "# 报告",
                    None,
                    None,
                    None,
                    None,
                    "{}",
                ),
            )
            await db.commit()

    monkeypatch.setattr("agent_workbench.memory.persistence.MIGRATIONS", v1_only)
    await write_legacy()
    monkeypatch.undo()

    # 升级到含 v2 的代码：迁移应原地加列并回填
    repo = TaskRepository(db_path)
    failed = await repo.load("failed-task")
    passed = await repo.load("passed-task")
    assert failed is not None and passed is not None
    assert failed.task.quality_status is QualityStatus.FAILED
    assert passed.task.quality_status is QualityStatus.NOT_EVALUATED  # 不可比较，不冒充 passed


async def test_repository_roundtrip_and_interrupted_marking(tmp_path: Path) -> None:
    repo = TaskRepository(tmp_path / "state.db")
    running = State(task=Task(title="r", goal="g", mode="research"))
    running.plan = _sample_plan()
    running.results = [Result(subtask_id="s1", agent="researcher", summary="s", content="c")]
    running.review = ReviewRecord(rounds=1, approved=True, comments="ok")
    running.agent_stats = {"supervisor": AgentStats(steps=2, tokens=150)}
    running.final_output = "# 报告"
    running.set_status(TaskStatus.RUNNING)
    pending = State(task=Task(title="p", goal="g"))
    completed = State(task=Task(title="c", goal="g"))
    completed.set_status(TaskStatus.COMPLETED)
    failed = State(task=Task(title="f", goal="g"))
    failed.set_status(TaskStatus.FAILED)
    cancelled = State(task=Task(title="x", goal="g"))
    cancelled.set_status(TaskStatus.CANCELLED)
    for state in (running, pending, completed, failed, cancelled):
        await repo.save(state)

    interrupted = await repo.mark_interrupted()
    assert set(interrupted) == {running.task.id, pending.task.id}

    restored = await repo.load(running.task.id)
    assert restored is not None
    assert restored.task.status is TaskStatus.INTERRUPTED
    assert restored.plan is not None
    assert [st.id for st in restored.plan.subtasks] == ["s1", "s2"]
    assert [r.subtask_id for r in restored.results] == ["s1"]
    assert restored.review is not None
    assert restored.review.approved
    assert restored.agent_stats["supervisor"].tokens == 150
    assert restored.steps == 2
    assert restored.tokens_used == 150
    assert restored.final_output == "# 报告"

    by_id = {s.task.id: s.task.status for s in await repo.load_all()}
    assert by_id[completed.task.id] is TaskStatus.COMPLETED
    assert by_id[failed.task.id] is TaskStatus.FAILED
    assert by_id[cancelled.task.id] is TaskStatus.CANCELLED
    assert await repo.load("missing") is None


async def test_pending_approval_restores_only_for_active_tasks(tmp_path: Path) -> None:
    """AW-07：重启后已中断任务的待审批项不再恢复，残留记录被清理."""
    repo = TaskRepository(tmp_path / "state.db")
    stale = ApprovalRequest(task_id="interrupted-task", tool_call=ToolCall(name="sandbox.run_python"))
    active = ApprovalRequest(task_id="active-task", tool_call=ToolCall(name="sandbox.run_python"))
    await repo.save_approval(stale)
    await repo.save_approval(active)

    bus = MessageBus(tmp_path)
    restored_gate = ApprovalGate(bus, timeout_s=30, store=repo)
    await restored_gate.restore()  # 默认无活跃任务：全部视为残留并清理
    assert restored_gate.pending_request("interrupted-task") is None
    assert await repo.load_approvals() == []
    assert restored_gate.decide("interrupted-task", stale.id, True) is False

    # 活跃任务显式恢复后仍可正常决策
    await repo.save_approval(active)
    gate2 = ApprovalGate(bus, timeout_s=30, store=repo)
    await gate2.restore(active_task_ids={"active-task"})
    pending = gate2.pending_request("active-task")
    assert pending is not None and pending.id == active.id
    assert gate2.pending_request("interrupted-task") is None
    assert gate2.decide("active-task", active.id, True, operator="after-restart")
    assert await gate2._pending[active.id].future == "approved"
    await repo.delete_approval(active.id)
    assert await repo.load_approvals() == []
    await repo.aclose()


async def test_event_store_append_and_load(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "state.db")
    e1 = AgentEvent(task_id="a", type=EventType.AGENT_STARTED, agent="supervisor", seq=1)
    e2 = AgentEvent(
        task_id="a", type=EventType.TOOL_CALLED, payload={"name": "builtin.list_artifacts"}, seq=2
    )
    e3 = AgentEvent(task_id="b", type=EventType.TASK_COMPLETED, payload={"output": "完成"}, seq=1)
    for event in (e2, e1, e3):  # 乱序写入，读取按 seq 排序
        await store.append(event)

    loaded = await store.load("a")
    assert [e.seq for e in loaded] == [1, 2]
    assert loaded[0].type is EventType.AGENT_STARTED
    assert loaded[0].agent == "supervisor"
    assert loaded[1].payload == {"name": "builtin.list_artifacts"}
    assert loaded[0].ts == e1.ts
    grouped = await store.load_all()
    assert set(grouped) == {"a", "b"}
    assert grouped["b"][0].payload == {"output": "完成"}
    assert await store.load("missing") == []
    await store.aclose()


async def test_checkpoint_seq_is_monotonic_not_steps(tmp_path: Path) -> None:
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    state = State(task=Task(title="t", goal="g"))
    state.steps = 3
    state.final_output = "第一版"
    await checkpoint.save(state)
    state.final_output = "第二版"  # steps 不变，旧主键会覆盖
    await checkpoint.save(state)

    restored = await checkpoint.latest(state.task.id)
    assert restored is not None
    assert restored.final_output == "第二版"
    async with aiosqlite.connect(tmp_path / "ck.db") as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM checkpoints WHERE task_id = ?", (state.task.id,)
        )
        row = await cursor.fetchone()
    assert row is not None
    assert row[0] == 2


# ---- 启动恢复 ----


async def test_checkpoint_redacts_secrets_before_persisting(tmp_path: Path) -> None:
    """checkpoint 含 messages/final_output，落盘前必须脱敏，密钥不明文进 SQLite."""
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    state = State(task=Task(title="t", goal="g"))
    state.messages = [
        Message(role="tool", content="Authorization: Bearer " + "x" * 24),
        Message(role="assistant", content="结论里复述了密钥 AKIA" + "ABCDEFGHIJKLMNOP"),
    ]
    state.final_output = "报告草稿 api_key = hunter2 结尾"
    await checkpoint.save(state)

    async with aiosqlite.connect(tmp_path / "ck.db") as db:
        cursor = await db.execute(
            "SELECT state_json FROM checkpoints WHERE task_id = ?", (state.task.id,)
        )
        row = await cursor.fetchone()
    assert row is not None
    raw = row[0]
    assert "x" * 24 not in raw
    assert "AKIAABCDEFGHIJKLMNOP" not in raw
    assert "hunter2" not in raw
    assert "***redacted***" in raw


async def test_repository_redacts_final_output_before_persisting(tmp_path: Path) -> None:
    """任务仓库落盘同样脱敏 final_output/plan/results 里的密钥."""
    repo = TaskRepository(tmp_path / "repo.db")
    state = State(task=Task(title="t", goal="g"))
    state.final_output = "报告含 token = " + "ghp_" + "a" * 36
    state.plan = Plan(
        subtasks=[SubTask(id="s1", kind="research", description="d", assignee="researcher")],
        termination_criterion="c",
    )
    state.results = [
        Result(
            subtask_id="s1",
            agent="researcher",
            summary="s",
            content="抓取结果里有 password=secret123",
        )
    ]
    await repo.save(state)

    async with aiosqlite.connect(tmp_path / "repo.db") as db:
        cursor = await db.execute(
            "SELECT final_output, results_json FROM tasks WHERE id = ?", (state.task.id,)
        )
        row = await cursor.fetchone()
    assert row is not None
    assert "ghp_" not in row[0]
    assert "secret123" not in row[1]
    assert "***redacted***" in row[0]


async def test_storage_redaction_preserves_digests_commit_urls_and_goal(
    tmp_path: Path,
) -> None:
    """AW3-03：报告与任务目标中的摘要/提交地址不因落盘脱敏而变化."""
    digest = "ab" * 32
    commit_url = f"https://github.com/example/repo/commit/{digest}"
    goal = f"分析提交 {commit_url} 与摘要 {digest}"
    state = State(task=Task(title="t", goal=goal))
    state.final_output = f"# 报告\n提交 {commit_url}\n摘要 {digest}"
    repo = TaskRepository(tmp_path / "repo.db")
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    await repo.save(state)
    await checkpoint.save(state)

    loaded = await repo.load(state.task.id)
    snapshot = await checkpoint.latest(state.task.id)
    assert loaded is not None and snapshot is not None
    assert loaded.task.goal == goal
    assert loaded.final_output == state.final_output
    assert snapshot.task.goal == goal
    assert snapshot.final_output == state.final_output
    await repo.aclose()


async def test_startup_marks_interrupted_and_replays_events(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    running = State(task=Task(title="r", goal="g"))
    running.set_status(TaskStatus.RUNNING)
    await repo.save(running)
    tid = running.task.id
    await store.append(AgentEvent(task_id=tid, type=EventType.AGENT_STARTED, seq=1))
    await store.append(AgentEvent(task_id=tid, type=EventType.TASK_CANCELLED, seq=2))
    await store.aclose()

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        tasks = (await client.get("/api/v1/tasks")).json()
        assert tasks[0]["status"] == "interrupted"
        assert len(app.state.bus.history(tid)) == 2

        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        assert "event: agent.started" in body
        assert "event: task.cancelled" in body


# ---- 崩溃 → 重启 → resume（验收） ----


async def _crash_after_first_subtask(settings: Settings, provider: _GatedCoderProvider) -> str:
    """跑到 s1 落库、coder 被闸门挡在 s2 中途时取消 runner（模拟崩溃）."""
    app1 = create_app(settings)
    app1.state.container.provider_factory = lambda s, m: provider
    async with app1.router.lifespan_context(app1), _client(app1) as client:
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "调研趋势", "mode": "research"}
        )
        tid = created.json()["id"]
        assert (await client.post(f"/api/v1/tasks/{tid}/start")).status_code == 200
        repo = app1.state.container.repository

        async def _first_done() -> bool:
            state = await repo.load(tid)
            return state is not None and len(state.results) >= 1

        await _wait_for(_first_done)
        app1.state.service.runners[tid].cancel()
    return tid


async def test_crash_resume_skips_done_subtasks(tmp_path: Path) -> None:
    gate = asyncio.Event()
    provider = _GatedCoderProvider(gate)
    settings = _settings(tmp_path)
    tid = await _crash_after_first_subtask(settings, provider)

    persisted = await TaskRepository(settings.state_db).load(tid)
    assert persisted is not None
    assert persisted.task.status is TaskStatus.INTERRUPTED
    assert [r.subtask_id for r in persisted.results] == ["s1"]

    # 重启：同一 artifacts 目录，任务可见为 interrupted，SSE 可从 EventStore 回放
    gate.set()
    app2 = create_app(settings)
    app2.state.container.provider_factory = lambda s, m: provider
    async with app2.router.lifespan_context(app2), _client(app2) as client:
        tasks = (await client.get("/api/v1/tasks")).json()
        assert tasks[0]["id"] == tid
        assert tasks[0]["status"] == "interrupted"

        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        # 非用户主动取消（崩溃模拟）不发布 task.cancelled 终态事件
        assert "event: task.cancelled" not in body
        assert "task.completed" not in body

        researcher_before = provider.role_request_count("researcher")
        assert researcher_before == 2  # 首个子任务已消耗完整调研脚本

        resumed = await client.post(f"/api/v1/tasks/{tid}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "running"

        async def _completed() -> bool:
            return app2.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        state = app2.state.states[tid]
        assert {r.subtask_id for r in state.results} == {"s1", "s2"}
        # 验收核心：researcher 没有被重跑
        assert provider.role_request_count("researcher") == researcher_before
        assert provider.role_request_count("coder") == 1
        assert (await client.get(f"/api/v1/tasks/{tid}/report")).status_code == 200

        store = EventStore(settings.state_db)

        async def _terminal_stored() -> bool:
            events = await store.load(tid)
            return bool(events) and events[-1].type is EventType.TASK_COMPLETED

        await _wait_for(_terminal_stored)  # writer 落库相对发布是异步的
        events = await store.load(tid)
        assert events[-1].type is EventType.TASK_COMPLETED
        seqs = [e.seq for e in events]
        assert seqs == sorted(set(seqs))  # 跨重启 seq 单调续接
        researcher_starts = [
            e for e in events if e.type is EventType.AGENT_STARTED and e.agent == "researcher"
        ]
        assert len(researcher_starts) == 1

        # resume 后完整回放：旧运行无终态事件，末尾 task.completed 收口
        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        assert body.count("event: task.completed") == 1
        assert "event: task.cancelled" not in body


async def test_graceful_shutdown_restart_resume_emits_single_current_run_terminal(
    tmp_path: Path,
) -> None:
    """AW3-01：正常停服不发布 task.cancelled；重启续跑后当前运行只有一个末尾终态事件."""
    settings = _settings(tmp_path)
    started_event = asyncio.Event()

    class _BlockingProvider(MockProvider):
        async def generate(self, messages, tools=None):  # type: ignore[no-untyped-def]
            started_event.set()
            await asyncio.Event().wait()
            return await super().generate(messages, tools)

        async def generate_stream(self, messages, tools=None, on_chunk=None):  # type: ignore[no-untyped-def]
            started_event.set()
            await asyncio.Event().wait()
            return await super().generate_stream(messages, tools, on_chunk)

    app1 = create_app(settings)
    app1.state.container.provider_factory = lambda s, m: _BlockingProvider()
    async with app1.router.lifespan_context(app1), _client(app1) as client:
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "正常停服续跑", "mode": "run"}
        )
        tid = created.json()["id"]
        assert (await client.post(f"/api/v1/tasks/{tid}/start")).status_code == 200
        async with asyncio.timeout(5):
            await started_event.wait()
        assert app1.state.service.is_running(tid)
    # 正常关停：只标 interrupted 并持久化，不发布 task.cancelled
    persisted = await TaskRepository(settings.state_db).load(tid)
    assert persisted is not None
    assert persisted.task.status is TaskStatus.INTERRUPTED
    stored = await EventStore(settings.state_db).load(tid)
    assert stored
    assert all(e.type is not EventType.TASK_CANCELLED for e in stored)
    assert stored[-1].type not in (
        EventType.TASK_COMPLETED,
        EventType.TASK_FAILED,
        EventType.TASK_CANCELLED,
    )

    app2 = create_app(settings)
    app2.state.container.provider_factory = lambda s, m: MockProvider(
        script=[LLMResponse(content="续跑完成", tokens=5)]
    )
    async with app2.router.lifespan_context(app2), _client(app2) as client:
        resumed = await client.post(f"/api/v1/tasks/{tid}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["run"] == 2

        async def _completed() -> bool:
            return app2.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        await app2.state.bus.flush()
        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0, "run": 2}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        events = [
            AgentEvent.model_validate_json(line[6:])
            for line in body.splitlines()
            if line.startswith("data: ")
        ]
        assert events and all(e.run == 2 for e in events)
        terminals = [e for e in events if e.type in TERMINAL_EVENT_TYPES]
        assert [e.type for e in terminals] == [EventType.TASK_COMPLETED]
        assert events[-1].type is EventType.TASK_COMPLETED

        # 不带 run 过滤的兼容回放也只有一个终态且位于末尾
        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            full_body = "".join([chunk async for chunk in response.aiter_text()])
        full = [
            AgentEvent.model_validate_json(line[6:])
            for line in full_body.splitlines()
            if line.startswith("data: ")
        ]
        assert [e.run for e in full if e.run == 1]
        assert [e.type for e in full if e.type in TERMINAL_EVENT_TYPES] == [
            EventType.TASK_COMPLETED
        ]
        assert full[-1].type is EventType.TASK_COMPLETED


async def test_resume_discards_stale_approval_and_reissues(tmp_path: Path) -> None:
    """AW-07：中断任务续跑时重新发起审批，旧审批记录不残留."""
    settings = _settings(tmp_path, approval_timeout_s=5)
    repo = TaskRepository(settings.state_db)
    state = State(task=Task(title="t", goal="需要审批", mode="run"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    tid = state.task.id
    stale = ApprovalRequest(task_id=tid, tool_call=ToolCall(name="builtin.write_report"))
    await repo.save_approval(stale)

    provider = MockProvider(
        script=[
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        name="builtin.write_report", arguments={"content": "# 报告"}
                    )
                ],
                tokens=10,
            ),
            LLMResponse(content="审批后完成", tokens=10),
        ]
    )
    app = create_app(settings)
    app.state.container.provider_factory = lambda s, m: provider
    async with app.router.lifespan_context(app), _client(app) as client:
        assert await repo.load_approvals() == []  # 启动即清理遗留审批
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 200
        gate = app.state.gate

        async with asyncio.timeout(5):
            while gate.pending_request(tid) is None:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        fresh = gate.pending_request(tid)
        assert fresh is not None and fresh.id != stale.id
        assert gate.decide(tid, fresh.id, True)

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        assert await repo.load_approvals() == []


async def test_http_cancel_then_resume_same_process(tmp_path: Path) -> None:
    gate = asyncio.Event()
    provider = _GatedCoderProvider(gate)
    app = create_app(_settings(tmp_path))
    app.state.container.provider_factory = lambda s, m: provider
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "g", "mode": "research"}
        )
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")
        repo = app.state.container.repository

        async def _first_done() -> bool:
            state = await repo.load(tid)
            return state is not None and len(state.results) >= 1

        await _wait_for(_first_done)
        assert (await client.post(f"/api/v1/tasks/{tid}/cancel")).status_code == 202

        async def _cancelled() -> bool:
            return app.state.states[tid].task.status is TaskStatus.CANCELLED

        await _wait_for(_cancelled)
        gate.set()
        # 用户主动取消是终态（L25）：不可 resume；崩溃/进程关闭才落 interrupted
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 409
        assert provider.role_request_count("researcher") == 2


async def test_run_mode_resume_after_restart(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    state = State(task=Task(title="t", goal="跑通循环"))
    state.set_status(TaskStatus.RUNNING)
    state.steps = 1
    state.tokens_used = 120
    await repo.save(state)
    await CheckpointStore(settings.checkpoint_db).save(state)

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        tid = state.task.id
        tasks = (await client.get("/api/v1/tasks")).json()
        assert tasks[0]["status"] == "interrupted"
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 200

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        report = await client.get(f"/api/v1/tasks/{tid}/report")
        assert report.status_code == 200
        assert report.json()["markdown"]


async def test_failed_retryable_task_resumes_preserving_completed_subtasks(
    tmp_path: Path,
) -> None:
    """AW3-21：模型临时错误失败的任务可续跑，已完成子任务结果保留且不重跑."""
    settings = _settings(tmp_path, concurrency=1)

    class _FlakyProvider(MockProvider):
        async def generate(self, messages, tools=None):  # type: ignore[no-untyped-def]
            role = self._detect_role(messages)
            if role == "coder":
                raise LLMUnavailableError("simulated provider outage")
            return await super().generate(messages, tools)

    app1 = create_app(settings)
    flaky = _FlakyProvider(by_role=research_script())
    app1.state.container.provider_factory = lambda s, m: flaky
    async with app1.router.lifespan_context(app1), _client(app1) as client:
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "调研趋势", "mode": "research"}
        )
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _failed() -> bool:
            return app1.state.states[tid].task.status is TaskStatus.FAILED

        await _wait_for(_failed)
        state = app1.state.states[tid]
        assert "LLMUnavailableError" in (state.error or "")
        assert state.task.error_retryable is True
        task_json = (await client.get(f"/api/v1/tasks/{tid}")).json()
        assert task_json["error_retryable"] is True
        persisted = await app1.state.container.repository.load(tid)
        assert persisted is not None
        assert [r.subtask_id for r in persisted.results] == ["s1"]
        history = app1.state.bus.history(tid)
        assert history[-1].type is EventType.TASK_FAILED

    resume_script = research_script()
    resume_script["supervisor"] = resume_script["supervisor"][1:]  # 计划已在 checkpoint
    resume_provider = MockProvider(by_role=resume_script)
    app2 = create_app(settings)
    app2.state.container.provider_factory = lambda s, m: resume_provider
    async with app2.router.lifespan_context(app2), _client(app2) as client:
        resumed = await client.post(f"/api/v1/tasks/{tid}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "running"
        assert resumed.json()["error_retryable"] is False

        async def _completed() -> bool:
            return app2.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        final = app2.state.states[tid]
        assert {r.subtask_id for r in final.results} == {"s1", "s2"}
        researcher_calls = [
            messages
            for messages, _ in resume_provider.requests
            if messages and "[role:researcher]" in messages[0].content
        ]
        assert researcher_calls == []  # 已完成子任务不重跑


async def test_non_retryable_failure_cannot_resume(tmp_path: Path) -> None:
    """AW3-21：逻辑类失败不可重试，resume 返回 409."""
    settings = _settings(tmp_path)

    class _BrokenLogicProvider(MockProvider):
        async def generate(self, messages, tools=None):  # type: ignore[no-untyped-def]
            raise ValueError("invalid model configuration")

        async def generate_stream(self, messages, tools=None, on_chunk=None):  # type: ignore[no-untyped-def]
            raise ValueError("invalid model configuration")

    app = create_app(settings)
    app.state.container.provider_factory = lambda s, m: _BrokenLogicProvider()
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _failed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.FAILED

        await _wait_for(_failed)
        assert app.state.states[tid].task.error_retryable is False
        resp = await client.post(f"/api/v1/tasks/{tid}/resume")
        assert resp.status_code == 409
        assert "not retryable" in resp.json()["detail"]


async def test_resume_conflicts_and_404(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (await client.post("/api/v1/tasks/missing/resume")).status_code == 404
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 409
        await client.post(f"/api/v1/tasks/{tid}/start")
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 409

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        assert (await client.post(f"/api/v1/tasks/{tid}/resume")).status_code == 409
        assert (await client.post(f"/api/v1/tasks/{tid}/cancel")).status_code == 409


async def test_concurrent_resume_single_runner(tmp_path: Path) -> None:
    """M10：并发 resume 必须串行化——一个成功、另一个 409，且只启动一个 runner."""
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    state = State(task=Task(title="t", goal="g", mode="run"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    await CheckpointStore(settings.checkpoint_db).save(state)

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        tid = state.task.id
        # 两个并发 resume：一个 200，一个 409（M10 用 _resuming 集合串行化）
        async with asyncio.timeout(10):
            results = await asyncio.gather(
                client.post(f"/api/v1/tasks/{tid}/resume"),
                client.post(f"/api/v1/tasks/{tid}/resume"),
                return_exceptions=True,
            )
        codes = sorted(r.status_code for r in results if not isinstance(r, BaseException))
        assert codes == [200, 409]
        # 只有一个 runner（未被第二个覆盖成孤儿）
        assert len(app.state.service.runners) == 1


async def test_resume_hydrates_full_checkpoint_over_stale_repository_row(tmp_path: Path) -> None:
    """双源一致性：仓库行缺少 plan/results/review 等时，恢复必须取 checkpoint 全量快照."""
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    checkpoint = CheckpointStore(settings.checkpoint_db)

    full = State(task=Task(title="t", goal="g", mode="research"))
    full.plan = _sample_plan()
    full.results = [Result(subtask_id="s1", agent="researcher", summary="s", content="c1")]
    full.review = ReviewRecord(rounds=1, approved=True, comments="ok")
    full.agent_stats = {"supervisor": AgentStats(steps=3, tokens=222)}
    full.messages = [Message(role="user", content="hello")]
    full.artifacts = ["x.txt"]
    full.steps = 3
    full.tokens_used = 222
    full.phase = AgentPhase.RUNNING
    full.task.quality_status = QualityStatus.PASSED
    full.set_status(TaskStatus.RUNNING)
    await checkpoint.save(full)

    # 仓库行是陈旧的：只有任务元信息，没有 plan/results/review/agent_stats
    stale = State(
        task=Task(id=full.task.id, title="t", goal="g", mode="research", status=TaskStatus.RUNNING)
    )
    await repo.save(stale)

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        state = app.state.states[full.task.id]
        assert state.task.status is TaskStatus.INTERRUPTED
        assert state.phase is AgentPhase.PENDING
        assert state.plan == full.plan
        assert [r.subtask_id for r in state.results] == ["s1"]
        assert state.review == full.review
        assert state.agent_stats["supervisor"].tokens == 222
        assert state.messages == full.messages
        assert state.artifacts == ["x.txt"]
        assert state.steps == 3
        assert state.tokens_used == 222
        assert state.task.quality_status is QualityStatus.PASSED

        # resume 后仍保留完整状态，且任务能正常跑完
        resumed = await client.post(f"/api/v1/tasks/{full.task.id}/resume")
        assert resumed.status_code == 200

        async def _completed() -> bool:
            return app.state.states[full.task.id].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        final = app.state.states[full.task.id]
        assert final.plan == full.plan
        assert [r.subtask_id for r in final.results] == ["s1", "s2"]


async def test_runner_escaped_exception_falls_to_failed_terminal_state(tmp_path: Path) -> None:
    """兜底：runner 逃逸异常不能留下永久 RUNNING，必须落 FAILED 并持久化."""

    class _CrashingStack:
        async def run(self, state: State) -> State:
            raise RuntimeError("boom escaped guard")

    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        app.state.service._build_stack = lambda mode, tid: _CrashingStack()  # type: ignore[method-assign]
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "g", "mode": "research"}
        )
        tid = created.json()["id"]
        assert (await client.post(f"/api/v1/tasks/{tid}/start")).status_code == 200

        async def _failed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.FAILED

        await _wait_for(_failed)
        state = app.state.states[tid]
        assert state.error is not None and "runner crashed" in state.error

        async def _persisted_failed() -> bool:
            row = await app.state.container.repository.load(tid)
            return row is not None and row.task.status is TaskStatus.FAILED

        await _wait_for(_persisted_failed)

        async def _failed_event() -> bool:
            history = app.state.bus.history(tid)
            return bool(history) and history[-1].type is EventType.TASK_FAILED

        await _wait_for(_failed_event)
        history = app.state.bus.history(tid)
        assert history[-1].type is EventType.TASK_FAILED
        assert "runner crashed" in history[-1].payload["error"]


# ---- 事件持久化 / 重启回放 / 服务层 parity ----


async def test_restart_recovers_full_event_counters_beyond_history_limit(
    tmp_path: Path,
) -> None:
    """C-H-002：事件侧统计按全量恢复；内存窗口仍只保留最近 history_limit 条."""
    settings = _settings(tmp_path, history_limit=5)
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    state = State(task=Task(title="t", goal="g"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    tid = state.task.id
    for seq in range(1, 26):
        await store.append(AgentEvent(task_id=tid, type=EventType.AGENT_STEP, seq=seq))
    await store.aclose()

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        stats = (await client.get("/api/v1/stats")).json()
        assert stats["events"] == 25
        assert len(app.state.bus.history(tid)) == 5
        assert app.state.bus.history(tid)[0].seq == 21


async def test_startup_loads_recent_events_only_and_aggregates_counters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AW3-04：启动按每任务近期窗口加载，累计计数来自数据库聚合查询."""
    settings = _settings(tmp_path, history_limit=3)
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    task_ids: list[str] = []
    for index in range(5):
        state = State(task=Task(title=f"t{index}", goal="g"))
        state.set_status(TaskStatus.RUNNING)
        await repo.save(state)
        task_ids.append(state.task.id)
        for seq in range(1, 11):
            await store.append(
                AgentEvent(
                    task_id=state.task.id,
                    type=EventType.AGENT_STEP,
                    agent="supervisor",
                    payload={"tokens": 2},
                    seq=seq,
                )
            )
    await store.aclose()
    await repo.aclose()

    loads: list[tuple[int | None, int]] = []
    original = EventStore.load_all

    async def spy_load_all(
        self: EventStore, limit_per_task: int | None = None
    ) -> dict[str, list[AgentEvent]]:
        result = await original(self, limit_per_task=limit_per_task)
        loads.append((limit_per_task, sum(len(items) for items in result.values())))
        return result

    monkeypatch.setattr(EventStore, "load_all", spy_load_all)
    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        assert loads == [(3, 15)]
        for tid in task_ids:
            history = app.state.bus.history(tid)
            assert [e.seq for e in history] == [8, 9, 10]
        stats = (await client.get("/api/v1/stats")).json()
        assert stats["events"] == 50
        totals = app.state.bus.totals()
        assert totals["steps"] == 50
        assert totals["tokens"] == 100
        assert app.state.bus.per_agent()["supervisor"]["steps"] == 50


async def test_event_table_unique_constraint_migration(tmp_path: Path) -> None:
    """AW3-05：新库/旧库迁移后 (task_id, seq) 唯一，重复序号插入被拒绝."""
    db_path = tmp_path / "legacy.db"
    legacy = MIGRATIONS[:4]  # 尚无唯一约束的旧库

    async def _write_legacy() -> None:
        async with aiosqlite.connect(db_path) as db:
            assert await apply_migrations(db) == len(legacy)
            await db.execute(
                "INSERT INTO events (task_id, seq, type, agent, payload_json, ts, run) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("t1", 1, "agent.step", None, "{}", "2026-01-01T00:00:00+00:00", 1),
            )
            await db.execute(
                "INSERT INTO events (task_id, seq, type, agent, payload_json, ts, run) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("t1", 1, "agent.step", None, "{}", "2026-01-01T00:00:00+00:00", 1),
            )
            await db.commit()

    original = MIGRATIONS
    try:
        import agent_workbench.memory.persistence as persistence_module  # noqa: PLC0415

        persistence_module.MIGRATIONS = legacy
        await _write_legacy()
        persistence_module.MIGRATIONS = original
        async with aiosqlite.connect(db_path) as db:
            assert await apply_migrations(db) == len(original)
            cursor = await db.execute("SELECT COUNT(*) FROM events WHERE task_id = 't1'")
            row = await cursor.fetchone()
            assert row is not None and row[0] == 1  # 迁移去重保留一行
    finally:
        import agent_workbench.memory.persistence as persistence_module  # noqa: PLC0415

        persistence_module.MIGRATIONS = original

    store = EventStore(db_path)
    with pytest.raises(sqlite3.IntegrityError):
        await store.append(AgentEvent(task_id="t1", type=EventType.AGENT_STEP, seq=1))
    await store.aclose()


async def test_startup_seq_uses_max_of_trace_and_database(tmp_path: Path) -> None:
    """AW3-05：启动序号取 trace.jsonl 与事件库的较大值，避免崩溃后的序号错位."""
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    state = State(task=Task(title="t", goal="g"))
    state.set_status(TaskStatus.INTERRUPTED)
    await repo.save(state)
    tid = state.task.id
    await store.append(AgentEvent(task_id=tid, type=EventType.AGENT_STARTED, seq=1))
    await store.aclose()
    await repo.aclose()
    trace_dir = settings.artifacts_dir / tid
    trace_dir.mkdir(parents=True)
    trace_lines = [
        AgentEvent(task_id=tid, type=EventType.AGENT_STEP, seq=seq).model_dump_json()
        for seq in range(1, 10)
    ]
    (trace_dir / "trace.jsonl").write_text(
        "\n".join(trace_lines) + "\n{partial", encoding="utf-8"
    )

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        event = await app.state.bus.publish(tid, EventType.AGENT_STEP)
        assert event is not None and event.seq == 10


async def test_startup_cleans_orphan_db_records_after_failed_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AW3-05：删除任务中途失败留下的孤儿事件/审批/checkpoint 在下次启动清理."""
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    store = EventStore(settings.state_db)
    checkpoint = CheckpointStore(settings.checkpoint_db)
    state = State(task=Task(title="t", goal="g"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    tid = state.task.id
    await store.append(AgentEvent(task_id=tid, type=EventType.AGENT_STARTED, seq=1))
    await checkpoint.save(state)
    ghost = ApprovalRequest(task_id="ghost-task", tool_call=ToolCall(name="builtin.write_report"))
    await repo.save_approval(ghost)
    await repo.aclose()
    await store.aclose()

    app1 = create_app(settings)
    async with app1.router.lifespan_context(app1):
        service = app1.state.service

        async def broken_delete_events(task_id: str) -> None:
            raise OSError("event delete failed")

        monkeypatch.setattr(service._c.event_store, "delete", broken_delete_events)
        with pytest.raises(OSError, match="event delete failed"):
            await service.delete(tid)
        # 任务行已删但事件/checkpoint 仍残留（模拟中途失败）
        assert await service._c.repository.load(tid) is None
        assert await service._c.event_store.load(tid) != []
        assert await service._c.checkpoint.latest(tid) is not None

    app2 = create_app(settings)
    async with app2.router.lifespan_context(app2):
        assert await app2.state.container.event_store.load(tid) == []
        assert await app2.state.container.checkpoint.latest(tid) is None
        assert await app2.state.container.repository.load_approvals() == []


async def test_concurrent_start_single_runner_same_process(tmp_path: Path) -> None:
    """C-H-001：同一进程内并发 start 只启动一个 runner，其余 409."""
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        results = await asyncio.gather(
            client.post(f"/api/v1/tasks/{tid}/start"),
            client.post(f"/api/v1/tasks/{tid}/start"),
        )
        assert sorted(response.status_code for response in results) == [200, 409]
        assert len(app.state.service.runners) == 1


async def test_events_persisted_alongside_trace(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _completed() -> bool:
            return app.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        await app.state.service.runners[tid]  # 终态事件全部发布后再排空 writer
        await app.state.container.bus.stop()
        await app.state.container.bus.start()

        history = app.state.bus.history(tid)
        # agent.stream 是瞬态 UI 信号：仅内存/SSE 广播，不落盘（AW-P2-003）；
        # 「事件全量持久化」不变量只约束审计事件，stream 序号允许在落盘侧缺席。
        audited = [e for e in history if e.type is not EventType.AGENT_STREAM]
        stored = await EventStore(settings.state_db).load(tid)
        assert [(e.seq, e.type) for e in stored] == [(e.seq, e.type) for e in audited]
        trace = (tmp_path / tid / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(trace) == len(audited)
        assert json.loads(trace[0])["seq"] == 1


async def test_sse_replay_after_restart_for_completed_task(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app1 = create_app(settings)
    async with app1.router.lifespan_context(app1), _client(app1) as client:
        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        tid = created.json()["id"]
        await client.post(f"/api/v1/tasks/{tid}/start")

        async def _completed() -> bool:
            return app1.state.states[tid].task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)

    app2 = create_app(settings)
    async with app2.router.lifespan_context(app2), _client(app2) as client:
        tasks = (await client.get("/api/v1/tasks")).json()
        assert tasks[0]["status"] == "completed"
        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", params={"after": 0}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        assert "event: task.completed" in body
        assert "event: tool.called" in body
        async with client.stream(
            "GET", f"/api/v1/tasks/{tid}/events", headers={"Last-Event-ID": "999"}
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        assert "task.completed" not in body
        stats = (await client.get("/api/v1/stats")).json()
        assert stats["events"] > 0
        assert stats["completed"] == 1


async def test_shutdown_waits_for_done_callback_finalizer(tmp_path: Path) -> None:
    """Shutdown must observe finalizers registered by runner done callbacks."""
    container = AppContainer(_settings(tmp_path))
    await container.startup()
    service = container.service
    finalizer_started = asyncio.Event()
    release_finalizer = asyncio.Event()

    async def gated_finalize(task_id: str) -> None:
        finalizer_started.set()
        await release_finalizer.wait()

    service._finalize = gated_finalize
    task = await service.create("t", "shutdown race", "run")
    await service.start(task.id)
    shutdown = asyncio.create_task(service.aclose())
    try:
        async with asyncio.timeout(2):
            await finalizer_started.wait()
        assert not shutdown.done()
    finally:
        release_finalizer.set()
        await shutdown
        await container.shutdown()
    assert not service._finalizers


async def test_service_layer_usable_without_http(tmp_path: Path) -> None:
    container = AppContainer(_settings(tmp_path))
    await container.startup()
    service = container.service
    try:
        task = await service.create("t", "跑通循环", "run")
        assert (await service.list_tasks())[0].id == task.id
        await service.start(task.id)

        async def _completed() -> bool:
            return service.get(task.id).task.status is TaskStatus.COMPLETED

        await _wait_for(_completed)
        assert service.report(task.id)
        stats = service.stats()
        assert stats["completed"] == 1
        assert stats["tool_calls"] >= 1
        assert "aw_tasks 1" in service.metrics()

        async def _persisted() -> bool:
            saved = await container.repository.load(task.id)
            return saved is not None and saved.task.status is TaskStatus.COMPLETED

        await _wait_for(_persisted)  # 终态落盘由 runner 收尾协程异步完成
        persisted = await container.repository.load(task.id)
        assert persisted is not None
        assert persisted.task.status is TaskStatus.COMPLETED
    finally:
        await container.shutdown()


async def test_restarted_interrupted_approval_is_rejected_and_cleaned(tmp_path: Path) -> None:
    """AW-07：重启后批准已中断任务的遗留审批 → 409 明确冲突，残留记录清理."""
    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    state = State(task=Task(title="t", goal="g", mode="run"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    request = ApprovalRequest(task_id=state.task.id, tool_call=ToolCall(name="sandbox.run_python"))
    await repo.save_approval(request)

    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app) as client:
        tasks = (await client.get("/api/v1/tasks")).json()
        assert tasks[0]["status"] == "interrupted"
        assert await repo.load_approvals() == []
        resp = await client.post(
            f"/api/v1/tasks/{state.task.id}/approve",
            json={"approvalId": request.id, "decision": "approve"},
        )
        assert resp.status_code == 409
        assert "resume" in resp.json()["detail"]
        assert await repo.load_approvals() == []
        assert app.state.gate.pending_requests(state.task.id) == []


async def test_large_serialization_and_file_io_run_off_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AW3-22：任务/checkpoint 大对象序列化放到线程，期间事件循环仍可推进."""
    import threading  # noqa: PLC0415

    from agent_workbench.memory import checkpoint as checkpoint_module  # noqa: PLC0415
    from agent_workbench.memory import persistence as persistence_module  # noqa: PLC0415

    repo = TaskRepository(tmp_path / "state.db")
    checkpoint = CheckpointStore(tmp_path / "ck.db")
    state = State(task=Task(title="t", goal="g"))
    state.final_output = "x" * 200_000

    started = threading.Event()
    release = threading.Event()
    original_row = persistence_module._serialize_task_row

    def slow_row(value: State) -> tuple[Any, ...]:
        started.set()
        release.wait(2)
        return original_row(value)

    monkeypatch.setattr(persistence_module, "_serialize_task_row", slow_row)
    save_task = asyncio.create_task(repo.save(state))
    try:
        async with asyncio.timeout(2):
            while not started.is_set():  # noqa: ASYNC110 -- wait for worker thread
                await asyncio.sleep(0.01)
            # 序列化线程被阻塞期间，事件循环仍能调度定时任务（未被同步调用卡住）
            ticks = 0

            async def ticker() -> None:
                nonlocal ticks
                for _ in range(3):
                    await asyncio.sleep(0.01)
                    ticks += 1

            await ticker()
            assert ticks == 3
    finally:
        release.set()
        await save_task
    assert await repo.load(state.task.id) is not None
    await repo.aclose()

    # checkpoint 序列化同样在线程执行
    started.clear()
    release.clear()
    original_ckpt = checkpoint_module._serialize_checkpoint

    def slow_checkpoint(value: State) -> str:
        started.set()
        release.wait(2)
        return original_ckpt(value)

    monkeypatch.setattr(checkpoint_module, "_serialize_checkpoint", slow_checkpoint)
    ckpt_task = asyncio.create_task(checkpoint.save(state))
    try:
        async with asyncio.timeout(2):
            while not started.is_set():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.03)
            assert not ckpt_task.done()
    finally:
        release.set()
        await ckpt_task
    assert await checkpoint.latest(state.task.id) is not None
