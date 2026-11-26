"""Typer CLI（§1.3 thin client）：httpx 调本地 API + SSE 渲染 Rich 面板.

启动时探活 /healthz，检测不到本地 API 则自动拉起 uvicorn 子进程并复用。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated

import httpx
import typer
from rich.console import Console
from rich.panel import Panel

from app.config import get_settings

app = typer.Typer(help="AgentWorkbench · 端到端多 Agent 研究工作台")
console = Console()


@app.callback()
def _main(
    env_file: Annotated[
        Path | None,
        typer.Option(
            "--env-file",
            exists=True,
            dir_okay=False,
            help="env 文件（默认 ops/env/local.env 与 .env）",
        ),
    ] = None,
) -> None:
    if env_file is not None:
        os.environ["AW_ENV_FILE"] = str(env_file.resolve())
        get_settings.cache_clear()


_EVENT_STYLE = {
    "agent.started": "bold cyan",
    "agent.step": "cyan",
    "agent.completed": "bold green",
    "agent.failed": "bold red",
    "tool.called": "yellow",
    "tool.result": "green",
    "tool.failed": "red",
    "state.transition": "dim",
    "budget.exceeded": "bold red",
    "approval.required": "bold yellow",
    "approval.decided": "green",
    "approval.timeout": "bold red",
    "injection.blocked": "bold red",
    "task.completed": "bold green",
    "task.failed": "bold red",
    "task.cancelled": "yellow",
}


def _ensure_server(base_url: str) -> None:
    try:
        httpx.get(f"{base_url}/healthz", timeout=1.0)
        return
    except httpx.HTTPError:
        pass
    settings = get_settings()
    console.print("[dim]本地 API 未运行，自动拉起 uvicorn…[/dim]")
    subprocess.Popen(  # noqa: S603 -- 固定 argv，无不可信输入
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.api.main:app",
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        time.sleep(0.5)
        try:
            httpx.get(f"{base_url}/healthz", timeout=1.0)
            return
        except httpx.HTTPError:
            continue
    raise typer.Exit(code=1)


def _render_event(event_type: str, payload: dict) -> None:
    style = _EVENT_STYLE.get(event_type, "white")
    detail = ""
    if event_type == "agent.step":
        detail = f"step={payload.get('step')} tokens={payload.get('tokens_used')}"
        if payload.get("tool_calls"):
            detail += f" tools={payload['tool_calls']}"
    elif event_type in ("tool.called", "tool.result", "tool.failed"):
        detail = str(payload.get("name", ""))
        if payload.get("error"):
            detail += f" error={payload['error']}"
    elif event_type == "state.transition":
        detail = f"{payload.get('from')} → {payload.get('to')}"
    elif event_type in ("task.failed", "agent.failed"):
        detail = str(payload.get("error", ""))
    console.print(f"[{style}]{event_type}[/{style}] [dim]{detail}[/dim]")


@app.command()
def serve(
    host: str = typer.Option(None, help="默认取 AW_API_HOST"),
    port: int = typer.Option(None, help="默认取 AW_API_PORT"),
) -> None:
    """启动 API 服务（唯一常驻业务进程）."""
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.api.main:app", host=host or settings.api_host, port=port or settings.api_port)


@app.command()
def run(
    goal: str = typer.Argument(help="任务目标"),
    title: str = typer.Option(None, "--title", help="任务标题"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """单 Agent 循环（冒烟 / 调试 / 离线 mock 验证）."""
    _execute(goal, title, api, mode="run")


@app.command()
def research(
    goal: str = typer.Argument(help="研究任务目标"),
    title: str = typer.Option(None, "--title", help="任务标题"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """完整多 Agent 研究工作流（招牌 demo）."""
    _execute(goal, title, api, mode="research")


def _execute(goal: str, title: str | None, api: str | None, mode: str) -> None:
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)

    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        task = client.post(
            "/api/v1/tasks", json={"title": title or goal[:50], "goal": goal, "mode": mode}
        ).json()
        task_id = task["id"]
        client.post(f"/api/v1/tasks/{task_id}/start")
        console.print(Panel(goal, title=f"任务 {task_id[:8]}", border_style="cyan"))

        final_output = None
        exit_code = 0
        with client.stream("GET", f"/api/v1/tasks/{task_id}/events") as response:
            event_type, data_lines = "", []
            for line in response.iter_lines():
                if line.startswith("event:"):
                    event_type = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].strip())
                elif line == "" and data_lines:
                    payload = json.loads("".join(data_lines))
                    _render_event(event_type, payload.get("payload", {}))
                    if event_type == "task.completed":
                        final_output = payload.get("payload", {}).get("output", "")
                        break
                    if event_type in ("task.failed", "task.cancelled"):
                        exit_code = 1
                        break
                    event_type, data_lines = "", []

        if final_output is not None:
            console.print(Panel(final_output, title="最终输出", border_style="green"))
        raise typer.Exit(code=exit_code)
