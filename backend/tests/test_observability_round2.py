"""第二轮可观测性回归：指标、告警规则、追踪关闭刷新、日志脱敏与 MCP stdout."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from pathlib import Path

import httpx
import structlog

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.approval import _PendingApproval
from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    ApprovalRequest,
    EventType,
    Task,
    ToolCall,
)
from agent_workbench.core.state import State
from agent_workbench.mcp.transport import StdioTransport
from agent_workbench.observability import tracing
from agent_workbench.observability.logging import configure_logging
from agent_workbench.observability.metrics import process_memory_bytes
from tests.helpers import wait_until

_ROOT = Path(__file__).resolve().parents[2]


async def test_metrics_cover_http_queue_approvals_budget_models_and_process(
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(
            artifacts_dir=tmp_path,
            checkpoint_db=tmp_path / "ck.db",
            llm_api_key=None,
            cost_input_per_1k_tokens=2.0,
            cost_output_per_1k_tokens=4.0,
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        await client.get("/api/v1/tasks/missing-task")
        created = await client.post(
            "/api/v1/tasks", json={"title": "t", "goal": "g", "mode": "research"}
        )
        task_id = created.json()["id"]
        await client.post(f"/api/v1/tasks/{task_id}/start")
        state = app.state.states[task_id]
        await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
        await app.state.bus.flush()

        # 计数类指标：超预算/审批超时事件进入总线聚合（发布到未封口的待启动任务）
        open_task = (await client.post("/api/v1/tasks", json={"title": "o", "goal": "g"})).json()
        await app.state.bus.publish(open_task["id"], EventType.BUDGET_EXCEEDED, payload={})
        await app.state.bus.publish(open_task["id"], EventType.APPROVAL_TIMEOUT, payload={})
        await app.state.bus.flush()

        # 待审批 gauge：挂起一个审批请求（不实际运行工具）
        gate = app.state.gate
        pending_state = State(task=Task(title="p", goal="g"), phase="running")  # type: ignore[arg-type]
        request = ApprovalRequest(task_id=pending_state.task.id, tool_call=ToolCall(name="x"))
        gate._pending[request.id] = _PendingApproval(
            pending_state.task.id, request, asyncio.get_running_loop().create_future()
        )
        gate._deadlines[request.id] = 1e12

        # 直接注入一次带输入/输出拆分的模型调用。
        app.state.container.llm_metrics.record(
            task_id, 25, 1500, model="test-model", input_tokens=1000, output_tokens=500
        )
        stats = (await client.get("/api/v1/stats")).json()
        assert stats["status_counts"]["completed"] >= 1
        assert stats["budget_exceeded"] == 1
        assert stats["approval_timeouts"] == 1
        assert stats["approvals_pending"] == 1
        assert "queued_tasks" in stats and "avg_queue_wait_ms" in stats
        assert stats["http"]["requests"] >= 3
        assert stats["memory_bytes"] >= 0
        assert stats["cost_input_per_1k_tokens"] == 2.0
        assert stats["cost_output_per_1k_tokens"] == 4.0
        assert stats["llm"]["by_model"]["test-model"]["calls"] == 1
        assert stats["llm"]["by_model"]["test-model"]["cost_estimate"] == round(
            1000 / 1000 * 2.0 + 500 / 1000 * 4.0, 6
        )
        assert any(item["code"] == "mock_llm" for item in stats["degradations"])

        metrics = (await client.get("/metrics")).text
        for expected in (
            'aw_http_requests_total{method="GET"',
            'aw_http_request_errors_total{status="404"}',
            "aw_http_request_duration_seconds_bucket{",
            "aw_http_error_ratio",
            'aw_tasks_by_status{status="completed"}',
            "aw_sse_connections",
            "aw_tasks_queued",
            "aw_task_queue_wait_seconds_avg",
            "aw_task_queue_wait_seconds_sum",
            "aw_approvals_pending 1",
            "aw_approvals_timed_out_total 1",
            "aw_budget_exceeded_total 1",
            'aw_llm_model_calls{model="test-model"} 1',
            'aw_llm_model_tokens_total{model="test-model"} 1500',
            'aw_llm_model_duration_seconds_sum{model="test-model"}',
            "aw_process_memory_bytes",
            "aw_process_uptime_seconds",
            "aw_event_write_failures",
        ):
            assert expected in metrics, expected

        # 告警规则引用的指标名必须都由 /metrics 实际导出。
        alert_text = (_ROOT / "ops" / "alerts.yml").read_text(encoding="utf-8")
        referenced = set(re.findall(r"\b(aw_[a-z0-9_]+)", alert_text))
        assert referenced, "alert rules should reference aw_ metrics"
        exported_lines = metrics
        for name in sorted(referenced):
            assert name in exported_lines, f"alert rule references missing metric {name}"
        # 规则文件包含五类关键告警。
        for alert in (
            "AgentWorkbenchDown",
            "AgentWorkbenchHighServerErrorRate",
            "AgentWorkbenchTaskBacklog",
            "AgentWorkbenchApprovalTimeout",
            "AgentWorkbenchCostSpike",
        ):
            assert alert in alert_text


async def test_http_request_id_is_written_to_logs(tmp_path: Path, capsys: object) -> None:  # type: ignore[no-untyped-def]
    configure_logging("INFO")
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/healthz", headers={"X-Request-ID": "rid-log-1"})
        assert response.status_code == 200
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    records = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    matches = [
        item
        for item in records
        if item.get("event") == "http_request" and item.get("path") == "/healthz"
    ]
    assert matches
    assert matches[-1]["request_id"] == "rid-log-1"
    assert matches[-1]["status"] == 200


def test_stdlib_logging_filter_masks_secrets_and_exception(
    caplog: object,
) -> None:  # type: ignore[no-untyped-def]
    configure_logging("INFO")
    log = logging.getLogger("probe.stdlib")
    log.error("password=hunter2 and Bearer " + "y" * 24)
    try:
        raise RuntimeError("token=topsecret123")
    except RuntimeError:
        log.exception("stdlib failed")
    combined = caplog.text  # type: ignore[attr-defined]
    assert "hunter2" not in combined
    assert "y" * 24 not in combined
    assert "topsecret123" not in combined
    assert "***redacted***" in combined
    assert "RuntimeError:" in combined
    assert "Traceback" not in combined


def test_structlog_redacts_nested_fields_and_messages(capsys: object) -> None:  # type: ignore[no-untyped-def]
    configure_logging("INFO")
    log = structlog.get_logger("probe.nested")
    log.info(
        "request with password=hunter2",
        headers={"x-api-key": "sk-live-secretvalue123456", "accept": "json"},
        access_token="token-value-123456",  # noqa: S106 -- 测试脱敏用的假值
    )
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])  # type: ignore[attr-defined]
    assert "hunter2" not in payload["event"]
    assert payload["headers"]["x-api-key"] == "***redacted***"
    assert payload["headers"]["accept"] == "json"
    assert payload["access_token"] == "***redacted***"


def test_mcp_stdout_logs_length_only(capsys: object) -> None:  # type: ignore[no-untyped-def]
    configure_logging("INFO")
    lines = iter([b"password=hunter2 {not-json}\n", b""])

    async def readline() -> bytes:
        return next(lines)

    async def write(_data: bytes) -> None:
        return None

    transport = StdioTransport(readline, write)

    async def run() -> None:
        await transport._read_loop()

    asyncio.run(run())
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    records = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    decode_logs = [r for r in records if r.get("event") == "mcp stdio message decoding failed"]
    assert decode_logs
    assert "hunter2" not in out
    assert "line_prefix" not in decode_logs[-1]
    assert isinstance(decode_logs[-1]["line_length"], int)


def test_shutdown_tracing_flushes_unexported_spans_and_is_idempotent() -> None:
    events: list[tuple[str, object]] = []

    class FakeProvider:
        def force_flush(self, timeout_millis: int) -> None:
            events.append(("flush", timeout_millis))

        def shutdown(self) -> None:
            events.append(("shutdown", None))

    tracing._state["provider"] = FakeProvider()
    tracing._state["tracer"] = object()
    tracing.shutdown_tracing(1234)
    assert events == [("flush", 1234), ("shutdown", None)]
    tracing.shutdown_tracing()
    assert events == [("flush", 1234), ("shutdown", None)]


def test_tracing_sample_ratio_zero_drops_spans() -> None:
    tracing.configure_tracing(True, sample_ratio=0.0)
    try:
        with tracing.span("probe.unsampled") as current:
            recording = getattr(current, "is_recording", None)
            assert callable(recording) and not recording()
    finally:
        tracing.shutdown_tracing()
    tracing.configure_tracing(False)


def test_process_memory_bytes_is_positive_on_supported_platforms() -> None:
    if sys.platform.startswith(("linux", "darwin", "win32")):
        assert process_memory_bytes() > 0
