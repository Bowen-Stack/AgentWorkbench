"""轻量记忆检索（P3 §6）：字符级 n-gram Jaccard 相似度，不引向量库.

选择理由（§6.2）：长期记忆条目量通常不大（几十~几百条），字符 n-gram 重叠
已足够做相关性排序，且零新依赖、离线可跑、算法可讲清。若要规模化可平滑替换为
embedding + 向量库（检索接口不变，见 ``retrieve`` 的稳定签名）。
"""

from __future__ import annotations

from collections.abc import Callable

from agent_workbench.memory.longterm import LongTermMemory, MemoryItem

_NGRAM = 3  # 字符三元组，兼顾中英文


def _ngrams(text: str, n: int = _NGRAM) -> set[str]:
    """把文本切成 n-gram 集合（去重）。短文本直接返回其自身作为单 n-gram."""
    clean = text.lower()
    if len(clean) <= n:
        return {clean} if clean else set()
    return {clean[i : i + n] for i in range(len(clean) - n + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard 相似度 = |交集| / |并集|；空集合返回 0."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def score(query: str, item: MemoryItem) -> float:
    """查询与记忆条目的相关性得分（0~1）."""
    return jaccard(_ngrams(query), _ngrams(item.content))


def retrieve(
    items: list[MemoryItem],
    query: str,
    *,
    limit: int = 5,
    threshold: float = 0.0,
    key: Callable[[MemoryItem], float] | None = None,
) -> list[MemoryItem]:
    """按相关性返回 top-k 记忆条目（``key`` 可注入自定义评分，默认用 ``score``）.

    稳定签名：调用方只依赖本函数，实现可平滑替换为向量检索而不影响上层。
    """
    scorer = key or (lambda item: score(query, item))
    ranked = sorted(items, key=scorer, reverse=True)
    return [item for item in ranked[:limit] if scorer(item) >= threshold]


async def recall(
    memory: LongTermMemory, query: str, *, limit: int = 5, threshold: float = 0.0
) -> list[MemoryItem]:
    """便捷入口：从存储读取全部条目并检索 top-k."""
    items = await memory.all()
    return retrieve(items, query, limit=limit, threshold=threshold)
