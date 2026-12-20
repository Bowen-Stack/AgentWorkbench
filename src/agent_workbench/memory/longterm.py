"""长期记忆：跨任务的记忆条目与 SQLite 存储.

分层定位：
- 工作记忆 = State（当前任务在跑时的共享上下文）
- 短期 = tasks 表（任务历史 / 可 resume）
- 长期 = 本模块的 `memory_items` 表（跨任务沉淀的经验 / 结论，可被后续任务检索注入）

与 checkpoint/persistence 一样走 SQLite（WAL + busy_timeout），零新依赖、离线可跑。
记忆治理：存储实例绑定命名空间（user_id），读写删均带命名空间条件，同库不同
命名空间互相不可见；写入按容量上限淘汰最旧条目，按 TTL 落过期时间、读取时过滤。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite
from pydantic import BaseModel, Field

from agent_workbench.core.models import new_id, utcnow

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS memory_items ("
    "id TEXT PRIMARY KEY,"
    "content TEXT NOT NULL,"
    "task_id TEXT,"
    "agent TEXT,"
    "tags_json TEXT NOT NULL,"
    "created_at TEXT NOT NULL,"
    "user_id TEXT,"
    "expires_at TEXT)"
)

# 旧库迁移：缺列时 ALTER TABLE 补齐（幂等，按 PRAGMA table_info 判断）
_MIGRATIONS = (
    ("user_id", "ALTER TABLE memory_items ADD COLUMN user_id TEXT"),
    ("expires_at", "ALTER TABLE memory_items ADD COLUMN expires_at TEXT"),
)


class MemoryItem(BaseModel):
    """一条长期记忆：跨任务沉淀的经验 / 结论 / 偏好."""

    id: str = Field(default_factory=new_id)
    content: str
    task_id: str | None = None
    agent: str | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    # 命名空间（多用户部署填用户标识；未填则继承存储实例的命名空间）
    user_id: str | None = None
    # 过期时间（未填则由存储实例的 TTL 在写入时按 created_at 计算）
    expires_at: datetime | None = None


class LongTermMemory:
    """长期记忆存储：按命名空间隔离、带容量上限与 TTL 的增删查."""

    def __init__(
        self,
        db_path: Path,
        *,
        user_id: str | None = None,
        max_items: int = 500,
        ttl_days: int = 90,
    ) -> None:
        self._db_path = Path(db_path)
        self._user_id = user_id
        self._max_items = max(1, max_items)
        self._ttl = timedelta(days=ttl_days) if ttl_days > 0 else None
        self._ttl_days = ttl_days

    @property
    def user_id(self) -> str | None:
        return self._user_id

    def scoped(self, user_id: str) -> LongTermMemory:
        """返回同库、同治理参数的命名空间视图（不同 user_id 互相隔离）."""
        return LongTermMemory(
            self._db_path,
            user_id=user_id,
            max_items=self._max_items,
            ttl_days=self._ttl_days,
        )

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            await self._migrate(db)
            yield db

    @staticmethod
    async def _migrate(db: aiosqlite.Connection) -> None:
        cursor = await db.execute("PRAGMA table_info(memory_items)")
        columns = {row[1] for row in await cursor.fetchall()}
        await cursor.close()
        changed = False
        for column, ddl in _MIGRATIONS:
            if column not in columns:
                await db.execute(ddl)
                changed = True
        if changed:
            await db.commit()

    async def add(self, item: MemoryItem) -> None:
        if item.user_id is not None and item.user_id != self._user_id:
            raise ValueError(
                f"memory item namespace '{item.user_id}' does not match store namespace"
            )
        user_id = self._user_id
        expires_at = item.expires_at
        if expires_at is None and self._ttl is not None:
            expires_at = item.created_at + self._ttl
        async with self._connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO memory_items "
                "(id, content, task_id, agent, tags_json, created_at, user_id, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.content,
                    item.task_id,
                    item.agent,
                    _dumps(item.tags),
                    item.created_at.isoformat(),
                    user_id,
                    expires_at.isoformat() if expires_at is not None else None,
                ),
            )
            # 先物理清理过期项，再按容量淘汰；否则过期数据会挤占有效条目的容量。
            await db.execute(
                "DELETE FROM memory_items WHERE user_id IS ? "
                "AND expires_at IS NOT NULL AND expires_at <= ?",
                (user_id, utcnow().isoformat()),
            )
            # 容量上限：命名空间内只保留最新 max_items 条，超出淘汰最旧
            await db.execute(
                "DELETE FROM memory_items WHERE user_id IS ? AND id NOT IN ("
                "SELECT id FROM memory_items WHERE user_id IS ? "
                "ORDER BY created_at DESC, id DESC LIMIT ?)",
                (user_id, user_id, self._max_items),
            )
            await db.commit()

    async def all(self) -> list[MemoryItem]:
        now = utcnow().isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id, content, task_id, agent, tags_json, created_at, user_id, expires_at "
                "FROM memory_items WHERE user_id IS ? "
                "AND (expires_at IS NULL OR expires_at > ?) "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (self._user_id, now, self._max_items),
            )
            rows = await cursor.fetchall()
        return [_item_from_row(row) for row in rows]

    async def remove(self, item_id: str) -> bool:
        """删除单条记忆；返回是否确实删除了条目（不存在/跨命名空间返回 False）."""
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM memory_items WHERE id = ? AND user_id IS ?",
                (item_id, self._user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def clear(self) -> int:
        """清空当前命名空间的全部记忆，返回删除条数."""
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM memory_items WHERE user_id IS ?",
                (self._user_id,),
            )
            await db.commit()
            return cursor.rowcount

    async def forget_task(self, task_id: str) -> int:
        """删除引用指定任务的记忆条目（任务删除/清理时调用），返回删除条数."""
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM memory_items WHERE task_id = ? AND user_id IS ?",
                (task_id, self._user_id),
            )
            await db.commit()
            return cursor.rowcount

    async def purge_expired(self) -> int:
        """物理清理已过期的记忆条目（TTL），返回删除条数."""
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM memory_items WHERE user_id IS ? "
                "AND expires_at IS NOT NULL AND expires_at <= ?",
                (self._user_id, utcnow().isoformat()),
            )
            await db.commit()
            return cursor.rowcount


def _dumps(tags: list[str]) -> str:
    return json.dumps(tags, ensure_ascii=False)


def _parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _item_from_row(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row[0],
        content=row[1],
        task_id=row[2],
        agent=row[3],
        tags=json.loads(row[4]) if row[4] else [],
        created_at=datetime.fromisoformat(row[5]),
        user_id=row[6],
        expires_at=_parse_dt(row[7]),
    )
