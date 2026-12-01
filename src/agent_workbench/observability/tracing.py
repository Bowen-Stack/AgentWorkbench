"""可选 OTel 追踪（§11）：AW_OTEL_ENABLED=false 时零开销 no-op.

span 覆盖工具调用与 LLM 调用；配置 AW_OTEL_ENDPOINT 时走 OTLP HTTP 导出，
否则 Console（OBS-01）。
"""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from typing import Any

_state: dict[str, Any] = {}


def configure_tracing(
    enabled: bool, service_name: str = "agent-workbench", endpoint: str | None = None
) -> None:
    if not enabled:
        _state.pop("tracer", None)
        return
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

    exporter: Any
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=endpoint)
    else:
        exporter = ConsoleSpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _state["tracer"] = trace.get_tracer(service_name)


def span(name: str, **attributes: Any) -> AbstractContextManager[Any]:
    tracer = _state.get("tracer")
    if tracer is None:
        return nullcontext()
    cm: AbstractContextManager[Any] = tracer.start_as_current_span(name, attributes=attributes)
    return cm
