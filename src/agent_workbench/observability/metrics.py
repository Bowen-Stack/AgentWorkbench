"""LLM 每调用延迟 / token / 成本 与 HTTP / 运行时指标.

不依赖 core 协议类型（分层契约：observability 只依赖 config/标准库）：
- record 由 api 层的计时 provider 包装在每次调用后写入；
- 最近一次调用同时放入 ContextVar——同一协程随后发布的 agent.step
  事件由 api 层注入的 enricher 取走并挂上 duration_ms / tokens；
- summary 供 /stats 暴露调用数、平均/最大延迟、token 与费用明细；
- HTTPMetrics + MetricsMiddleware 记录 HTTP 请求量、状态码、错误率与延迟直方图；
- RuntimeHealth 收集运行时降级说明（浏览器/沙箱不可用等），供 /stats 与前端提示。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from collections import deque
from collections.abc import Awaitable, Callable, MutableMapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from agent_workbench.observability.redaction import mask_secrets

_ERROR_STATUS_MIN = 400
_TASK_ID_HEX_LEN = 32
_STATM_MIN_FIELDS = 2
_HISTOGRAM_BUCKETS_S: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


@dataclass(frozen=True)
class LLMCall:
    task_id: str
    duration_ms: int
    tokens: int
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


_last_call: ContextVar[LLMCall | None] = ContextVar("aw_last_llm_call", default=None)


def estimate_cost(  # noqa: PLR0913 -- 费用估算需要总量与输入/输出单价
    *,
    tokens: int,
    input_tokens: int,
    output_tokens: int,
    cost_input_per_1k: float = 0.0,
    cost_output_per_1k: float = 0.0,
    cost_per_1k: float = 0.0,
) -> float:
    """按配置单价估算费用（输入/输出分别配置；旧统一单价作为兼容回退）."""
    if cost_input_per_1k > 0 or cost_output_per_1k > 0:
        if input_tokens or output_tokens:
            return round(
                input_tokens / 1000 * cost_input_per_1k + output_tokens / 1000 * cost_output_per_1k,
                6,
            )
        # 供应商未拆分输入/输出时按总量保守估算（使用输出单价；未配置则用输入单价）
        price = cost_output_per_1k if cost_output_per_1k > 0 else cost_input_per_1k
        return round(tokens / 1000 * price, 6)
    return round(tokens / 1000 * cost_per_1k, 6)


def _empty_slot() -> dict[str, int]:
    return {
        "calls": 0,
        "total_ms": 0,
        "max_ms": 0,
        "tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }


class LLMMetrics:
    def __init__(self, recent_limit: int = 12) -> None:
        self._per_task: dict[str, dict[str, int]] = {}
        self._per_model: dict[str, dict[str, int]] = {}
        # 任务 x 模型明细：按用户过滤统计时重建 by_model（不泄漏他人用量）
        self._per_task_model: dict[str, dict[str, dict[str, int]]] = {}
        self._recent: deque[LLMCall] = deque(maxlen=recent_limit)

    def record(  # noqa: PLR0913 -- task / 耗时 / token / 模型 / 输入输出拆分
        self,
        task_id: str,
        duration_ms: int,
        tokens: int,
        *,
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        call = LLMCall(
            task_id=task_id,
            duration_ms=duration_ms,
            tokens=tokens,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        _last_call.set(call)
        model_key = model or "unknown"
        for table, key in ((self._per_task, task_id), (self._per_model, model_key)):
            slot = table.setdefault(key, _empty_slot())
            slot["calls"] += 1
            slot["total_ms"] += duration_ms
            slot["max_ms"] = max(slot["max_ms"], duration_ms)
            slot["tokens"] += tokens
            slot["input_tokens"] += input_tokens
            slot["output_tokens"] += output_tokens
        task_models = self._per_task_model.setdefault(task_id, {})
        task_slot = task_models.setdefault(model_key, _empty_slot())
        task_slot["calls"] += 1
        task_slot["total_ms"] += duration_ms
        task_slot["max_ms"] = max(task_slot["max_ms"], duration_ms)
        task_slot["tokens"] += tokens
        task_slot["input_tokens"] += input_tokens
        task_slot["output_tokens"] += output_tokens
        self._recent.append(call)

    @staticmethod
    def pop_last() -> LLMCall | None:
        """取走当前协程最近一次 LLM 调用（取后清空，避免重复富化）."""
        call = _last_call.get()
        _last_call.set(None)
        return call

    @staticmethod
    def peek_last(task_id: str | None = None) -> LLMCall | None:
        """查看当前协程最近一次 LLM 调用（不清空，供 model.called 事件补齐耗时/模型）."""
        call = _last_call.get()
        if call is None or (task_id is not None and call.task_id != task_id):
            return None
        return call

    def forget(self, task_id: str) -> None:
        self._per_task.pop(task_id, None)
        self._per_task_model.pop(task_id, None)
        self._recent = deque(
            (call for call in self._recent if call.task_id != task_id),
            maxlen=self._recent.maxlen,
        )

    @staticmethod
    def _summary_slot(slot: dict[str, int]) -> dict[str, Any]:
        calls = slot["calls"]
        return {
            "calls": calls,
            "tokens": slot["tokens"],
            "input_tokens": slot["input_tokens"],
            "output_tokens": slot["output_tokens"],
            "total_ms": slot["total_ms"],
            "avg_ms": round(slot["total_ms"] / calls, 1) if calls else 0.0,
            "max_ms": slot["max_ms"],
        }

    def _model_slots(self, task_ids: set[str] | None) -> dict[str, dict[str, int]]:
        if task_ids is None:
            return self._per_model
        merged: dict[str, dict[str, int]] = {}
        for task_id, models in self._per_task_model.items():
            if task_id not in task_ids:
                continue
            for model_key, slot in models.items():
                target = merged.setdefault(model_key, _empty_slot())
                for key, value in slot.items():
                    if key == "max_ms":
                        target[key] = max(target[key], value)
                    else:
                        target[key] += value
        return merged

    def _scoped_recent(self, task_ids: set[str] | None) -> list[LLMCall]:
        calls = list(self._recent)
        if task_ids is None:
            return calls
        return [call for call in calls if call.task_id in task_ids]

    def summary(
        self,
        *,
        cost_input_per_1k: float = 0.0,
        cost_output_per_1k: float = 0.0,
        cost_per_1k: float = 0.0,
        task_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        slots = [
            slot
            for task_id, slot in self._per_task.items()
            if task_ids is None or task_id in task_ids
        ]
        calls = sum(slot["calls"] for slot in slots)
        total_ms = sum(slot["total_ms"] for slot in slots)
        tokens = sum(slot["tokens"] for slot in slots)
        input_tokens = sum(slot["input_tokens"] for slot in slots)
        output_tokens = sum(slot["output_tokens"] for slot in slots)
        by_model: dict[str, dict[str, Any]] = {}
        for model, slot in sorted(self._model_slots(task_ids).items()):
            entry = self._summary_slot(slot)
            entry["cost_estimate"] = estimate_cost(
                tokens=slot["tokens"],
                input_tokens=slot["input_tokens"],
                output_tokens=slot["output_tokens"],
                cost_input_per_1k=cost_input_per_1k,
                cost_output_per_1k=cost_output_per_1k,
                cost_per_1k=cost_per_1k,
            )
            by_model[model] = entry
        return {
            "calls": calls,
            "tokens": tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "avg_ms": round(total_ms / calls, 1) if calls else 0.0,
            "max_ms": max((slot["max_ms"] for slot in slots), default=0),
            "cost_estimate": estimate_cost(
                tokens=tokens,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_input_per_1k=cost_input_per_1k,
                cost_output_per_1k=cost_output_per_1k,
                cost_per_1k=cost_per_1k,
            ),
            "by_model": by_model,
            "recent": [
                {
                    "task_id": call.task_id,
                    "duration_ms": call.duration_ms,
                    "tokens": call.tokens,
                    "input_tokens": call.input_tokens,
                    "output_tokens": call.output_tokens,
                    "model": call.model,
                }
                for call in self._scoped_recent(task_ids)
            ],
        }

    def model_totals(self, task_ids: set[str] | None = None) -> dict[str, dict[str, Any]]:
        """按模型的累计调用次数 / token / 耗时（供 /metrics 暴露）."""
        return {
            model: self._summary_slot(slot)
            for model, slot in sorted(self._model_slots(task_ids).items())
        }


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class HTTPMetrics:
    """HTTP 请求计数、按状态码错误计数与延迟直方图（Prometheus 文本口径）."""

    def __init__(self) -> None:
        self._requests: dict[tuple[str, str, int], int] = {}
        self._errors: dict[int, int] = {}
        self._total = 0
        self._bucket_counts: list[int] = [0] * (len(_HISTOGRAM_BUCKETS_S) + 1)
        self._duration_sum = 0.0
        self._duration_count = 0

    def observe(self, method: str, path: str, status: int, duration_s: float) -> None:
        key = (method.upper(), path, status)
        self._requests[key] = self._requests.get(key, 0) + 1
        self._total += 1
        if status >= _ERROR_STATUS_MIN:
            self._errors[status] = self._errors.get(status, 0) + 1
        duration = max(0.0, duration_s)
        for index, bound in enumerate(_HISTOGRAM_BUCKETS_S):
            if duration <= bound:
                self._bucket_counts[index] += 1
        self._bucket_counts[-1] += 1  # +Inf
        self._duration_sum += duration
        self._duration_count += 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "requests": self._total,
            "errors": sum(self._errors.values()),
            "errors_by_status": dict(sorted(self._errors.items())),
            "avg_request_ms": round(
                (self._duration_sum / self._duration_count * 1000) if self._duration_count else 0.0,
                2,
            ),
            "duration_sum_s": round(self._duration_sum, 6),
            "duration_count": self._duration_count,
        }

    def render(self) -> list[str]:
        lines = [
            "# HELP aw_http_requests_total Total HTTP requests handled by this process",
            "# TYPE aw_http_requests_total counter",
        ]
        for (method, path, status), count in sorted(self._requests.items()):
            lines.append(
                f'aw_http_requests_total{{method="{_label(method)}",'
                f'path="{_label(path)}",status="{status}"}} {count}'
            )
        lines.extend(
            [
                "# HELP aw_http_request_errors_total HTTP requests with status >= 400 by status",
                "# TYPE aw_http_request_errors_total counter",
            ]
        )
        errors = sum(self._errors.values())
        for status, count in sorted(self._errors.items()):
            lines.append(f'aw_http_request_errors_total{{status="{status}"}} {count}')
        lines.extend(
            [
                "# HELP aw_http_error_ratio Overall HTTP error rate since process start",
                "# TYPE aw_http_error_ratio gauge",
                f"aw_http_error_ratio {round(errors / self._total, 6) if self._total else 0.0}",
                "# HELP aw_http_request_duration_seconds HTTP request latency distribution",
                "# TYPE aw_http_request_duration_seconds histogram",
            ]
        )
        for bound, count in zip(_HISTOGRAM_BUCKETS_S, self._bucket_counts, strict=False):
            lines.append(f'aw_http_request_duration_seconds_bucket{{le="{bound}"}} {count}')
        lines.extend(
            [
                f'aw_http_request_duration_seconds_bucket{{le="+Inf"}} {self._bucket_counts[-1]}',
                f"aw_http_request_duration_seconds_sum {round(self._duration_sum, 6)}",
                f"aw_http_request_duration_seconds_count {self._duration_count}",
            ]
        )
        return lines


def normalize_http_path(path: str) -> str:
    """把高基数的资源 id 归一化，避免指标标签爆炸."""
    segments = [segment for segment in path.split("/") if segment]
    normalized: list[str] = []
    for index, segment in enumerate(segments):
        previous = segments[index - 1] if index > 0 else ""
        is_task_resource = previous in {"tasks", "memories", "task"} and segment not in {
            "report",
            "result",
        }
        is_hex_id = len(segment) == _TASK_ID_HEX_LEN and all(
            ch in "0123456789abcdef" for ch in segment
        )
        if is_task_resource or is_hex_id:
            normalized.append("{id}")
        else:
            normalized.append(segment)
    result = "/" + "/".join(normalized)
    if path.startswith("/assets/"):
        return "/assets/{asset}"
    return result if path != "/" else "/"


Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class MetricsMiddleware:
    """纯 ASGI 中间件：记录所有 HTTP 响应的状态码与耗时."""

    def __init__(
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        metrics: HTTPMetrics,
    ) -> None:
        self._app = app
        self._metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500
        method = str(scope.get("method", ""))
        path = normalize_http_path(str(scope.get("path", "")))

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message.get("status", 500))
            await send(message)

        try:
            await self._app(scope, receive, send_wrapper)
        finally:
            self._metrics.observe(method, path, status, time.perf_counter() - started)


class RuntimeHealth:
    """运行时降级状态（浏览器/沙箱不可用等），线程安全地记录最后一条原因."""

    def __init__(self) -> None:
        self._notes: dict[str, str] = {}

    def mark(self, kind: str, detail: object) -> None:
        text = mask_secrets(str(detail))[:240]
        self._notes[kind] = text or type(detail).__name__

    def clear(self, kind: str) -> None:
        self._notes.pop(kind, None)

    def snapshot(self) -> dict[str, str]:
        return dict(sorted(self._notes.items()))


def process_memory_bytes() -> int:
    """当前进程常驻内存（字节）；无可用平台接口时返回 0."""
    try:
        if sys.platform.startswith("linux"):
            from pathlib import Path  # noqa: PLC0415 -- 平台专用

            parts = Path("/proc/self/statm").read_text(encoding="ascii").split()
            if len(parts) >= _STATM_MIN_FIELDS:
                pages = int(parts[1])
                return pages * os.sysconf("SC_PAGE_SIZE")
        if sys.platform == "darwin":
            import resource  # noqa: PLC0415 -- 平台专用

            usage = resource.getrusage(resource.RUSAGE_SELF)
            return int(usage.ru_maxrss)
        if sys.platform == "win32":
            return _windows_working_set_bytes()
    except (OSError, ValueError, ImportError, AttributeError):
        return 0
    return 0


def _windows_working_set_bytes() -> int:
    # PROCESS_MEMORY_COUNTERS: 10 个 DWORD/SIZE_T 字段，WorkingSetSize 为第 2 个 SIZE_T
    class _ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return 0
    counters = _ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = windll.kernel32
    psapi = windll.psapi
    # 64 位下 HANDLE 必须显式声明原型：默认 restype=c_int 会把伪句柄 -1 截断成 32 位，
    # GetProcessMemoryInfo 收到无效句柄后恒返回 0（指标一直为 0）。
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessMemoryCounters),
        ctypes.c_ulong,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    process = kernel32.GetCurrentProcess()
    if psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        return int(counters.WorkingSetSize)
    return 0
