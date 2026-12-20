"""CLI thin client 测试：respx 模拟本地 API，覆盖 run/research 流与 --env-file."""

from __future__ import annotations

import json
import os
from importlib import import_module
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from agent_workbench.config import get_settings

cli_mod = import_module("agent_workbench.cli.app")

runner = CliRunner()
API = "http://127.0.0.1:8000"

SSE_OK = (
    'event: agent.started\ndata: {"payload": {}}\n\n'
    'event: task.completed\ndata: {"payload": {"output": "报告完成"}}\n\n'
)
SSE_FAIL = 'event: task.failed\ndata: {"payload": {"error": "boom"}}\n\n'


def _mock_api(sse: str) -> None:
    respx.get(f"{API}/healthz").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    respx.post(f"{API}/api/v1/tasks").mock(
        return_value=httpx.Response(201, json={"id": "t1", "title": "t", "goal": "g"})
    )
    respx.post(f"{API}/api/v1/tasks/t1/start").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"{API}/api/v1/tasks/t1/events").mock(return_value=httpx.Response(200, text=sse))


@respx.mock
def test_run_command_streams_to_completion() -> None:
    _mock_api(SSE_OK)
    result = runner.invoke(cli_mod.app, ["run", "调研目标"])
    assert result.exit_code == 0
    assert "报告完成" in result.output
    assert "task.completed" in result.output


@respx.mock
def test_run_command_failure_exit_code() -> None:
    _mock_api(SSE_FAIL)
    result = runner.invoke(cli_mod.app, ["run", "调研目标"])
    assert result.exit_code == 1
    assert "boom" in result.output


@respx.mock
def test_env_file_option_propagates(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("AW_MAX_STEPS=7\n", encoding="utf-8")
    _mock_api(SSE_OK)
    try:
        result = runner.invoke(cli_mod.app, ["--env-file", str(env_file), "run", "g"])
        assert result.exit_code == 0
        assert os.environ["AW_ENV_FILE"] == str(env_file.resolve())
        assert get_settings().max_steps == 7
    finally:
        os.environ.pop("AW_ENV_FILE", None)
        get_settings.cache_clear()


@respx.mock
def test_ensure_server_autospawns_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli_mod.subprocess, "Popen", lambda argv, **kw: calls.append(argv) or None)
    monkeypatch.setattr(cli_mod.time, "sleep", lambda _s: None)
    respx.get(f"{API}/healthz").mock(
        side_effect=[httpx.ConnectError("down"), httpx.Response(200, json={"status": "ok"})]
    )
    cli_mod._ensure_server(API)
    assert len(calls) == 1
    assert "uvicorn" in calls[0]
    assert "agent_workbench.api.main:create_app" in calls[0]
    assert "--factory" in calls[0]
    assert "--no-proxy-headers" in calls[0]


def test_render_event_failure_detail(capsys: pytest.CaptureFixture) -> None:
    cli_mod._render_event("task.failed", {"error": "boom"})
    out = capsys.readouterr().out
    assert "task.failed" in out
    assert "boom" in out


@respx.mock
def test_list_command_renders_tasks() -> None:
    respx.get(f"{API}/healthz").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    respx.get(f"{API}/api/v1/tasks").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": "a" * 32, "title": "t", "mode": "research", "status": "interrupted"}],
        )
    )
    result = runner.invoke(cli_mod.app, ["list"])
    assert result.exit_code == 0
    assert "interrupted" in result.output


@respx.mock
def test_cancel_command() -> None:
    respx.get(f"{API}/healthz").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    respx.post(f"{API}/api/v1/tasks/t1/cancel").mock(
        return_value=httpx.Response(202, json={"status": "cancelling"})
    )
    result = runner.invoke(cli_mod.app, ["cancel", "t1"])
    assert result.exit_code == 0


@respx.mock
def test_approve_command_with_explicit_id_reject() -> None:
    respx.get(f"{API}/healthz").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    route = respx.post(f"{API}/api/v1/tasks/t1/approve").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    result = runner.invoke(cli_mod.app, ["approve", "t1", "--approval-id", "a1", "--reject"])
    assert result.exit_code == 0
    assert json.loads(route.calls.last.request.content)["decision"] == "reject"
