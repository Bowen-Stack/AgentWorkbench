"""长期记忆 + 轻量检索测试：分层存取 / n-gram 相似度 / 检索排序."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from agent_workbench.core.models import utcnow
from agent_workbench.memory.longterm import LongTermMemory, MemoryItem
from agent_workbench.memory.retrieval import jaccard, recall, retrieve, score


async def test_memory_add_and_read_back(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db")
    item = MemoryItem(
        content="调研结论：2026 年多 Agent 框架主流是 Supervisor 模式",
        task_id="t1",
        agent="supervisor",
        tags=["conclusion"],
    )
    await memory.add(item)
    items = await memory.all()
    assert len(items) == 1
    assert items[0].content == item.content
    assert items[0].task_id == "t1"
    assert items[0].tags == ["conclusion"]


async def test_memory_remove(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db")
    item = MemoryItem(content="会被删除")
    await memory.add(item)
    await memory.remove(item.id)
    assert await memory.all() == []


def test_jaccard_similarity() -> None:
    assert jaccard({"a", "b", "c"}, {"a", "b", "c"}) == 1.0
    assert jaccard({"a", "b"}, {"c", "d"}) == 0.0
    assert jaccard(set(), {"a"}) == 0.0


def test_score_prefers_relevant_content() -> None:
    relevant = MemoryItem(content="多 Agent 框架趋势 调研 结论")
    irrelevant = MemoryItem(content="今天天气不错 适合出门")
    assert score("多 Agent 框架", relevant) > score("多 Agent 框架", irrelevant)


def test_retrieve_ranks_and_limits() -> None:
    items = [
        MemoryItem(content="多 Agent 框架趋势分析"),
        MemoryItem(content="多 Agent 协作模式"),
        MemoryItem(content="数据库索引优化"),
    ]
    result = retrieve(items, "多 Agent 框架", limit=2)
    assert len(result) == 2
    assert result[0].content == "多 Agent 框架趋势分析"


def test_retrieve_threshold_filters() -> None:
    items = [MemoryItem(content="多 Agent 框架"), MemoryItem(content="无关内容完全不同")]
    result = retrieve(items, "多 Agent 框架", threshold=0.5)
    assert len(result) == 1


async def test_recall_reads_from_store(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db")
    await memory.add(MemoryItem(content="多 Agent 框架趋势调研"))
    await memory.add(MemoryItem(content="完全无关的做饭教程"))
    result = await recall(memory, "多 Agent 框架", limit=1)
    assert len(result) == 1
    assert "多 Agent" in result[0].content


async def test_memory_capacity_limit_evicts_oldest(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db", max_items=2)
    base = utcnow()
    for index in range(3):
        await memory.add(
            MemoryItem(content=f"item-{index}", created_at=base + timedelta(seconds=index))
        )
    assert [item.content for item in await memory.all()] == ["item-2", "item-1"]


async def test_memory_ttl_filters_expired_entries(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db", ttl_days=1)
    now = utcnow()
    await memory.add(MemoryItem(content="过期条目", created_at=now - timedelta(days=2)))
    await memory.add(MemoryItem(content="有效条目", created_at=now))
    items = await memory.all()
    assert [item.content for item in items] == ["有效条目"]
    assert items[0].expires_at is not None


async def test_memory_namespaces_are_isolated(tmp_path: Path) -> None:
    db = tmp_path / "mem.db"
    alice = LongTermMemory(db, user_id="alice")
    bob = LongTermMemory(db, user_id="bob")
    await alice.add(MemoryItem(content="alice 的结论"))
    await bob.add(MemoryItem(content="bob 的结论"))
    assert [item.content for item in await alice.all()] == ["alice 的结论"]
    assert [item.content for item in await bob.all()] == ["bob 的结论"]
    bob_item = (await bob.all())[0]
    await alice.remove(bob_item.id)  # 跨命名空间删除不生效
    assert len(await bob.all()) == 1
    # recall 只能检索到本命名空间的条目，绝不返回其他命名空间的数据
    recalled = await recall(alice, "bob 的结论")
    assert all(item.content != "bob 的结论" for item in recalled)
    assert all(item.user_id == "alice" for item in recalled)


async def test_add_rejects_foreign_namespace(tmp_path: Path) -> None:
    memory = LongTermMemory(tmp_path / "mem.db", user_id="alice")
    with pytest.raises(ValueError, match="namespace"):
        await memory.add(MemoryItem(content="越权写入", user_id="bob"))
    assert await memory.all() == []


async def test_capacity_eviction_purges_expired_first(tmp_path: Path) -> None:
    db = tmp_path / "mem.db"
    memory = LongTermMemory(db, max_items=2, ttl_days=1)
    old = utcnow() - timedelta(days=2)
    await memory.add(MemoryItem(content="expired-1", created_at=old))
    await memory.add(MemoryItem(content="expired-2", created_at=old + timedelta(seconds=1)))
    await memory.add(MemoryItem(content="live", created_at=utcnow()))
    with sqlite3.connect(db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]
    assert count == 1
    assert [item.content for item in await memory.all()] == ["live"]


async def test_legacy_schema_is_migrated_in_place(tmp_path: Path) -> None:
    db = tmp_path / "mem.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE memory_items (id TEXT PRIMARY KEY, content TEXT NOT NULL, task_id TEXT, "
        "agent TEXT, tags_json TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO memory_items VALUES ('old-1', '旧数据', NULL, NULL, '[]', ?)",
        (utcnow().isoformat(),),
    )
    conn.commit()
    conn.close()
    memory = LongTermMemory(db)
    items = await memory.all()
    assert [item.id for item in items] == ["old-1"]
    assert items[0].user_id is None
    assert items[0].expires_at is None
    await memory.add(MemoryItem(content="新数据"))
    assert len(await memory.all()) == 2
