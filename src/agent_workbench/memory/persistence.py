"""TaskRepository + EventStore：SQLite WAL + schema 版本管理.

- tasks 表是任务清单与 resume 的权威来源（plan / results / review / agent_stats）；
- events 表由 MessageBus 的唯一 writer 协程串行追加（单写者约定不变）；
- schema_version 记录已应用的迁移序号，启动时按序补齐，拒绝更新的库。
trace.jsonl 审计轨迹保持不变，EventStore 是附加的事件存储。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite
from pydantic import TypeAdapter

from agent_workbench.core.bus import COUNTER_KEYS
from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    AgentEvent,
    AgentStats,
    ApprovalRequest,
    EventType,
    Plan,
    QualityStatus,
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
    # v2（双轴状态）：新增质量轴列，并显式回填历史数据口径。
    # 规则（改动清单）：
    # - 旧 COMPLETED 且报告带 "REVIEW NOT PASSED" → quality=failed（明确失败）
    #   - 其余旧 COMPLETED → quality=not_evaluated（不可比较，不计入 task_success；
    #     历史评审结论未被双轴记录，不能冒充 passed）
    #   - 非 COMPLETED 终态保持 not_evaluated
    # 这是一次性回填，不改写已应用的历史迁移。
    """
    ALTER TABLE tasks ADD COLUMN quality_status TEXT NOT NULL DEFAULT 'not_evaluated';
    UPDATE tasks SET quality_status = 'failed'
      WHERE status = 'completed' AND final_output LIKE '%REVIEW NOT PASSED%';
    """,
    # v3：高风险工具审批的 pending 请求；决策后删除，崩溃重启由 ApprovalGate 恢复。
    """
    CREATE TABLE approvals (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        request_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_approvals_task ON approvals (task_id);
    """,
    # v4：运行编号（事件与任务）与失败可重试标记。
    # 旧事件/旧任务没有该字段时按第 1 次运行、不可重试处理（显式默认值回填）。
    """
    ALTER TABLE events ADD COLUMN run INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE tasks ADD COLUMN run INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE tasks ADD COLUMN error_retryable INTEGER NOT NULL DEFAULT 0;
    """,
    # v5：事件 (task_id, seq) 唯一约束；迁移前先清理历史重复行（保留最早写入）。
    """
    DELETE FROM events WHERE rowid NOT IN (
        SELECT MIN(rowid) FROM events GROUP BY task_id, seq
    );
    CREATE UNIQUE INDEX idx_events_task_seq_unique ON events (task_id, seq);
    """,
)
_RESULTS_ADAPTER: TypeAdapter[list[Result]] = TypeAdapter(list[Result])
_STATS_ADAPTER: TypeAdapter[dict[str, AgentStats]] = TypeAdapter(dict[str, AgentStats])

_TASK_SELECT = (
    "SELECT id, title, goal, mode, status, quality_status, created_at, updated_at, "
    "final_output, error, plan_json, results_json, review_json, agent_stats_json, "
    "run, error_retryable FROM tasks"
)


async def apply_migrations(db: aiosqlite.Connection) -> int:
    """把库升级到最新 schema；返回当前版本。新于代码支持的版本直接拒绝."""
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA busy_timeout=5000")
    await db.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL)"
    )
    await db.commit()
    cursor = await db.execute("SELECT version FROM schema_version WHERE id = 1")
    row = await cursor.fetchone()
    current = row[0] if row else 0
    target = len(MIGRATIONS)
    if current > target:
        raise RuntimeError(
            f"database schema version {current} is newer than supported version {target}"
        )
    # executescript 会先隐式提交，无法把 DDL 与版本更新放进同一事务；
    # 改用 sqlite3.complete_statement 逐条 execute。整个升级（所有待应用版本）
    # 共用一个事务：中途失败全部回滚，库停留在旧版本，重启后可完整重试。
    if current < target:
        await db.execute("BEGIN IMMEDIATE")
        try:
            for version in range(current + 1, target + 1):
                for statement in _migration_statements(MIGRATIONS[version - 1]):
                    await db.execute(statement)
                await db.execute(
                    "INSERT OR REPLACE INTO schema_version (id, version) VALUES (1, ?)",
                    (version,),
                )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return target


def _migration_statements(script: str) -> list[str]:
    """按 SQLite 完整语句边界拆分迁移，兼容字符串字面量中的分号与同行多语句.

    只在出现分号时用 sqlite3.complete_statement 判定边界（它按词法识别字符串
    字面量，字面量内的分号不会误切）；按行拆分无法处理同一行的多条语句。
    """
    statements: list[str] = []
    buffered = ""
    for char in script:
        buffered += char
        if char == ";" and sqlite3.complete_statement(buffered):
            statements.append(buffered)
            buffered = ""
    if buffered.strip():
        statements.append(buffered)
    return statements


class _Store:
    """共用连接入口：每次操作独立连接，WAL + busy_timeout 允许多协程交错写."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        # M2：长连接复用——首次写操作时打开并跑一次迁移，之后复用，避免每条
        # 事件都 mkdir + 建连 + PRAGMA + 版本查询。写路径由唯一 writer 协程
        # 串行调用，仍加 asyncio.Lock 兜底并发安全。
        self._write_conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await apply_migrations(db)
            yield db

    async def _write_connection(self) -> aiosqlite.Connection:
        """M2：惰性打开并缓存写连接（首次跑一次迁移，之后复用）."""
        if self._write_conn is None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self._db_path)
            await apply_migrations(conn)
            self._write_conn = conn
        return self._write_conn

    async def _write(self, sql: str, params: tuple[Any, ...]) -> None:
        """M2：串行化的写路径——复用长连接，单次提交."""
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute(sql, params)
            await conn.commit()

    async def aclose(self) -> None:
        """M2：关闭缓存写连接（AppContainer.shutdown 调用）."""
        if self._write_conn is not None:
            await self._write_conn.close()
            self._write_conn = None

    async def writable(self) -> bool:
        """就绪探针——取写锁后立即回滚，不改数据也不改 schema."""
        try:
            async with self._connect() as db:
                await db.execute("BEGIN IMMEDIATE")
                await db.execute("ROLLBACK")
        except Exception:  # noqa: BLE001 -- 探针：任何失败都视为不可写
            return False
        return True


def _serialize_task_row(state: State) -> tuple[Any, ...]:
    """脱敏 + JSON 序列化任务行（在线程中执行，避免大对象阻塞事件循环）."""
    task = state.task
    # final_output/plan/results/review 可能含模型复述的密钥，落盘前脱敏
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
    return (
        task.id,
        task.title,
        task.goal,
        task.mode,
        task.status.value,
        task.quality_status.value,
        task.created_at.isoformat(),
        task.updated_at.isoformat(),
        final_output,
        error,
        json.dumps(plan_json) if plan_json is not None else None,
        json.dumps(results_json) if results_json else None,
        json.dumps(review_json) if review_json is not None else None,
        _STATS_ADAPTER.dump_json(state.agent_stats).decode(),
        task.run,
        int(task.error_retryable),
    )


def _events_from_rows(rows: Iterable[sqlite3.Row]) -> list[AgentEvent]:
    return [_event_from_row(row) for row in rows]


def _states_from_rows(rows: Iterable[sqlite3.Row]) -> list[State]:
    return [_state_from_row(row) for row in rows]


def _group_events(rows: Iterable[sqlite3.Row]) -> dict[str, list[AgentEvent]]:
    grouped: dict[str, list[AgentEvent]] = {}
    for row in rows:
        grouped.setdefault(row[0], []).append(_event_from_row(row))
    return grouped


class TaskRepository(_Store):
    """任务表：创建 / 启动 / 子任务完成 / 终态时写入，重启后加载并标记 interrupted."""

    async def save(self, state: State) -> None:
        row = await asyncio.to_thread(_serialize_task_row, state)
        async with self._connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO tasks (id, title, goal, mode, status, quality_status, "
                "created_at, updated_at, final_output, error, plan_json, results_json, "
                "review_json, agent_stats_json, run, error_retryable) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            )
            await db.commit()

    async def load(self, task_id: str) -> State | None:
        async with self._connect() as db:
            cursor = await db.execute(_TASK_SELECT + " WHERE id = ?", (task_id,))
            row = await cursor.fetchone()
        if row is None:
            return None
        return await asyncio.to_thread(_state_from_row, row)

    async def load_all(self) -> list[State]:
        async with self._connect() as db:
            cursor = await db.execute(_TASK_SELECT + " ORDER BY created_at")
            rows = await cursor.fetchall()
        return await asyncio.to_thread(_states_from_rows, rows)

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

    async def save_approval(self, request: ApprovalRequest) -> None:
        request_json = await asyncio.to_thread(
            lambda: json.dumps(redact_storage_payload(request.model_dump(mode="json")))
        )
        await self._write(
            "INSERT OR REPLACE INTO approvals (id, task_id, request_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (request.id, request.task_id, request_json, request.created_at.isoformat()),
        )

    async def delete_approval(self, approval_id: str) -> None:
        await self._write("DELETE FROM approvals WHERE id = ?", (approval_id,))

    async def delete_approvals_for_task(self, task_id: str) -> None:
        await self._write("DELETE FROM approvals WHERE task_id = ?", (task_id,))

    async def load_approvals(self) -> list[ApprovalRequest]:
        async with self._connect() as db:
            cursor = await db.execute("SELECT request_json FROM approvals ORDER BY created_at")
            rows = await cursor.fetchall()
        return [ApprovalRequest.model_validate_json(row[0]) for row in rows]

    async def delete(self, task_id: str) -> None:
        """删除任务行（调用方负责校验任务已到终态）."""
        async with self._connect() as db:
            await db.execute("DELETE FROM approvals WHERE task_id = ?", (task_id,))
            await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            await db.commit()

    async def delete_orphan_approvals(self) -> int:
        """启动清理：删除任务表中已不存在的任务审批残留行，返回删除条数."""
        async with self._write_lock:
            conn = await self._write_connection()
            cursor = await conn.execute(
                "DELETE FROM approvals WHERE task_id NOT IN (SELECT id FROM tasks)"
            )
            await conn.commit()
            return cursor.rowcount


def _state_from_row(row: sqlite3.Row) -> State:
    task = Task(
        id=row[0],
        title=row[1],
        goal=row[2],
        mode=row[3],
        status=TaskStatus(row[4]),
        quality_status=QualityStatus(row[5]),
        created_at=datetime.fromisoformat(row[6]),
        updated_at=datetime.fromisoformat(row[7]),
        run=row[14],
        error_retryable=bool(row[15]),
    )
    stats = _STATS_ADAPTER.validate_json(row[13]) if row[13] else {}
    return State(
        task=task,
        final_output=row[8],
        error=row[9],
        plan=Plan.model_validate_json(row[10]) if row[10] else None,
        results=_RESULTS_ADAPTER.validate_json(row[11]) if row[11] else [],
        review=ReviewRecord.model_validate_json(row[12]) if row[12] else None,
        agent_stats=stats,
        steps=sum(s.steps for s in stats.values()),
        tokens_used=sum(s.tokens for s in stats.values()),
    )


def _serialize_events(events: list[AgentEvent]) -> list[tuple[Any, ...]]:
    return [
        (
            event.task_id,
            event.seq,
            event.type.value,
            event.agent,
            json.dumps(event.payload, ensure_ascii=False),
            event.ts.isoformat(),
            event.run,
        )
        for event in events
    ]


class EventStore(_Store):
    """事件表：由 MessageBus writer 串行追加；启动时整体加载回总线做 SSE 回放."""

    async def append(self, event: AgentEvent) -> None:
        # M2：复用长连接 + 串行锁，避免每条事件新建连接/跑迁移
        payload_json = await asyncio.to_thread(json.dumps, event.payload, ensure_ascii=False)
        await self._write(
            "INSERT INTO events (task_id, seq, type, agent, payload_json, ts, run) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                event.task_id,
                event.seq,
                event.type.value,
                event.agent,
                payload_json,
                event.ts.isoformat(),
                event.run,
            ),
        )

    async def append_many(self, events: list[AgentEvent]) -> None:
        """M2：批量落库——单次连接 + executemany + 单次提交，降低每条事件的 I/O 放大."""
        if not events:
            return
        rows = await asyncio.to_thread(_serialize_events, events)
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.executemany(
                "INSERT INTO events (task_id, seq, type, agent, payload_json, ts, run) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            await conn.commit()

    async def load(self, task_id: str) -> list[AgentEvent]:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, seq, type, agent, payload_json, ts, run FROM events "
                "WHERE task_id = ? ORDER BY seq",
                (task_id,),
            )
            rows = await cursor.fetchall()
        return await asyncio.to_thread(_events_from_rows, rows)

    async def load_after(self, task_id: str, seq: int) -> list[AgentEvent]:
        """SSE 回放超出内存保留窗口时，按 (task_id, seq) 索引读全量事件."""
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, seq, type, agent, payload_json, ts, run FROM events "
                "WHERE task_id = ? AND seq > ? ORDER BY seq",
                (task_id, seq),
            )
            rows = await cursor.fetchall()
        return await asyncio.to_thread(_events_from_rows, rows)

    async def load_all(self, limit_per_task: int | None = None) -> dict[str, list[AgentEvent]]:
        """加载全部任务的事件；limit_per_task 给定则每任务只取最近 N 条.

        H3：启动时全量加载会随累积量线性变慢。总线内存历史只保留最近
        history_limit 条（load_history 内部截断），故此处按需只取每任务
        最近 N 条即可，seq 续接取的是这批里的最大 seq（即全局最大）。
        """
        query = (
            "SELECT task_id, seq, type, agent, payload_json, ts, run "
            "FROM events ORDER BY task_id, seq"
        )
        params: tuple[Any, ...] = ()
        if limit_per_task is not None:
            # 每任务最近 N 条：窗口函数按 task 分区取 seq 最大的 N 条
            query = (
                "SELECT task_id, seq, type, agent, payload_json, ts, run FROM ("
                "  SELECT *, ROW_NUMBER() OVER ("
                "    PARTITION BY task_id ORDER BY seq DESC"
                "  ) AS rn FROM events"
                ") WHERE rn <= ? ORDER BY task_id, seq"
            )
            params = (limit_per_task,)
        async with self._connect() as db:
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()
        return await asyncio.to_thread(_group_events, rows)

    async def delete(self, task_id: str) -> None:
        """删除任务的全部事件行."""
        async with self._connect() as db:
            await db.execute("DELETE FROM events WHERE task_id = ?", (task_id,))
            await db.commit()

    async def delete_orphans(self, known_task_ids: set[str]) -> list[str]:
        """启动清理：删除任务表中已不存在任务的事件行，返回被清理的任务 id."""
        async with self._connect() as db:
            cursor = await db.execute("SELECT DISTINCT task_id FROM events")
            ids = [row[0] for row in await cursor.fetchall()]
            orphans = [task_id for task_id in ids if task_id not in known_task_ids]
            if orphans:
                await db.executemany(
                    "DELETE FROM events WHERE task_id = ?", [(task_id,) for task_id in orphans]
                )
                await db.commit()
        return orphans

    async def aggregate_counters(
        self,
    ) -> tuple[
        dict[str, dict[str, int]],
        dict[str, int],
        dict[str, dict[str, dict[str, int]]],
    ]:
        """数据库聚合查询得到每任务/全局事件计数与按 agent 统计（启动不读全量事件）."""
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT task_id, COUNT(*), "
                "SUM(CASE WHEN type = 'tool.called' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'injection.blocked' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'egress.blocked' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'approval.required' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'agent.step' THEN 1 ELSE 0 END), "
                "COALESCE(SUM(CASE WHEN type = 'agent.step' THEN "
                "CASE WHEN json_type(payload_json, '$.tokens') = 'integer' "
                "THEN json_extract(payload_json, '$.tokens') ELSE 0 END ELSE 0 END), 0), "
                "COALESCE(SUM(CASE WHEN type = 'budget.exceeded' THEN 1 ELSE 0 END), 0), "
                "COALESCE(SUM(CASE WHEN type = 'approval.timeout' THEN 1 ELSE 0 END), 0) "
                "FROM events GROUP BY task_id"
            )
            rows = await cursor.fetchall()
            cursor = await db.execute(
                "SELECT task_id, agent, "
                "SUM(CASE WHEN type = 'agent.step' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'tool.called' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN type = 'agent.completed' THEN 1 ELSE 0 END) "
                "FROM events WHERE agent IS NOT NULL GROUP BY task_id, agent"
            )
            agent_rows = await cursor.fetchall()
        per_task: dict[str, dict[str, int]] = {}
        totals = dict.fromkeys(COUNTER_KEYS, 0)
        for row in rows:
            values = [int(value or 0) for value in row[1:]]
            counters = dict(zip(COUNTER_KEYS, values, strict=True))
            per_task[row[0]] = counters
            for key, value in counters.items():
                totals[key] += value
        per_agent: dict[str, dict[str, dict[str, int]]] = {}
        for task_id, agent, steps, tools, done in agent_rows:
            per_agent.setdefault(task_id, {})[agent] = {
                "steps": int(steps or 0),
                "tools": int(tools or 0),
                "done": int(done or 0),
            }
        return per_task, totals, per_agent


def _event_from_row(row: sqlite3.Row) -> AgentEvent:
    return AgentEvent(
        task_id=row[0],
        seq=row[1],
        type=EventType(row[2]),
        agent=row[3],
        payload=json.loads(row[4]),
        ts=datetime.fromisoformat(row[5]),
        run=row[6],
    )
