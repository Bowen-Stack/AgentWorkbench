"""TaskRepository + EventStore（FUNC-04）：SQLite WAL + schema 版本管理.

- tasks 表是任务清单与 resume 的权威来源（plan / results / review / agent_stats）；
- events 表由 MessageBus 的唯一 writer 协程串行追加（单写者约定不变）；
- schema_version 记录已应用的迁移序号，启动时按序补齐，拒绝更新的库。
trace.jsonl 审计轨迹保持不变，EventStore 是附加的事件存储。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import aiosqlite
from pydantic import TypeAdapter

from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    AgentEvent,
    AgentStats,
    EventType,
    Plan,
    Result,
    ReviewRecord,
    Task,
    TaskStatus,
    utcnow,
)
from agent_workbench.core.state import State
from agent_workbench.security.redact import redact_storage_payload

# 每个元素是一次不可变迁移（v1、v2……）；只允许追加，不允许改写历史迁移。
MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        goal TEXT NOT NULL,
        mode TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        final_output TEXT,
        error TEXT,
        plan_json TEXT,
        results_json TEXT,
        review_json TEXT,
        agent_stats_json TEXT
    );
    CREATE TABLE events (
        task_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        type TEXT NOT NULL,
        agent TEXT,
        payload_json TEXT NOT NULL,
        ts TEXT NOT NULL
    );
    CREATE INDEX idx_events_task_seq ON events (task_id, seq);
    """,
)

_RESULTS_ADAPTER: TypeAdapter[list[Result]] = TypeAdapter(list[Result])
_STATS_ADAPTER: TypeAdapter[dict[str, AgentStats]] = TypeAdapter(dict[str, AgentStats])

_TASK_SELECT = (
    "SELECT id, title, goal, mode, status, created_at, updated_at, final_output, "
    "error, plan_json, results_json, review_json, agent_stats_json FROM tasks"
)


async def apply_migrations(db: aiosqlite.Connection) -> int:
    """把库升级到最新 schema；返回当前版本。新于代码支持的版本直接拒绝."""
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA busy_timeout=5000")
    await db.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL)"
    )
    cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
    row = await cursor.fetchone()
    current = row[0] if row else 0
    target = len(MIGRATIONS)
    if current > target:
        raise RuntimeError(
            f"database schema version {current} is newer than supported version {target}"
        )
    for version in range(current + 1, target + 1):
        await db.executescript(MIGRATIONS[version - 1])
        await db.execute(
            "INSERT OR REPLACE INTO schema_version (id, version) VALUES (1, ?)", (version,)
        )
    await db.commit()
    return target


class _Store:
    """共用连接入口：每次操作独立连接，WAL + busy_timeout 允许多协程交错写."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await apply_migrations(db)
            yield db

    async def writable(self) -> bool:
        """OBS-03：就绪探针——取写锁后立即回滚，不改数据也不改 schema."""
        try:
            async with self._connect() as db:
                await db.execute("BEGIN IMMEDIATE")
                await db.execute("ROLLBACK")
        except Exception:  # noqa: BLE001 -- 探针：任何失败都视为不可写
            return False
        return True


class TaskRepository(_Store):
    """任务表：创建 / 启动 / 子任务完成 / 终态时写入，重启后加载并标记 interrupted."""

    async def save(self, state: State) -> None:
        task = state.task
        # SEC-13：final_output/plan/results/review 可能含模型复述的密钥，落盘前脱敏
        # （与事件落盘同口径 redact_storage_payload，不截断）。
        final_output = redact_storage_payload(state.final_output)
        error = redact_storage_payload(state.error)
        plan_json = (
            redact_storage_payload(state.plan.model_dump(mode="json"))
            if state.plan is not None
            else None
        )
        results_json = redact_storage_payload([r.model_dump(mode="json") for r in state.results])
        review_json = (
            redact_storage_payload(state.review.model_dump(mode="json"))
            if state.review is not None
            else None
        )
        async with self._connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO tasks (id, title, goal, mode, status, created_at, "
                "updated_at, final_output, error, plan_json, results_json, review_json, "
                "agent_stats_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task.id,
                    task.title,
                    task.goal,
                    task.mode,
                    task.status.value,
                    task.created_at.isoformat(),
                    task.updated_at.isoformat(),
                    final_output,
                    error,
                    json.dumps(plan_json) if plan_json is not None else None,
                    json.dumps(results_json) if results_json else None,
                    json.dumps(review_json) if review_json is not None else None,
                    _STATS_ADAPTER.dump_json(state.agent_stats).decode(),
                ),
            )
            await db.commit()

    async def load(self, task_id: str) -> State | None:
        async with self._connect() as db:
            cursor = await db.execute(_TASK_SELECT + " WHERE id = ?", (task_id,))
            row = await cursor.fetchone()
        return _state_from_row(row) if row else None

    async def load_all(self) -> list[State]:
        async with self._connect() as db:
            cursor = await db.execute(_TASK_SELECT + " ORDER BY created_at")
            rows = await cursor.fetchall()
        return [_state_from_row(row) for row in rows]

    async def mark_interrupted(self) -> list[str]:
        """启动时把未到终态的任务标记为 interrupted，返回受影响的任务 id."""
        placeholders = ", ".join("?" for _ in TERMINAL_TASK_STATUSES)
        terminal = [status.value for status in TERMINAL_TASK_STATUSES]
        async with self._connect() as db:
            cursor = await db.execute(
                f"SELECT id FROM tasks WHERE status NOT IN ({placeholders})",  # noqa: S608
                terminal,
            )
            ids = [row[0] for row in await cursor.fetchall()]
            if ids:
                await db.execute(
                    f"UPDATE tasks SET status = ?, updated_at = ? "  # noqa: S608
                    f"WHERE status NOT IN ({placeholders})",
                    [TaskStatus.INTERRUPTED.value, utcnow().isoformat(), *terminal],
                )
                await db.commit()
        return ids

    async def delete(self, task_id: str) -> None:
        """REL-03：删除任务行（调用方负责校验任务已到终态）."""
        async with self._connect() as db:
            await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            await db.commit()


def _state_from_row(row: sqlite3.Row) -> State:
    task = Task(
        id=row[0],
        title=row[1],
        goal=row[2],
        mode=row[3],
        status=TaskStatus(row[4]),
        created_at=datetime.fromisoformat(row[5]),
        updated_at=datetime.fromisoformat(row[6]),
    )
    stats = _STATS_ADAPTER.validate_json(row[12]) if row[12] else {}
    return State(
        task=task,
        final_output=row[7],
        error=row[8],
        plan=Plan.model_validate_json(row[9]) if row[9] else None,
        results=_RESULTS_ADAPTER.validate_json(row[10]) if row[10] else [],
        review=ReviewRecord.model_validate_json(row[11]) if row[11] else None,
        agent_stats=stats,
        steps=sum(s.steps for s in stats.values()),
        tokens_used=sum(s.tokens for s in stats.values()),
    )


class EventStore(_Store):
    """事件表：由 MessageBus writer 串行追加；启动时整体加载回总线做 SSE 回放."""

    async def append(self, event: AgentEvent) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO events (task_id, seq, type, agent, payload_json, ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event.task_id,
                    event.seq,
                    event.type.value,
                    event.agent,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.ts.isoformat(),
                ),
            )
            await db.commit()

    async def load(self, task_id: str) -> list[AgentEvent]:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, seq, type, agent, payload_json, ts FROM events "
                "WHERE task_id = ? ORDER BY seq",
                (task_id,),
            )
            rows = await cursor.fetchall()
        return [_event_from_row(row) for row in rows]

    async def load_after(self, task_id: str, seq: int) -> list[AgentEvent]:
        """REL-03：SSE 回放超出内存保留窗口时，按 (task_id, seq) 索引读全量事件."""
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, seq, type, agent, payload_json, ts FROM events "
                "WHERE task_id = ? AND seq > ? ORDER BY seq",
                (task_id, seq),
            )
            rows = await cursor.fetchall()
        return [_event_from_row(row) for row in rows]

    async def load_all(self) -> dict[str, list[AgentEvent]]:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, seq, type, agent, payload_json, ts FROM events "
                "ORDER BY task_id, seq"
            )
            rows = await cursor.fetchall()
        grouped: dict[str, list[AgentEvent]] = {}
        for row in rows:
            grouped.setdefault(row[0], []).append(_event_from_row(row))
        return grouped

    async def delete(self, task_id: str) -> None:
        """REL-03：删除任务的全部事件行."""
        async with self._connect() as db:
            await db.execute("DELETE FROM events WHERE task_id = ?", (task_id,))
            await db.commit()


def _event_from_row(row: sqlite3.Row) -> AgentEvent:
    return AgentEvent(
        task_id=row[0],
        seq=row[1],
        type=EventType(row[2]),
        agent=row[3],
        payload=json.loads(row[4]),
        ts=datetime.fromisoformat(row[5]),
    )
