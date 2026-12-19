"""SQLite checkpoint：WAL + busy_timeout，编排循环独占写.

State 只含协议数据，运行时句柄不落盘；恢复 = 加载最近快照，
已完成 subtask 不重跑，未完成的从头重建（浏览器重新抓取）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiosqlite

from agent_workbench.core.models import utcnow
from agent_workbench.core.state import State
from agent_workbench.security.redact import redact_storage_payload

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS checkpoints ("
    "task_id TEXT NOT NULL, seq INTEGER NOT NULL, state_json TEXT NOT NULL, "
    "ts TEXT NOT NULL, PRIMARY KEY (task_id, seq))"
)


def _serialize_checkpoint(state: State) -> str:
    """脱敏 + 序列化完整 State（大对象在线程中处理）."""
    redacted = redact_storage_payload(state.model_dump(mode="json"))
    return json.dumps(redacted)


class CheckpointStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    async def save(self, state: State) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            # 独立单调序号，不再用共享的 state.steps 作主键（覆盖风险）
            cursor = await db.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM checkpoints WHERE task_id = ?",
                (state.task.id,),
            )
            row = await cursor.fetchone()
            seq = (row[0] if row else 0) + 1
            # checkpoint 含全量 messages（工具结果）与 final_output，落盘前必须
            # 脱敏，避免密钥经恢复快照明文写进 SQLite（与事件落盘同口径）。
            serialized = await asyncio.to_thread(_serialize_checkpoint, state)
            await db.execute(
                "INSERT OR REPLACE INTO checkpoints (task_id, seq, state_json, ts) "
                "VALUES (?, ?, ?, ?)",
                (state.task.id, seq, serialized, utcnow().isoformat()),
            )
            await db.commit()

    async def latest(self, task_id: str) -> State | None:
        if not self._db_path.is_file():
            return None
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            cursor = await db.execute(
                "SELECT state_json FROM checkpoints WHERE task_id = ? ORDER BY seq DESC LIMIT 1",
                (task_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return await asyncio.to_thread(State.model_validate_json, row[0])

    async def delete(self, task_id: str) -> None:
        """删除任务的全部 checkpoint 行."""
        if not self._db_path.is_file():
            return
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            await db.execute("DELETE FROM checkpoints WHERE task_id = ?", (task_id,))
            await db.commit()

    async def delete_orphans(self, known_task_ids: set[str]) -> list[str]:
        """启动清理：删除任务表中已不存在任务的 checkpoint 残行."""
        if not self._db_path.is_file():
            return []
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(_SCHEMA)
            cursor = await db.execute("SELECT DISTINCT task_id FROM checkpoints")
            ids = [row[0] for row in await cursor.fetchall()]
            orphans = [task_id for task_id in ids if task_id not in known_task_ids]
            if orphans:
                await db.executemany(
                    "DELETE FROM checkpoints WHERE task_id = ?",
                    [(task_id,) for task_id in orphans],
                )
                await db.commit()
        return orphans
