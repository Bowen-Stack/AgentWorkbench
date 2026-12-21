"""HTTP 路由适配：薄处理器，业务逻辑全部在 TaskService.

按资源拆分注册函数：任务生命周期 / SSE 事件流 / 统计与健康检查。
任务分页/过滤 + DELETE（仅终态）；/livez 与 /readyz 分离。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from agent_workbench.api.agent_service import AgentNotFound, AgentValidationError
from agent_workbench.api.auth import Principal, get_principal, require_admin
from agent_workbench.api.service import (
    MemoryNamespaceError,
    TaskConflict,
    TaskLaunchError,
    TaskNotFound,
    TaskService,
)
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    TERMINAL_EVENT_TYPES,
    AgentEvent,
    EventType,
    Task,
    TaskStatus,
)
from agent_workbench.core.state import State
from agent_workbench.security.redact import redact_event_payload


class RoleAgentRef(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    version: int | None = Field(default=None, ge=1)


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=32_768)
    mode: Literal["run", "research"] = "run"
    # 单 Agent 模式使用的自定义 Agent（不指定 = 平台默认行为）
    agent_id: str | None = Field(default=None, max_length=64)
    agent_version: int | None = Field(default=None, ge=1)
    # 多 Agent 研究模式按工作角色替换自定义 Agent（supervisor 保持不变）
    role_agents: dict[Literal["researcher", "coder", "reviewer"], RoleAgentRef] | None = None


class ApprovalDecision(BaseModel):
    # operator 不再由调用方提交——只允许服务端从认证主体推导，
    # 多出的字段（如伪造的 operator）直接 422，避免审计记录被请求体覆盖。
    model_config = ConfigDict(extra="forbid")

    approvalId: str
    decision: Literal["approve", "reject"]


def _state_or_404(service: TaskService, task_id: str, owner_id: str | None = None) -> State:
    try:
        return service.get(task_id, owner_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


def _render_sse_event(event: AgentEvent) -> dict[str, str]:
    # SSE 实时通道同样脱敏，避免密钥经 TOOL_CALLED.arguments / AGENT_STREAM.delta
    # 绕过落盘脱敏链明文推送到浏览器（落盘口径见 bus._writer 的 redact_storage_payload）。
    safe = event.model_copy(update={"payload": redact_event_payload(event.payload)})
    return {"event": safe.type.value, "id": str(safe.seq), "data": safe.model_dump_json()}


async def _sse_event(event: AgentEvent) -> dict[str, str]:
    # 审计事件可能携带大工具结果：脱敏与大对象序列化放到线程中执行；
    # token 级 stream 增量很小，直接渲染避免每 token 一次线程切换。
    if event.type is EventType.AGENT_STREAM:
        return _render_sse_event(event)
    return await asyncio.to_thread(_render_sse_event, event)


def register_task_routes(app: FastAPI, service: TaskService) -> None:  # noqa: PLR0915
    @app.post("/api/v1/tasks", status_code=201, response_model=Task)
    async def create_task(
        body: TaskCreate,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Task:
        role_agents = (
            {role: (ref.agent_id, ref.version) for role, ref in body.role_agents.items()}
            if body.role_agents
            else None
        )
        try:
            return await service.create(
                body.title,
                body.goal,
                body.mode,
                agent_id=body.agent_id,
                agent_version=body.agent_version,
                role_agents=role_agents,
                owner_id=principal.user_id,
            )
        except AgentNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except AgentValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/api/v1/tasks", response_model=list[Task])
    async def list_tasks(  # noqa: PLR0913, PLR0917 -- 列表过滤参数
        principal: Annotated[Principal, Depends(get_principal)],
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        status: TaskStatus | None = None,
        mode: Literal["run", "research"] | None = None,
        sort: Literal["created_asc", "created_desc"] = "created_asc",
    ) -> list[Task]:
        return await service.list_tasks(
            limit=limit,
            offset=offset,
            status=status,
            mode=mode,
            sort=sort,
            owner_id=principal.user_id,
        )

    @app.get("/api/v1/tasks/{task_id}", response_model=Task)
    async def get_task(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Task:
        return _state_or_404(service, task_id, principal.user_id).task

    @app.delete("/api/v1/tasks/{task_id}")
    async def delete_task(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        """终态/中断/待启动任务可删；DB 行、产物目录、长期记忆与内存状态一并清除."""
        try:
            await service.delete(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"status": "deleted", "task_id": task_id}

    @app.post("/api/v1/tasks/{task_id}/start", response_model=Task)
    async def start_task(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Task:
        try:
            return await service.start(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except TaskLaunchError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.post("/api/v1/tasks/{task_id}/resume", response_model=Task)
    async def resume_task(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> Task:
        """续跑 interrupted 任务，已完成子任务不重跑."""
        try:
            return await service.resume(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except TaskLaunchError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    @app.post("/api/v1/tasks/{task_id}/approve")
    async def approve(
        task_id: str,
        body: ApprovalDecision,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        _state_or_404(service, task_id, principal.user_id)
        try:
            ok = await service.approve(
                task_id,
                body.approvalId,
                body.decision == "approve",
                owner_id=principal.user_id,
                operator=principal.operator,
            )
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        if not ok:
            raise HTTPException(status_code=404, detail="no matching pending approval")
        return {"status": "ok"}

    @app.post("/api/v1/tasks/{task_id}/cancel", status_code=202)
    async def cancel_task(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        try:
            service.cancel(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except TaskConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"status": "cancelling"}


class GcRequest(BaseModel):
    retention_days: int | None = Field(default=None, ge=1)


def register_admin_routes(app: FastAPI, service: TaskService) -> None:
    @app.post("/api/v1/admin/gc")
    async def gc(
        _principal: Annotated[Principal, Depends(require_admin)],
        body: GcRequest | None = None,
    ) -> dict[str, Any]:
        """按保留天数清理超期终态任务；开启用户体系后仅管理员可调用."""
        return await service.gc(retention_days=body.retention_days if body else None)

    @app.get("/api/v1/memories/namespaces")
    async def list_memory_namespaces(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> list[dict[str, Any]]:
        """列出当前用户的自定义 Agent 已启用的独立记忆命名空间及所属 Agent."""
        return await service.list_memory_namespaces(principal.user_id)

    @app.get("/api/v1/memories")
    async def list_memories(
        principal: Annotated[Principal, Depends(get_principal)],
        namespace: str | None = Query(default=None, max_length=64),
    ) -> list[dict[str, Any]]:
        """查看当前用户的长期记忆条目；默认命名空间，或通过 namespace 查看指定 Agent 命名空间."""
        try:
            return await service.list_memories(namespace, principal.user_id)
        except MemoryNamespaceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.delete("/api/v1/memories")
    async def clear_memories(
        principal: Annotated[Principal, Depends(get_principal)],
        namespace: str | None = Query(default=None, max_length=64),
    ) -> dict[str, Any]:
        """清空当前用户在指定命名空间下的全部长期记忆（默认命名空间或指定 Agent 命名空间）."""
        try:
            deleted = await service.clear_memories(namespace, principal.user_id)
        except MemoryNamespaceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"status": "cleared", "deleted": deleted}

    @app.delete("/api/v1/memories/{memory_id}")
    async def delete_memory(
        memory_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
        namespace: str | None = Query(default=None, max_length=64),
    ) -> dict[str, str]:
        """删除当前用户的一条长期记忆（仅限默认命名空间或指定 Agent 命名空间内的条目）."""
        try:
            deleted = await service.delete_memory(memory_id, namespace, principal.user_id)
        except MemoryNamespaceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not deleted:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"status": "deleted", "memory_id": memory_id}


def register_output_routes(app: FastAPI, service: TaskService) -> None:
    @app.get("/api/v1/tasks/{task_id}/report")
    async def get_report(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        try:
            markdown = service.report(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return {"task_id": task_id, "markdown": markdown}

    @app.get("/api/v1/tasks/{task_id}/result")
    async def get_result(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, Any]:
        try:
            return service.result(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None

    @app.get("/api/v1/tasks/{task_id}/trace")
    async def get_trace(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> FileResponse:
        try:
            path = service.trace(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        return FileResponse(
            path, media_type="application/x-ndjson", filename=f"{task_id}-trace.jsonl"
        )

    @app.get("/api/v1/tasks/{task_id}/replay")
    async def get_replay(
        task_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, Any]:
        """按任务导出可审计执行步骤（模型调用/工具调用的时间、耗时、token）."""
        try:
            return await service.replay_steps(task_id, principal.user_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None


def register_event_routes(  # noqa: PLR0915 -- SSE 路由组装集中在一处
    app: FastAPI, service: TaskService, bus: MessageBus
) -> None:
    # 单用户 SSE 连接计数（配合 bus 的全局 max_sse_connections 上限）
    _sse_settings = app.state.settings
    _sse_per_user: dict[str, int] = {}
    _max_sse_per_user = _sse_settings.max_sse_connections_per_user

    @app.get("/api/v1/tasks/{task_id}/events")
    async def stream_events(  # noqa: PLR0915 -- SSE 入口参数与校验集中
        task_id: str,
        request: Request,
        principal: Annotated[Principal, Depends(get_principal)],
        after: int | None = None,
        run: int | None = None,
    ) -> EventSourceResponse:
        _state_or_404(service, task_id, principal.user_id)
        if run is not None and run < 1:
            raise HTTPException(status_code=400, detail="run number must be a positive integer")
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

        async def generator() -> AsyncIterator[dict[str, str]]:  # noqa: PLR0912
            sent = start_seq
            uid = principal.user_id
            # 单用户连接上限，超限返回错误事件并结束
            if _sse_per_user.get(uid, 0) >= _max_sse_per_user:
                yield {"event": "error", "data": "too many concurrent event streams"}
                return
            _sse_per_user[uid] = _sse_per_user.get(uid, 0) + 1
            # 订阅放进生成器内部，整个生命周期都在 try/finally 保护下，
            # 任何时点被取消都保证 unsubscribe。
            try:
                queue = bus.subscribe(task_id)
            except RuntimeError as exc:
                _sse_per_user[uid] -= 1
                if _sse_per_user[uid] <= 0:
                    _sse_per_user.pop(uid, None)
                yield {"event": "error", "data": str(exc)}
                return
            try:
                # 回放超出内存保留窗口时由服务层读 EventStore
                replayed = await service.replay(
                    task_id, start_seq, run=run, owner_id=principal.user_id
                )
                retained = bus.history(task_id, run=run)
                seqs = [e.seq for e in replayed]
                if retained:
                    seqs.append(retained[-1].seq)
                last_seq = max(seqs) if seqs else None
                for event in replayed:
                    yield await _sse_event(event)
                    sent = event.seq
                    # resume 后历史中段可能有旧的终态事件；只有当前运行末尾终态才结束回放
                    if event.type in TERMINAL_EVENT_TYPES and event.seq == last_seq:
                        return
                if retained and retained[-1].type in TERMINAL_EVENT_TYPES:
                    return
                # 中断任务（无活跃 runner）不会再有新事件：回放完历史即关闭流，
                # 客户端续跑时重新连接。终端任务已由上面的终态事件分支收口。
                if service.get(
                    task_id, principal.user_id
                ).task.status is TaskStatus.INTERRUPTED and not service.is_running(task_id):
                    return
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        yield {"comment": "ping"}
                        continue
                    if run is not None and event.run != run:
                        continue
                    if event.seq <= sent:
                        continue
                    # M9：检测序号缺口（慢客户端被丢事件），先从 EventStore 补发缺失区间
                    if event.seq > sent + 1:
                        missing = await service.replay(
                            task_id, sent, run=run, owner_id=principal.user_id
                        )
                        for backfill in missing:
                            if sent < backfill.seq < event.seq:
                                yield await _sse_event(backfill)
                                sent = backfill.seq
                    yield await _sse_event(event)
                    sent = event.seq
                    if event.type in TERMINAL_EVENT_TYPES:
                        return
            finally:
                bus.unsubscribe(task_id, queue)
                _sse_per_user[uid] -= 1
                if _sse_per_user[uid] <= 0:
                    _sse_per_user.pop(uid, None)

        return EventSourceResponse(generator())


def register_misc_routes(app: FastAPI, service: TaskService) -> None:
    settings = app.state.settings

    def _global_view(principal: Principal) -> bool:
        return not settings.auth_enabled or principal.is_admin

    @app.get("/metrics", include_in_schema=False)
    async def metrics(
        principal: Annotated[Principal, Depends(require_admin)],
    ) -> PlainTextResponse:
        # /metrics 暴露进程级全局指标（SSE 连接数、排队数、事件写入健康、
        # 全局任务/token 等），非管理员不得访问。此前用 get_principal + global_view
        # 只按任务过滤，但 sse_connections/queued/event_write 等进程级指标仍会泄漏全局
        # 信息，与 README「普通用户看不到全局指标」矛盾。改为仅管理员可见。
        return PlainTextResponse(
            service.metrics(principal.user_id, global_view=True)
        )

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
    async def stats(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, Any]:
        return service.stats(principal.user_id, global_view=_global_view(principal))
