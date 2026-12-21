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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite
from pydantic import TypeAdapter

from agent_workbench.core.bus import COUNTER_KEYS
from agent_workbench.core.models import (
    DEFAULT_OWNER_ID,
    TERMINAL_TASK_STATUSES,
    AgentContent,
    AgentEvent,
    AgentSnapshot,
    AgentStats,
    AgentVersion,
    AgentVersionStatus,
    ApprovalRequest,
    EventType,
    Plan,
    QualityStatus,
    Result,
    ReviewRecord,
    Task,
    TaskStatus,
    WorkRole,
    new_id,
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
    # v6：用户自定义 Agent 定义/版本 + 任务内冻结的 Agent 版本快照。
    # 旧任务两列为 NULL，读取时回退为「未指定自定义 Agent」（向后兼容）。
    """
    CREATE TABLE agent_definitions (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        icon TEXT NOT NULL DEFAULT 'bot',
        category TEXT NOT NULL DEFAULT 'general',
        source_preset_id TEXT,
        published_version_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE agent_versions (
        id TEXT PRIMARY KEY,
        agent_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL,
        content_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        published_at TEXT,
        UNIQUE (agent_id, version)
    );
    CREATE INDEX idx_agent_versions_agent ON agent_versions (agent_id, version DESC);
    ALTER TABLE tasks ADD COLUMN agent_json TEXT;
    ALTER TABLE tasks ADD COLUMN role_agents_json TEXT;
    """,
    # v7：用户体系与数据归属。users/sessions 表用于登录会话；tasks 与
    # agent_definitions 新增 owner_id 归属列，历史数据统一归默认用户 default。
    # 事件/审批/沙箱产物随任务归属（经 task_id 关联），长期记忆已有 user_id 列。
    """
    CREATE TABLE users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        email TEXT,
        password_hash TEXT NOT NULL,
        is_admin INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX idx_users_email ON users (email) WHERE email IS NOT NULL;
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT
    );
    CREATE INDEX idx_sessions_user ON sessions (user_id);
    CREATE INDEX idx_sessions_expires ON sessions (expires_at);
    INSERT OR IGNORE INTO users
        (id, username, email, password_hash, is_admin, is_active, created_at, updated_at)
    VALUES
        ('default', 'default', NULL, '!', 0, 1,
         '1970-01-01T00:00:00+00:00', '1970-01-01T00:00:00+00:00');
    ALTER TABLE tasks ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'default';
    CREATE INDEX idx_tasks_owner ON tasks (owner_id);
    ALTER TABLE agent_definitions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'default';
    CREATE INDEX idx_agent_definitions_owner ON agent_definitions (owner_id);
    """,
)
_RESULTS_ADAPTER: TypeAdapter[list[Result]] = TypeAdapter(list[Result])
_STATS_ADAPTER: TypeAdapter[dict[str, AgentStats]] = TypeAdapter(dict[str, AgentStats])
_ROLE_AGENTS_ADAPTER: TypeAdapter[dict[WorkRole, AgentSnapshot]] = TypeAdapter(
    dict[WorkRole, AgentSnapshot]
)

_TASK_SELECT = (
    "SELECT id, title, goal, mode, status, quality_status, created_at, updated_at, "
    "final_output, error, plan_json, results_json, review_json, agent_stats_json, "
    "run, error_retryable, agent_json, role_agents_json, owner_id FROM tasks"
)


# 单实例进程内缓存「已迁移」的库版本。此前每个连接（含每个认证请求）都执行
# PRAGMA journal_mode + CREATE TABLE + 版本查询 + commit，带用户体系后每次请求都触发
# 一次 SQLite 写事务。首次迁移后跳过这些重复工作，只保留每连接的 busy_timeout。
_migrated_versions: dict[str, int] = {}


async def apply_migrations(db: aiosqlite.Connection, *, cache_key: str | None = None) -> int:
    """把库升级到最新 schema；返回当前版本。新于代码支持的版本直接拒绝.

    单实例下传入 cache_key 后，首次迁移成功即缓存版本，后续连接跳过迁移（WAL 一旦
    设置即持久化，busy_timeout 每连接仍设置）。
    """
    if cache_key is not None and cache_key in _migrated_versions:
        await db.execute("PRAGMA busy_timeout=5000")
        return _migrated_versions[cache_key]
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
    if cache_key is not None:
        _migrated_versions[cache_key] = target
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
        task.agent.model_dump_json() if task.agent is not None else None,
        (_ROLE_AGENTS_ADAPTER.dump_json(task.role_agents).decode() if task.role_agents else None),
        task.owner_id,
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
                "review_json, agent_stats_json, run, error_retryable, agent_json, "
                "role_agents_json, owner_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


@dataclass(frozen=True)
class AgentDefinitionRow:
    id: str
    name: str
    description: str
    icon: str
    category: str
    source_preset_id: str | None
    published_version_id: str | None
    created_at: datetime
    updated_at: datetime
    owner_id: str = DEFAULT_OWNER_ID


_AGENT_SELECT = (
    "SELECT id, name, description, icon, category, source_preset_id, published_version_id, "
    "created_at, updated_at, owner_id FROM agent_definitions"
)
_VERSION_SELECT = (
    "SELECT id, agent_id, version, status, content_json, created_at, published_at "
    "FROM agent_versions"
)


def _definition_from_row(row: sqlite3.Row) -> AgentDefinitionRow:
    return AgentDefinitionRow(
        id=row[0],
        name=row[1],
        description=row[2],
        icon=row[3],
        category=row[4],
        source_preset_id=row[5],
        published_version_id=row[6],
        created_at=datetime.fromisoformat(row[7]),
        updated_at=datetime.fromisoformat(row[8]),
        owner_id=row[9],
    )


def _version_from_row(row: sqlite3.Row) -> AgentVersion:
    return AgentVersion(
        id=row[0],
        agent_id=row[1],
        version=row[2],
        status=AgentVersionStatus(row[3]),
        content=AgentContent.model_validate_json(row[4]),
        created_at=datetime.fromisoformat(row[5]),
        published_at=datetime.fromisoformat(row[6]) if row[6] else None,
    )


class AgentRepository(_Store):
    """Agent 定义与不可变版本快照的持久化（定义元数据 + 版本表）."""

    async def create(
        self,
        agent_id: str,
        content: AgentContent,
        *,
        source_preset_id: str | None = None,
        owner_id: str = DEFAULT_OWNER_ID,
    ) -> AgentVersion:
        now = utcnow()
        version_id = new_id()
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await conn.execute(
                    "INSERT INTO agent_definitions (id, name, description, icon, category, "
                    "source_preset_id, published_version_id, created_at, updated_at, owner_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                    (
                        agent_id,
                        content.name,
                        content.description,
                        content.icon,
                        content.category,
                        source_preset_id,
                        now.isoformat(),
                        now.isoformat(),
                        owner_id,
                    ),
                )
                await conn.execute(
                    "INSERT INTO agent_versions (id, agent_id, version, status, content_json, "
                    "created_at, published_at) VALUES (?, ?, 1, ?, ?, ?, NULL)",
                    (
                        version_id,
                        agent_id,
                        AgentVersionStatus.DRAFT.value,
                        content.model_dump_json(),
                        now.isoformat(),
                    ),
                )
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise
        return AgentVersion(
            id=version_id,
            agent_id=agent_id,
            version=1,
            status=AgentVersionStatus.DRAFT,
            content=content,
            created_at=now,
            published_at=None,
        )

    async def get_definition(self, agent_id: str) -> AgentDefinitionRow | None:
        async with self._connect() as db:
            cursor = await db.execute(_AGENT_SELECT + " WHERE id = ?", (agent_id,))
            row = await cursor.fetchone()
        return _definition_from_row(row) if row is not None else None

    async def list_definitions(self, *, owner_id: str | None = None) -> list[AgentDefinitionRow]:
        async with self._connect() as db:
            if owner_id is None:
                cursor = await db.execute(_AGENT_SELECT + " ORDER BY updated_at DESC, id")
            else:
                cursor = await db.execute(
                    _AGENT_SELECT + " WHERE owner_id = ? ORDER BY updated_at DESC, id",
                    (owner_id,),
                )
            rows = await cursor.fetchall()
        return [_definition_from_row(row) for row in rows]

    async def get_version(
        self,
        agent_id: str,
        *,
        version_id: str | None = None,
        version: int | None = None,
    ) -> AgentVersion | None:
        async with self._connect() as db:
            if version_id is not None:
                cursor = await db.execute(
                    _VERSION_SELECT + " WHERE agent_id = ? AND id = ?", (agent_id, version_id)
                )
            elif version is not None:
                cursor = await db.execute(
                    _VERSION_SELECT + " WHERE agent_id = ? AND version = ?",
                    (agent_id, version),
                )
            else:
                cursor = await db.execute(
                    _VERSION_SELECT + " WHERE agent_id = ? ORDER BY version DESC LIMIT 1",
                    (agent_id,),
                )
            row = await cursor.fetchone()
        return _version_from_row(row) if row is not None else None

    async def list_versions(self, agent_id: str) -> list[AgentVersion]:
        async with self._connect() as db:
            cursor = await db.execute(
                _VERSION_SELECT + " WHERE agent_id = ? ORDER BY version DESC", (agent_id,)
            )
            rows = await cursor.fetchall()
        return [_version_from_row(row) for row in rows]

    async def save_draft(self, agent_id: str, content: AgentContent) -> AgentVersion:
        """每次保存草稿生成新版本；旧的活动草稿标记为 superseded（不可再修改）."""
        now = utcnow()
        version_id = new_id()
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM agent_versions WHERE agent_id = ?",
                    (agent_id,),
                )
                row = await cursor.fetchone()
                version = int(row[0] or 0) + 1 if row is not None else 1
                await conn.execute(
                    "UPDATE agent_versions SET status = ? WHERE agent_id = ? AND status = ?",
                    (
                        AgentVersionStatus.SUPERSEDED.value,
                        agent_id,
                        AgentVersionStatus.DRAFT.value,
                    ),
                )
                await conn.execute(
                    "INSERT INTO agent_versions (id, agent_id, version, status, content_json, "
                    "created_at, published_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (
                        version_id,
                        agent_id,
                        version,
                        AgentVersionStatus.DRAFT.value,
                        content.model_dump_json(),
                        now.isoformat(),
                    ),
                )
                await conn.execute(
                    "UPDATE agent_definitions SET name = ?, description = ?, icon = ?, "
                    "category = ?, updated_at = ? WHERE id = ?",
                    (
                        content.name,
                        content.description,
                        content.icon,
                        content.category,
                        now.isoformat(),
                        agent_id,
                    ),
                )
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise
        return AgentVersion(
            id=version_id,
            agent_id=agent_id,
            version=version,
            status=AgentVersionStatus.DRAFT,
            content=content,
            created_at=now,
            published_at=None,
        )

    async def publish(self, agent_id: str, version_id: str) -> AgentVersion:
        """发布指定草稿版本；已发布/已被替代的版本不可再修改或发布."""
        now = utcnow()
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await conn.execute(
                    _VERSION_SELECT + " WHERE agent_id = ? AND id = ?", (agent_id, version_id)
                )
                row = await cursor.fetchone()
                if row is None:
                    raise ValueError("agent version not found")
                version = _version_from_row(row)
                if version.status is not AgentVersionStatus.DRAFT:
                    raise ValueError(f"version {version.version} is not a draft")
                await conn.execute(
                    "UPDATE agent_versions SET status = ?, published_at = ? WHERE id = ?",
                    (AgentVersionStatus.PUBLISHED.value, now.isoformat(), version_id),
                )
                await conn.execute(
                    "UPDATE agent_definitions SET published_version_id = ?, updated_at = ? "
                    "WHERE id = ?",
                    (version_id, now.isoformat(), agent_id),
                )
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise
        return version.model_copy(
            update={"status": AgentVersionStatus.PUBLISHED, "published_at": now}
        )

    async def rollback(self, agent_id: str, target: AgentVersion) -> AgentVersion:
        """以历史版本内容创建新的已发布版本（不回写历史，保留完整版本链）."""
        now = utcnow()
        version_id = new_id()
        content = target.content
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM agent_versions WHERE agent_id = ?",
                    (agent_id,),
                )
                row = await cursor.fetchone()
                version = int(row[0] or 0) + 1 if row is not None else 1
                await conn.execute(
                    "UPDATE agent_versions SET status = ? WHERE agent_id = ? AND status = ?",
                    (
                        AgentVersionStatus.SUPERSEDED.value,
                        agent_id,
                        AgentVersionStatus.DRAFT.value,
                    ),
                )
                await conn.execute(
                    "INSERT INTO agent_versions (id, agent_id, version, status, content_json, "
                    "created_at, published_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        version_id,
                        agent_id,
                        version,
                        AgentVersionStatus.PUBLISHED.value,
                        content.model_dump_json(),
                        now.isoformat(),
                        now.isoformat(),
                    ),
                )
                await conn.execute(
                    "UPDATE agent_definitions SET name = ?, description = ?, icon = ?, "
                    "category = ?, published_version_id = ?, updated_at = ? WHERE id = ?",
                    (
                        content.name,
                        content.description,
                        content.icon,
                        content.category,
                        version_id,
                        now.isoformat(),
                        agent_id,
                    ),
                )
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise
        return AgentVersion(
            id=version_id,
            agent_id=agent_id,
            version=version,
            status=AgentVersionStatus.PUBLISHED,
            content=content,
            created_at=now,
            published_at=now,
        )

    async def delete(self, agent_id: str) -> None:
        async with self._write_lock:
            conn = await self._write_connection()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await conn.execute("DELETE FROM agent_versions WHERE agent_id = ?", (agent_id,))
                await conn.execute("DELETE FROM agent_definitions WHERE id = ?", (agent_id,))
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise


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
        agent=AgentSnapshot.model_validate_json(row[16]) if row[16] else None,
        role_agents=(_ROLE_AGENTS_ADAPTER.validate_json(row[17]) if row[17] else {}),
        owner_id=row[18] or DEFAULT_OWNER_ID,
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
