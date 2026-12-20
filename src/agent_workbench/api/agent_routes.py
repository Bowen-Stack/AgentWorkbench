"""自定义 Agent 管理路由：薄 HTTP 适配层，业务逻辑在 AgentService."""

from __future__ import annotations

from typing import Annotated, Any, NoReturn

from fastapi import Depends, FastAPI, HTTPException
from sse_starlette.sse import EventSourceResponse

from agent_workbench.api.agent_service import (
    AgentConflict,
    AgentCopyBody,
    AgentCreateBody,
    AgentImportBody,
    AgentNotFound,
    AgentPublishBody,
    AgentRollbackBody,
    AgentService,
    AgentValidationError,
    DryRunApprovalBody,
    DryRunBody,
)
from agent_workbench.api.auth import Principal, get_principal
from agent_workbench.core.models import (
    AgentContent,
    AgentDetail,
    AgentListResponse,
    AgentRuntimeInfo,
    AgentToolInfo,
)


def _raise_http(exc: Exception) -> NoReturn:
    if isinstance(exc, AgentNotFound):
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if isinstance(exc, AgentConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if isinstance(exc, AgentValidationError):
        raise HTTPException(status_code=422, detail=str(exc)) from None
    raise exc


def register_agent_routes(app: FastAPI, service: AgentService) -> None:

    @app.get("/api/v1/agents", response_model=AgentListResponse)
    async def list_agents(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentListResponse:
        return await service.list_agents(principal.user_id)

    @app.get("/api/v1/agents/tools", response_model=list[AgentToolInfo])
    async def list_agent_tools(
        _principal: Annotated[Principal, Depends(get_principal)],
    ) -> list[AgentToolInfo]:
        return await service.list_tools()

    @app.get("/api/v1/agents/runtime", response_model=AgentRuntimeInfo)
    async def agent_runtime(
        _principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentRuntimeInfo:
        return AgentRuntimeInfo.model_validate(service.runtime_info())

    @app.post("/api/v1/agents/import", response_model=AgentDetail, status_code=201)
    async def import_agent(
        body: AgentImportBody,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentDetail:
        try:
            return await service.import_agent(body, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.post("/api/v1/agents", response_model=AgentDetail, status_code=201)
    async def create_agent(
        body: AgentCreateBody,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentDetail:
        try:
            return await service.create_agent(body, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.get("/api/v1/agents/{agent_id}", response_model=AgentDetail)
    async def get_agent(
        agent_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentDetail:
        try:
            return await service.get_agent(agent_id, principal.user_id)
        except AgentNotFound as exc:
            _raise_http(exc)

    @app.put("/api/v1/agents/{agent_id}", response_model=AgentDetail)
    async def update_agent(
        agent_id: str,
        body: AgentContent,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentDetail:
        try:
            return await service.update_agent(agent_id, body, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.post("/api/v1/agents/{agent_id}/publish", response_model=AgentDetail)
    async def publish_agent(
        agent_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
        body: AgentPublishBody | None = None,
    ) -> AgentDetail:
        try:
            return await service.publish_agent(
                agent_id,
                body.version_id if body is not None else None,
                principal.user_id,
            )
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.post("/api/v1/agents/{agent_id}/rollback", response_model=AgentDetail)
    async def rollback_agent(
        agent_id: str,
        body: AgentRollbackBody,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AgentDetail:
        try:
            return await service.rollback_agent(agent_id, body.version, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.post("/api/v1/agents/{agent_id}/copy", response_model=AgentDetail, status_code=201)
    async def copy_agent(
        agent_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
        body: AgentCopyBody | None = None,
    ) -> AgentDetail:
        try:
            return await service.copy_agent(
                agent_id, body.name if body is not None else None, principal.user_id
            )
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.delete("/api/v1/agents/{agent_id}")
    async def delete_agent(
        agent_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        try:
            await service.delete_agent(agent_id, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)
        return {"status": "deleted", "agent_id": agent_id}

    @app.get("/api/v1/agents/{agent_id}/export")
    async def export_agent(
        agent_id: str,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, Any]:
        try:
            return await service.export_agent(agent_id, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)

    @app.post("/api/v1/agents/{agent_id}/dry-run")
    async def dry_run_agent(
        agent_id: str,
        body: DryRunBody,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> EventSourceResponse:
        try:
            snapshot, content = await service.prepare_dry_run(agent_id, body, principal.user_id)
        except (AgentNotFound, AgentConflict, AgentValidationError) as exc:
            _raise_http(exc)
        return EventSourceResponse(
            service.stream_dry_run(snapshot, content, body, principal.user_id)
        )

    @app.post("/api/v1/agents/{agent_id}/dry-run/{run_id}/approve")
    async def approve_dry_run(
        agent_id: str,
        run_id: str,
        body: DryRunApprovalBody,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> dict[str, str]:
        approved = await service.approve_dry_run(
            agent_id,
            run_id,
            body.approvalId,
            body.decision == "approve",
            owner_id=principal.user_id,
            operator=principal.operator,
        )
        if not approved:
            raise HTTPException(status_code=404, detail="no matching pending dry-run approval")
        return {"status": "ok"}
