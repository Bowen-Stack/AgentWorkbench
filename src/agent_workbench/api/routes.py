"""HTTP 路由适配：薄处理器，业务逻辑全部在 TaskService.

按资源拆分注册函数：任务生命周期 / SSE 事件流 / 统计与健康检查。
任务分页/过滤 + DELETE（仅终态）；/livez 与 /readyz 分离。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from agent_workbench.api.service import TaskConflict, TaskNotFound, TaskService
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import TERMINAL_EVENT_TYPES, AgentEvent, Task, TaskStatus
from agent_workbench.core.state import State
from agent_workbench.security.redact import redact_event_payload


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=32_768)
    mode: Literal["run", "research"] = "run"


class ApprovalDecision(BaseModel):
    approvalId: str
    decision: Literal["approve", "reject"]
    # 单用户阶段允许显式操作者标识；缺省由 API 认证主体/本地用户填充。
    operator: str | None = Field(default=None, min_length=1, max_length=128)


def _state_or_404(service: TaskService, task_id: str) -> State:
    try:
        return service.get(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


def _sse_event(event: AgentEvent) -> dict[str, str]:
    # SSE 实时通道同样脱敏，避免密钥经 TOOL_CALLED.arguments / AGENT_STREAM.delta
    # 绕过落盘脱敏链明文推送到浏览器（落盘口径见 bus._writer 的 redact_storage_payload）。
    safe = event.model_copy(update={"payload": redact_event_payload(event.payload)})
    return {"event": safe.type.value, "id": str(safe.seq), "data": safe.model_dump_json()}


def register_task_routes(app: FastAPI, service: TaskService) -> None:
    @app.post("/api/v1/tasks", status_code=201, response_model=Task)
    async def create_task(body: TaskCreate) -> Task:
        return await service.create(body.title, body.goal, body.mode)

    @app.get("/api/v1/tasks", response_model=list[Task])
    async def list_tasks(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        status: TaskStatus | None = None,
    ) -> list[Task]:
        return await service.list_tasks(limit=limit, offset=offset, status=status)

    @app.get("/api/v1/tasks/{task_id}", response_model=Task)
    async def get_task(task_id: str) -> Task:
        return _state_or_404(service, task_id).task

    @app.delete("/api/v1/tasks/{task_id}")
    async def delete_task(task_id: str) -> dict[str, str]:
        """仅终态任务可删；DB 行 + 内存状态清除，磁盘产物保留（gc 负责超期清理）."""
        try:
            await service.delete(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"status": "deleted", "task_id": task_id}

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
        """续跑 interrupted 任务，已完成子任务不重跑."""
        try:
            return await service.resume(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @app.post("/api/v1/tasks/{task_id}/approve")
    async def approve(task_id: str, body: ApprovalDecision) -> dict[str, str]:
        _state_or_404(service, task_id)
        operator = body.operator or (
            "api-key" if service._c.settings.api_key is not None else "local-user"
        )
        ok = service.approve(
            task_id, body.approvalId, body.decision == "approve", operator=operator
        )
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


class GcRequest(BaseModel):
    retention_days: int | None = Field(default=None, ge=1)


def register_admin_routes(app: FastAPI, service: TaskService) -> None:
    @app.post("/api/v1/admin/gc")
    async def gc(body: GcRequest | None = None) -> dict[str, Any]:
        """按保留天数清理超期终态任务；受 API key 保护（同 /api/ 前缀）."""
        return await service.gc(retention_days=body.retention_days if body else None)


def register_output_routes(app: FastAPI, service: TaskService) -> None:
    @app.get("/api/v1/tasks/{task_id}/report")
    async def get_report(task_id: str) -> dict[str, str]:
        try:
            markdown = service.report(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return {"task_id": task_id, "markdown": markdown}

    @app.get("/api/v1/tasks/{task_id}/result")
    async def get_result(task_id: str) -> dict[str, Any]:
        try:
            return service.result(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @app.get("/api/v1/tasks/{task_id}/trace")
    async def get_trace(task_id: str) -> FileResponse:
        try:
            path = service.trace(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return FileResponse(
            path, media_type="application/x-ndjson", filename=f"{task_id}-trace.jsonl"
        )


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

        async def generator() -> AsyncIterator[dict[str, str]]:
            sent = start_seq
            # 订阅放进生成器内部，整个生命周期都在 try/finally 保护下，
            # 任何时点被取消都保证 unsubscribe。
            queue = bus.subscribe(task_id)
            try:
                # 回放超出内存保留窗口时由服务层读 EventStore
                replayed = await service.replay(task_id, start_seq)
                retained = bus.history(task_id)
                last_seq = retained[-1].seq if retained else None
                if replayed and (last_seq is None or replayed[-1].seq > last_seq):
                    last_seq = replayed[-1].seq
                for event in replayed:
                    yield _sse_event(event)
                    sent = event.seq
                    # resume 后历史中段可能有旧的终态事件；只有末尾终态才结束回放
                    if event.type in TERMINAL_EVENT_TYPES and event.seq == last_seq:
                        return
                if retained and retained[-1].type in TERMINAL_EVENT_TYPES:
                    return
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield {"comment": "ping"}
                        continue
                    if event.seq <= sent:
                        continue
                    # M9：检测序号缺口（慢客户端被丢事件），先从 EventStore 补发缺失区间
                    if event.seq > sent + 1:
                        missing = await service.replay(task_id, sent)
                        for backfill in missing:
                            if sent < backfill.seq < event.seq:
                                yield _sse_event(backfill)
                                sent = backfill.seq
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

    @app.get("/livez")
    async def livez() -> dict[str, str]:
        """进程存活探针——能响应即存活，不检查任何依赖."""
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        """依赖就绪探针——DB 可写 + 总线 writer 存活；失败返回 503."""
        report = await service.readyz()
        return JSONResponse(report, status_code=200 if report["status"] == "ready" else 503)

    @app.get("/api/v1/stats")
    async def stats() -> dict[str, Any]:
        return service.stats()
