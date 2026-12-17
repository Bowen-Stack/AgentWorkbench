"""可观测性回归（/metrics 与 OTLP 配置、关联 ID）."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import structlog
from opentelemetry import trace

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.observability.logging import configure_logging
from agent_workbench.observability.tracing import configure_tracing, span


async def test_metrics_endpoint_and_request_id(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            metrics = await client.get("/metrics")
            assert metrics.status_code == 200
            assert "aw_tasks 0" in metrics.text
            assert metrics.headers["content-type"].startswith("text/plain")

            created = await client.post(
                "/api/v1/tasks", json={"title": "t", "goal": "g"}, headers={"X-Request-ID": "rid-1"}
            )
            assert created.headers["X-Request-ID"] == "rid-1"
            generated = await client.get("/healthz")
            assert len(generated.headers["X-Request-ID"]) == 32


def test_tracing_noop_when_disabled() -> None:
    configure_tracing(False)
    with span("probe") as ctx:
        assert ctx is None or hasattr(ctx, "__enter__")


def test_logging_renders_exception_traceback_in_json(capsys) -> None:  # type: ignore[no-untyped-def]
    """log.exception 必须把完整堆栈渲染进 JSON 的 exception 字段."""
    configure_logging("INFO")
    log = structlog.get_logger("probe.exception")
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("run failed", task_id="t1")
    line = capsys.readouterr().out.strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "run failed"
    assert payload["task_id"] == "t1"
    assert payload["level"] == "error"
    assert "Traceback" in payload["exception"]
    assert "ValueError: boom" in payload["exception"]


def test_tracing_otlp_endpoint_configures() -> None:
    configure_tracing(True, endpoint="http://127.0.0.1:4318/v1/traces")
    with span("probe.otlp"):
        pass
    trace.get_tracer_provider().shutdown()
    configure_tracing(False)
