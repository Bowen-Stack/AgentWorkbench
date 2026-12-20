"""可选 OTel 追踪：AW_OTEL_ENABLED=false 时零开销 no-op.

span 覆盖工具调用与 LLM 调用；配置 AW_OTEL_ENDPOINT 时走 OTLP HTTP 导出，
否则 Console。采样率由 AW_OTEL_SAMPLE_RATIO 配置（0~1）；关闭应用时调用
shutdown_tracing() 先 force_flush 再 shutdown，确保批量导出器里未发送的
span 在进程退出前尽量发出。
"""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext, suppress
from typing import Any

_state: dict[str, Any] = {}


def shutdown_tracing(timeout_millis: int = 5000) -> None:
    """刷新未发送的 span 并关闭 provider（幂等）."""
    provider = _state.pop("provider", None)
    _state.pop("tracer", None)
    if provider is None:
        return
    with suppress(Exception):  # 关闭路径尽力而为，不阻塞进程退出
        force_flush = getattr(provider, "force_flush", None)
        if callable(force_flush):
            force_flush(timeout_millis)
    with suppress(Exception):
        provider.shutdown()


def configure_tracing(
    enabled: bool,
    service_name: str = "agent-workbench",
    endpoint: str | None = None,
    sample_ratio: float = 1.0,
) -> None:
    if not enabled:
        shutdown_tracing()
        return
    # 重新配置前先回收旧 provider，避免导出器泄漏。
    shutdown_tracing()
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    exporter: Any
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=endpoint)
    else:
        exporter = ConsoleSpanExporter()
    ratio = max(0.0, min(1.0, float(sample_ratio)))
    provider = TracerProvider(sampler=ParentBased(TraceIdRatioBased(ratio)))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _state["provider"] = provider
    _state["tracer"] = provider.get_tracer(service_name)


def span(name: str, **attributes: Any) -> AbstractContextManager[Any]:
    tracer = _state.get("tracer")
    if tracer is None:
        return nullcontext()
    cm: AbstractContextManager[Any] = tracer.start_as_current_span(name, attributes=attributes)
    return cm
