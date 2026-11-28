"""长期记忆 + 轻量检索测试（P3 §6）：分层存取 / n-gram 相似度 / 检索排序."""

from __future__ import annotations

from pathlib import Path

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
