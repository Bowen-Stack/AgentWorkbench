"""可选 OTel 追踪（§11）：AW_OTEL_ENABLED=false 时零开销 no-op.

span 覆盖工具调用与 LLM 调用；导出器默认 Console（LangFuse 接入为后置项）。
"""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any

_state: dict[str, Any] = {}


def configure_tracing(enabled: bool, service_name: str = "agent-workbench") -> None:
    if not enabled:
        return
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    _state["tracer"] = trace.get_tracer(service_name)


def span(name: str, **attributes: Any):
    tracer = _state.get("tracer")
    if tracer is None:
        return nullcontext()
    return tracer.start_as_current_span(name, attributes=attributes)
