"""Typer CLI（thin client）：httpx 调本地 API + SSE 渲染 Rich 面板.

启动时探活 /healthz，检测不到本地 API 则自动拉起 uvicorn 子进程并复用。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from rich.console import Console
from rich.panel import Panel

from agent_workbench.config import get_settings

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


_HTTP_OK = 200
_HTTP_ACCEPTED = 202


def _headers(settings: Any) -> dict[str, str]:
    """H5：配置 AW_API_KEY 后，所有请求须带 x-api-key，否则服务端 401."""
    if settings.api_key is not None:
        return {"x-api-key": settings.api_key.get_secret_value()}
    return {}


def _client(base_url: str, timeout: float = 30.0) -> httpx.Client:
    """H5：统一构造带认证头的 httpx 客户端（CLI 所有命令复用）."""
    settings = get_settings()
    return httpx.Client(base_url=base_url, timeout=timeout, headers=_headers(settings))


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
    headers = _headers(get_settings())
    try:
        httpx.get(f"{base_url}/healthz", timeout=1.0, headers=headers)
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
            "--factory",
            "agent_workbench.api.main:create_app",
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
            "--no-proxy-headers",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        time.sleep(0.5)
        try:
            httpx.get(f"{base_url}/healthz", timeout=1.0, headers=headers)
            return
        except httpx.HTTPError:
            continue
    raise typer.Exit(code=1)


def _render_event(event_type: str, payload: dict[str, Any]) -> None:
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
    uvicorn.run(
        "agent_workbench.api.main:create_app",
        factory=True,
        host=host or settings.api_host,
        port=port or settings.api_port,
        # 代理头统一由 RateLimitMiddleware 按 AW_TRUSTED_PROXIES 解析与限流。
        proxy_headers=False,
    )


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

    with _client(base_url) as client:
        task = client.post(
            "/api/v1/tasks", json={"title": title or goal[:50], "goal": goal, "mode": mode}
        ).json()
        task_id = task["id"]
        started = client.post(f"/api/v1/tasks/{task_id}/start")
        run = started.json().get("run") if started.status_code == _HTTP_OK else None
        console.print(Panel(goal, title=f"任务 {task_id[:8]}", border_style="cyan"))
        _stream_events(client, task_id, run=run)


def _interactive_approval(client: httpx.Client, task_id: str, payload: dict[str, Any]) -> None:
    console.print(
        Panel(
            json.dumps(payload.get("arguments", {}), ensure_ascii=False, indent=2),
            title=f"待审批 {payload.get('name')} · risk={payload.get('risk_level')}",
            border_style="yellow",
        )
    )
    if not sys.stdin.isatty():
        console.print("[dim]非交互终端：不自动批准，等待超时 fail-closed[/dim]")
        return
    approved = typer.confirm("批准执行该动作？", default=False)
    resp = client.post(
        f"/api/v1/tasks/{task_id}/approve",
        json={
            "approvalId": payload.get("approval_id"),
            "decision": "approve" if approved else "reject",
        },
    )
    console.print(f"[dim]approve → {resp.status_code}[/dim]")


def _pending_approval(client: httpx.Client, task_id: str) -> dict[str, Any] | None:
    pending: dict[str, Any] | None = None
    with client.stream("GET", f"/api/v1/tasks/{task_id}/events") as response:
        event_type, data_lines = "", []
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
            elif line.startswith(":"):
                if pending is not None:
                    return pending
            elif line == "" and data_lines:
                payload = json.loads("".join(data_lines)).get("payload", {})
                if event_type == "approval.required":
                    pending = payload
                elif event_type in ("approval.decided", "approval.timeout"):
                    if pending and pending.get("approval_id") == payload.get("approval_id"):
                        pending = None
                elif event_type in ("task.completed", "task.failed", "task.cancelled"):
                    return None
                event_type, data_lines = "", []
    return pending


@app.command(name="list")
def list_tasks(api: str = typer.Option(None, "--api", help="API base URL")) -> None:
    """列出任务（含 interrupted，可 resume）."""
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)
    with _client(base_url) as client:
        tasks = client.get("/api/v1/tasks").json()
    for task in tasks:
        console.print(
            f"[cyan]{task['id'][:8]}[/cyan] {task['status']:<11} {task['mode']:<8} {task['title']}"
        )
    if not tasks:
        console.print("[dim]（无任务）[/dim]")


@app.command()
def cancel(
    task_id: str = typer.Argument(help="任务 ID（须提供完整 32 位十六进制 ID）"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """取消运行中的任务."""
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)
    with _client(base_url) as client:
        resp = client.post(f"/api/v1/tasks/{task_id}/cancel")
    console.print(f"{resp.status_code} {resp.json()}")
    raise typer.Exit(code=0 if resp.status_code == _HTTP_ACCEPTED else 1)


@app.command()
def resume(
    task_id: str = typer.Argument(help="任务 ID"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """续跑 interrupted 任务（已完成子任务不重跑）."""
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)
    with _client(base_url) as client:
        resp = client.post(f"/api/v1/tasks/{task_id}/resume")
        if resp.status_code != _HTTP_OK:
            console.print(f"[red]{resp.status_code} {resp.text}[/red]")
            raise typer.Exit(code=1)
        run = resp.json().get("run")
        console.print(Panel(f"续跑任务 {task_id[:8]}", border_style="cyan"))
        _stream_events(client, task_id, run=run)


@app.command()
def gc(
    days: int = typer.Option(None, "--days", help="保留天数（默认取 AW_RETENTION_DAYS）"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """清理超过保留期的终态任务（DB 行 + 产物目录）."""
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)
    with _client(base_url) as client:
        resp = client.post(
            "/api/v1/admin/gc",
            json={"retention_days": days} if days is not None else None,
        )
    if resp.status_code != _HTTP_OK:
        console.print(f"[red]{resp.status_code} {resp.text}[/red]")
        raise typer.Exit(code=1)
    body = resp.json()
    removed = body.get("removed", [])
    console.print(
        f"[green]清理 {len(removed)} 个终态任务[/green] "
        f"[dim]（保留 {body.get('retention_days')} 天）[/dim]"
    )
    for task_id in removed:
        console.print(f"[dim]- {task_id}[/dim]")


def _stream_events(client: httpx.Client, task_id: str, run: int | None = None) -> None:
    """渲染 SSE 事件流（run/resume 共用）；未到终态事件即断开时退出码 1.

    传入 run 时只订阅该次运行的事件，忽略历史中旧运行的终态事件。
    """
    final_output = None
    exit_code = 0
    params = {"run": run} if run is not None else None
    with client.stream("GET", f"/api/v1/tasks/{task_id}/events", params=params) as response:
        event_type, data_lines = "", []
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
            elif line == "" and data_lines:
                payload = json.loads("".join(data_lines))
                _render_event(event_type, payload.get("payload", {}))
                if event_type == "approval.required":
                    _interactive_approval(client, task_id, payload.get("payload", {}))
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


@app.command()
def approve(
    task_id: str = typer.Argument(help="任务 ID"),
    reject: bool = typer.Option(False, "--reject", help="拒绝而非批准"),
    approval_id: str = typer.Option(None, "--approval-id", help="省略时自动发现待审批请求"),
    api: str = typer.Option(None, "--api", help="API base URL"),
) -> None:
    """对高风险动作人工签字（默认批准需显式确认）."""
    settings = get_settings()
    base_url = api or f"http://{settings.api_host}:{settings.api_port}"
    _ensure_server(base_url)
    with _client(base_url, timeout=60.0) as client:
        payload: dict[str, Any] | None = None
        if approval_id is None:
            payload = _pending_approval(client, task_id)
            if payload is None:
                console.print("[yellow]没有待审批的请求[/yellow]")
                raise typer.Exit(code=1)
            approval_id = payload["approval_id"]
        if not reject:
            body: dict[str, Any] = payload or {}
            console.print(
                Panel(
                    json.dumps(body.get("arguments", {}), ensure_ascii=False, indent=2),
                    title=f"待审批 {body.get('name', approval_id)}",
                    border_style="yellow",
                )
            )
            if not typer.confirm("批准执行？", default=False):
                reject = True
        resp = client.post(
            f"/api/v1/tasks/{task_id}/approve",
            json={"approvalId": approval_id, "decision": "reject" if reject else "approve"},
        )
    console.print(f"{resp.status_code} {resp.json()}")
    raise typer.Exit(code=0 if resp.status_code == _HTTP_OK else 1)
