"""OBS-04：LLM 每调用延迟 / token 的增量记账.

不依赖 core 协议类型（分层契约：observability 只依赖 config）：
- record() 由 api 层的计时 provider 包装在每次调用后写入；
- 最近一次调用同时放入 ContextVar——同一协程随后发布的 agent.step
  事件由 api 层注入的 enricher 取走并挂上 duration_ms / tokens；
- summary() 供 /stats 暴露调用数、平均/最大延迟与 token 明细。
协议层 LLMResponse 只有合计 tokens（无输入/输出拆分），此处按合计记录。
"""

from __future__ import annotations

from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LLMCall:
    task_id: str
    duration_ms: int
    tokens: int


_last_call: ContextVar[LLMCall | None] = ContextVar("aw_last_llm_call", default=None)


class LLMMetrics:
    def __init__(self, recent_limit: int = 12) -> None:
        self._per_task: dict[str, dict[str, int]] = {}
        self._recent: deque[LLMCall] = deque(maxlen=recent_limit)

    def record(self, task_id: str, duration_ms: int, tokens: int) -> None:
        call = LLMCall(task_id=task_id, duration_ms=duration_ms, tokens=tokens)
        _last_call.set(call)
        slot = self._per_task.setdefault(
            task_id, {"calls": 0, "total_ms": 0, "max_ms": 0, "tokens": 0}
        )
        slot["calls"] += 1
        slot["total_ms"] += duration_ms
        slot["max_ms"] = max(slot["max_ms"], duration_ms)
        slot["tokens"] += tokens
        self._recent.append(call)

    @staticmethod
    def pop_last() -> LLMCall | None:
        """取走当前协程最近一次 LLM 调用（取后清空，避免重复富化）."""
        call = _last_call.get()
        _last_call.set(None)
        return call

    def forget(self, task_id: str) -> None:
        self._per_task.pop(task_id, None)
        self._recent = deque(
            (call for call in self._recent if call.task_id != task_id),
            maxlen=self._recent.maxlen,
        )

    def summary(self) -> dict[str, Any]:
        calls = sum(slot["calls"] for slot in self._per_task.values())
        total_ms = sum(slot["total_ms"] for slot in self._per_task.values())
        tokens = sum(slot["tokens"] for slot in self._per_task.values())
        return {
            "calls": calls,
            "tokens": tokens,
            "avg_ms": round(total_ms / calls, 1) if calls else 0.0,
            "max_ms": max((slot["max_ms"] for slot in self._per_task.values()), default=0),
            "recent": [
                {"task_id": call.task_id, "duration_ms": call.duration_ms, "tokens": call.tokens}
                for call in self._recent
            ],
        }
