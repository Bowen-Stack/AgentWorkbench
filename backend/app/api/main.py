"""FastAPI 入口（§7）：唯一常驻业务进程，编排核心只活在这里.

任务内存表 + SSE 事件流；checkpoint 持久化与 resume 属 FUNC-04（P1）。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agents.coder import Coder
from app.agents.researcher import Researcher
from app.agents.reviewer import Reviewer
from app.agents.supervisor import Supervisor
from app.config import Settings, get_settings
from app.core.approval import ApprovalGate
from app.core.bus import MessageBus
from app.core.loop import Orchestrator
from app.core.models import TERMINAL_EVENT_TYPES, AgentEvent, EventType, Task, TaskStatus
from app.core.scheduler import Scheduler
from app.core.state import State
from app.llm.factory import build_provider
from app.memory.checkpoint import CheckpointStore
from app.observability.logging import configure_logging
from app.observability.tracing import configure_tracing
from app.tools import build_registry


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=32_768)
    mode: Literal["run", "research"] = "run"


class ApprovalDecision(BaseModel):
    approvalId: str
    decision: Literal["approve", "reject"]


def _sse_event(event: AgentEvent) -> dict[str, str]:
    return {"event": event.type.value, "id": str(event.seq), "data": event.model_dump_json()}


logger = structlog.get_logger()


def _log_runner_outcome(task_id: str, runner: asyncio.Task) -> None:
    if runner.cancelled():
        return
    exc = runner.exception()
    if exc is not None:
        logger.error("task runner escaped without terminal state", task_id=task_id, error=str(exc))


def create_app(settings: Settings | None = None) -> FastAPI:  # noqa: PLR0915 -- ARCH-02 服务层拆分后消除
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    configure_tracing(settings.otel_enabled, endpoint=settings.otel_endpoint)
    if settings.llm_api_key is not None:
        logger.info(
            "llm mode: real model", model=settings.llm_model, base_url=settings.llm_base_url
        )
    else:
        logger.info("llm mode: mock (offline; set AW_LLM_API_KEY + AW_LLM_BASE_URL to go live)")
    if settings.sandbox_mode == "local":
        logger.warning(
            "SANDBOX DEGRADED: local mode has no network/filesystem isolation; "
            "model-generated code runs with the current user's privileges"
        )
    bus = MessageBus(settings.artifacts_dir)
    browser = None
    if settings.browser_mode == "playwright":
        from app.tools.browser.playwright import PlaywrightBrowser

        browser = PlaywrightBrowser(
            settings.browser_headless, allowlist=settings.browser_domain_allowlist
        )
    registry = build_registry(settings, browser)
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    checkpoint = CheckpointStore(settings.checkpoint_db)
    states: dict[str, State] = {}
    runners: dict[str, asyncio.Task[State]] = {}
    started_at = time.monotonic()
    shared_provider = build_provider(settings, "run") if settings.llm_api_key is not None else None

    def _build_stack(mode: str):
        provider = shared_provider or build_provider(settings, mode)
        if mode == "research":
            workers = {
                "researcher": Researcher(provider, registry, bus, settings, gate),
                "coder": Coder(provider, registry, bus, settings, gate),
            }
            return Supervisor(
                provider,
                registry,
                bus,
                settings,
                gate,
                Scheduler(workers, settings.concurrency),
                Reviewer(provider, registry, bus, settings, gate),
                checkpoint,
            )
        return Orchestrator(provider, registry, bus, settings, gate)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await bus.start()
        yield
        for runner in runners.values():
            runner.cancel()
        await bus.stop()
        if browser is not None:
            await browser.close()
        if shared_provider is not None:
            await shared_provider.aclose()

    app = FastAPI(title="AgentWorkbench", version="0.1.0", lifespan=lifespan)
    app.state.bus = bus
    app.state.states = states
    app.state.gate = gate

    if settings.api_key is not None:
        expected_key = settings.api_key.get_secret_value()

        @app.middleware("http")
        async def require_api_key(request: Request, call_next):
            if request.url.path.startswith("/api/"):
                supplied = (
                    request.headers.get("x-api-key")
                    or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                )
                if supplied != expected_key:
                    return JSONResponse({"detail": "invalid or missing API key"}, status_code=401)
            return await call_next(request)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[settings.api_host, "localhost", "127.0.0.1", "test", "testserver"],
    )

    @app.middleware("http")
    async def bind_request_id(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid4().hex
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.unbind_contextvars("request_id")
        response.headers["X-Request-ID"] = request_id
        return response

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> PlainTextResponse:
        statuses = [s.task.status.value for s in states.values()]
        events = sum(len(bus.history(tid)) for tid in states)
        lines = [
            "# HELP aw_tasks Tasks known to this process",
            "# TYPE aw_tasks gauge",
            f"aw_tasks {len(states)}",
            f"aw_tasks_completed {statuses.count('completed')}",
            f"aw_tasks_running {statuses.count('running')}",
            f"aw_tasks_failed {statuses.count('failed')}",
            f"aw_tokens_used {sum(s.tokens_used for s in states.values())}",
            f"aw_steps {sum(s.steps for s in states.values())}",
            f"aw_events {events}",
        ]
        return PlainTextResponse("\n".join(lines) + "\n")

    def _state_or_404(task_id: str) -> State:
        state = states.get(task_id)
        if state is None:
            raise HTTPException(status_code=404, detail="task not found")
        return state

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/stats")
    async def stats() -> dict[str, Any]:
        per_agent: dict[str, dict[str, int]] = {}
        latencies: list[dict[str, Any]] = []
        recent: list[dict[str, Any]] = []
        totals = {"events": 0, "tool_calls": 0, "injections": 0, "approvals": 0}
        for state in states.values():
            history = bus.history(state.task.id)
            totals["events"] += len(history)
            for event in history:
                kind = event.type.value
                if kind == EventType.TOOL_CALLED.value:
                    totals["tool_calls"] += 1
                elif kind == EventType.INJECTION_BLOCKED.value:
                    totals["injections"] += 1
                elif kind == EventType.APPROVAL_REQUIRED.value:
                    totals["approvals"] += 1
                if event.agent:
                    slot = per_agent.setdefault(event.agent, {"steps": 0, "tools": 0, "done": 0})
                    if kind == EventType.AGENT_STEP.value:
                        slot["steps"] += 1
                    elif kind == EventType.TOOL_CALLED.value:
                        slot["tools"] += 1
                    elif kind == EventType.AGENT_COMPLETED.value:
                        slot["done"] += 1
                if (
                    kind == EventType.TOOL_RESULT.value
                    and event.payload.get("duration_ms") is not None
                ):
                    latencies.append(
                        {"name": event.payload.get("name"), "ms": event.payload["duration_ms"]}
                    )
                recent.append(
                    {
                        "task_id": state.task.id,
                        "type": kind,
                        "agent": event.agent,
                        "seq": event.seq,
                        "ts": event.ts.isoformat(),
                    }
                )
        recent.sort(key=lambda item: item["ts"], reverse=True)
        statuses = [s.task.status.value for s in states.values()]
        return {
            "tasks": len(states),
            "completed": statuses.count("completed"),
            "running": statuses.count("running"),
            "failed": statuses.count("failed"),
            "tokens": sum(s.tokens_used for s in states.values()),
            "steps": sum(s.steps for s in states.values()),
            **totals,
            "per_agent": per_agent,
            "latencies": latencies[-12:],
            "recent": recent[:14],
            "uptime_s": round(time.monotonic() - started_at, 1),
            "budget_tokens": settings.budget_tokens,
            "max_steps": settings.max_steps,
            "concurrency": settings.concurrency,
        }

    @app.post("/api/v1/tasks", status_code=201, response_model=Task)
    async def create_task(body: TaskCreate) -> Task:
        task = Task(title=body.title, goal=body.goal, mode=body.mode)
        states[task.id] = State(task=task)
        return task

    @app.get("/api/v1/tasks", response_model=list[Task])
    async def list_tasks() -> list[Task]:
        return [s.task for s in states.values()]

    @app.get("/api/v1/tasks/{task_id}", response_model=Task)
    async def get_task(task_id: str) -> Task:
        return _state_or_404(task_id).task

    @app.post("/api/v1/tasks/{task_id}/start", response_model=Task)
    async def start_task(task_id: str) -> Task:
        state = _state_or_404(task_id)
        if state.task.status != TaskStatus.PENDING:
            raise HTTPException(status_code=409, detail="task already started")
        state.set_status(TaskStatus.RUNNING)
        structlog.contextvars.bind_contextvars(task_id=task_id)
        stack = _build_stack(state.task.mode)
        runner = asyncio.create_task(stack.run(state))
        runner.add_done_callback(lambda t, tid=task_id: _log_runner_outcome(tid, t))
        runners[task_id] = runner
        return state.task

    @app.post("/api/v1/tasks/{task_id}/approve")
    async def approve(task_id: str, body: ApprovalDecision) -> dict[str, str]:
        _state_or_404(task_id)
        ok = gate.decide(task_id, body.approvalId, body.decision == "approve")
        if not ok:
            raise HTTPException(status_code=404, detail="no matching pending approval")
        return {"status": "ok"}

    @app.post("/api/v1/tasks/{task_id}/cancel", status_code=202)
    async def cancel_task(task_id: str) -> dict[str, str]:
        _state_or_404(task_id)
        runner = runners.get(task_id)
        if runner is None or runner.done():
            raise HTTPException(status_code=409, detail="task not running")
        runner.cancel()
        return {"status": "cancelling"}

    @app.get("/api/v1/tasks/{task_id}/report")
    async def get_report(task_id: str) -> dict[str, Any]:
        state = _state_or_404(task_id)
        if state.final_output is None:
            raise HTTPException(status_code=404, detail="report not ready")
        return {"task_id": task_id, "markdown": state.final_output}

    @app.get("/api/v1/tasks/{task_id}/events")
    async def stream_events(
        task_id: str, request: Request, after: int | None = None
    ) -> EventSourceResponse:
        _state_or_404(task_id)
        last_event_id = request.headers.get("last-event-id")
        if after is not None:
            start_seq = after
        elif last_event_id is not None:
            try:
                start_seq = int(last_event_id)
            except ValueError:
                raise HTTPException(
                    status_code=400, detail="Last-Event-ID header must be an integer"
                ) from None
        else:
            start_seq = 0
        if start_seq < 0:
            raise HTTPException(status_code=400, detail="event sequence must be non-negative")
        queue = bus.subscribe(task_id)

        async def generator() -> AsyncIterator[dict[str, str]]:
            sent = start_seq
            try:
                for event in bus.events_after(task_id, start_seq):
                    yield _sse_event(event)
                    sent = event.seq
                    if event.type in TERMINAL_EVENT_TYPES:
                        return
                history = bus.history(task_id)
                if history and history[-1].type in TERMINAL_EVENT_TYPES:
                    return
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield {"comment": "ping"}
                        continue
                    if event.seq <= sent:
                        continue
                    yield _sse_event(event)
                    sent = event.seq
                    if event.type in TERMINAL_EVENT_TYPES:
                        return
            finally:
                bus.unsubscribe(task_id, queue)

        return EventSourceResponse(generator())

    dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
