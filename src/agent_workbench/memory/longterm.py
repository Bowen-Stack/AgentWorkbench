"""长期记忆（P3 §6）：跨任务的记忆条目与 SQLite 存储.

分层定位（§6.2）：
- 工作记忆 = State（当前任务在跑时的共享上下文）
- 短期 = tasks 表（任务历史 / 可 resume）
- 长期 = 本模块的 `memory_items` 表（跨任务沉淀的经验 / 结论，可被后续任务检索注入）

与 checkpoint/persistence 一样走 SQLite（WAL + busy_timeout），零新依赖、离线可跑。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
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
    "created_at TEXT NOT NULL)"
)


class MemoryItem(BaseModel):
    """一条长期记忆：跨任务沉淀的经验 / 结论 / 偏好."""

    id: str = Field(default_factory=new_id)
    content: str
    task_id: str | None = None
    agent: str | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class LongTermMemory:
    """长期记忆存储：append-only 增删查，供检索层读取."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            yield db

    async def add(self, item: MemoryItem) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO memory_items "
                "(id, content, task_id, agent, tags_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.content,
                    item.task_id,
                    item.agent,
                    _dumps(item.tags),
                    item.created_at.isoformat(),
                ),
            )
            await db.commit()

    async def all(self) -> list[MemoryItem]:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id, content, task_id, agent, tags_json, created_at "
                "FROM memory_items ORDER BY created_at DESC"
            )
            rows = await cursor.fetchall()
        return [_item_from_row(row) for row in rows]

    async def remove(self, item_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM memory_items WHERE id = ?", (item_id,))
            await db.commit()


def _dumps(tags: list[str]) -> str:
    return json.dumps(tags, ensure_ascii=False)


def _item_from_row(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row[0],
        content=row[1],
        task_id=row[2],
        agent=row[3],
        tags=json.loads(row[4]) if row[4] else [],
        created_at=datetime.fromisoformat(row[5]),
    )
