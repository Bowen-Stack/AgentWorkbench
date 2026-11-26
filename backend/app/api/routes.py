"""HTTP 路由适配（ARCH-02）：薄处理器，业务逻辑全部在 TaskService.

按资源拆分注册函数：任务生命周期 / SSE 事件流 / 统计与健康检查。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.api.service import TaskConflict, TaskNotFound, TaskService
from app.core.bus import MessageBus
from app.core.models import TERMINAL_EVENT_TYPES, AgentEvent, Task
from app.core.state import State


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=32_768)
    mode: Literal["run", "research"] = "run"


class ApprovalDecision(BaseModel):
    approvalId: str
    decision: Literal["approve", "reject"]


def _state_or_404(service: TaskService, task_id: str) -> State:
    try:
        return service.get(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


def _sse_event(event: AgentEvent) -> dict[str, str]:
    return {"event": event.type.value, "id": str(event.seq), "data": event.model_dump_json()}


def register_task_routes(app: FastAPI, service: TaskService) -> None:
    @app.post("/api/v1/tasks", status_code=201, response_model=Task)
    async def create_task(body: TaskCreate) -> Task:
        return await service.create(body.title, body.goal, body.mode)

    @app.get("/api/v1/tasks", response_model=list[Task])
    async def list_tasks() -> list[Task]:
        return await service.list()

    @app.get("/api/v1/tasks/{task_id}", response_model=Task)
    async def get_task(task_id: str) -> Task:
        return _state_or_404(service, task_id).task

    @app.post("/api/v1/tasks/{task_id}/start", response_model=Task)
    async def start_task(task_id: str) -> Task:
        try:
            return await service.start(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/v1/tasks/{task_id}/resume", response_model=Task)
    async def resume_task(task_id: str) -> Task:
        """FUNC-04：续跑 interrupted 任务，已完成子任务不重跑."""
        try:
            return await service.resume(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/v1/tasks/{task_id}/approve")
    async def approve(task_id: str, body: ApprovalDecision) -> dict[str, str]:
        _state_or_404(service, task_id)
        ok = service.approve(task_id, body.approvalId, body.decision == "approve")
        if not ok:
            raise HTTPException(status_code=404, detail="no matching pending approval")
        return {"status": "ok"}

    @app.post("/api/v1/tasks/{task_id}/cancel", status_code=202)
    async def cancel_task(task_id: str) -> dict[str, str]:
        try:
            service.cancel(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"status": "cancelling"}

    @app.get("/api/v1/tasks/{task_id}/report")
    async def get_report(task_id: str) -> dict[str, str]:
        try:
            markdown = service.report(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return {"task_id": task_id, "markdown": markdown}


def register_event_routes(app: FastAPI, service: TaskService, bus: MessageBus) -> None:
    @app.get("/api/v1/tasks/{task_id}/events")
    async def stream_events(
        task_id: str, request: Request, after: int | None = None
    ) -> EventSourceResponse:
        _state_or_404(service, task_id)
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
                history = bus.history(task_id)
                last_seq = history[-1].seq if history else None
                for event in bus.events_after(task_id, start_seq):
                    yield _sse_event(event)
                    sent = event.seq
                    # resume 后历史中段可能有旧的终态事件；只有末尾终态才结束回放
                    if event.type in TERMINAL_EVENT_TYPES and event.seq == last_seq:
                        return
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


def register_misc_routes(app: FastAPI, service: TaskService) -> None:
    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> PlainTextResponse:
        return PlainTextResponse(service.metrics())

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/stats")
    async def stats() -> dict[str, Any]:
        return service.stats()
