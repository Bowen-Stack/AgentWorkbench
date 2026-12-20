"""AgentService：自定义 Agent 定义的版本管理、校验、导入导出与流式试运行.

版本语义：
- 每次保存草稿生成一个新的草稿版本，旧的活动草稿标记为 superseded；
- 已发布版本不可修改；发布将当前草稿固化为 published；
- 回滚以历史版本内容创建一个新的 published 版本（不改写历史）；
- 删除被运行中任务引用的定义返回冲突；内置预设只读。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent_workbench.agents.custom import (
    agent_ref,
    compose_custom_system_prompt,
    effective_settings,
    resolve_model_provider,
)
from agent_workbench.agents.presets import (
    PRESET_ORDER,
    is_preset_id,
    preset_content,
    preset_detail,
    preset_version,
    role_from_preset_id,
)
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import Orchestrator
from agent_workbench.core.models import (
    AgentContent,
    AgentDetail,
    AgentListResponse,
    AgentSnapshot,
    AgentSpec,
    AgentSummary,
    AgentToolInfo,
    AgentVersion,
    AgentVersionStatus,
    Message,
    Task,
    utcnow,
)
from agent_workbench.core.state import State
from agent_workbench.security.redact import redact_event_payload

if TYPE_CHECKING:
    from agent_workbench.api.container import AppContainer

logger = structlog.get_logger()

EXPORT_FORMAT: Literal["agent-workbench.agent/v1"] = "agent-workbench.agent/v1"
_NAME_MAX = 80
_HISTORY_MAX = 20
_DRY_RUN_PING_S = 15.0


class AgentError(Exception):
    """Agent 定义业务错误基类."""


class AgentNotFound(AgentError):
    pass


class AgentConflict(AgentError):
    pass


class AgentValidationError(AgentError):
    pass


class AgentCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    icon: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=32)
    spec: AgentSpec | None = None
    preset_id: str | None = None


class AgentPublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str | None = None


class AgentRollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)


class AgentCopyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)


class AgentImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["agent-workbench.agent/v1"] = EXPORT_FORMAT
    agent: AgentContent


class DryRunMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=32_768)


class DryRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=32_768)
    history: list[DryRunMessage] = Field(default_factory=list, max_length=_HISTORY_MAX)
    version_id: str | None = None
    version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _one_version_selector(self) -> DryRunBody:
        if self.version_id is not None and self.version is not None:
            raise ValueError("use either version_id or version, not both")
        return self


class DryRunApprovalBody(BaseModel):
    """试运行中的高风险工具审批决策（operator 由服务端推导，不接受客户端自报）."""

    model_config = ConfigDict(extra="forbid")

    approvalId: str = Field(min_length=1, max_length=128)
    decision: Literal["approve", "reject"]


@dataclass
class _DryRunSession:
    """一次进行中的试运行：仅保留在内存里的审批门与后台 runner 引用."""

    agent_id: str
    gate: ApprovalGate
    runner: asyncio.Task[State] | None = None


def _detail_to_summary(detail: AgentDetail) -> AgentSummary:
    return AgentSummary.model_validate(
        detail.model_dump(exclude={"published", "draft", "versions"})
    )


class AgentService:
    def __init__(self, container: AppContainer) -> None:
        self._c = container
        # 试运行任务 id (dryrun-*) -> 会话：审批决定通过新接口写入对应 gate，
        # 不落任务/事件/记忆库；流结束后移除。
        self._dry_runs: dict[str, _DryRunSession] = {}

    @property
    def _repository(self) -> Any:
        return self._c.agent_repository

    def _preset_details(self) -> list[AgentDetail]:
        return [preset_detail(role, self._c.registry) for role in PRESET_ORDER]

    # ---- 查询 ----

    async def list_agents(self) -> AgentListResponse:
        presets = [_detail_to_summary(detail) for detail in self._preset_details()]
        custom: list[AgentSummary] = []
        for row in await self._repository.list_definitions():
            versions = await self._repository.list_versions(row.id)
            custom.append(_detail_to_summary(self._detail_from(row, versions)))
        return AgentListResponse(presets=presets, custom=custom)

    async def get_agent(self, agent_id: str) -> AgentDetail:
        role = role_from_preset_id(agent_id)
        if role is not None:
            return preset_detail(role, self._c.registry)
        row = await self._repository.get_definition(agent_id)
        if row is None:
            raise AgentNotFound("agent not found")
        versions = await self._repository.list_versions(agent_id)
        return self._detail_from(row, versions)

    async def list_tools(self) -> list[AgentToolInfo]:
        tools = sorted(self._c.registry.all_tools(), key=lambda tool: tool.name)
        return [
            AgentToolInfo(
                name=tool.name,
                description=tool.description,
                risk=tool.risk,
                category=tool.name.split(".", 1)[0],
                custom_accessible=tool.custom_accessible,
            )
            for tool in tools
        ]

    def runtime_info(self) -> dict[str, Any]:
        settings = self._c.settings
        return {
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "providers": [settings.llm_provider],
            "mock_mode": settings.llm_api_key is None and settings.llm_mode != "replay",
        }

    def _detail_from(self, row: Any, versions: list[AgentVersion]) -> AgentDetail:
        ordered = sorted(versions, key=lambda version: version.version, reverse=True)
        published = next(
            (version for version in ordered if version.id == row.published_version_id), None
        )
        draft = next(
            (version for version in ordered if version.status is AgentVersionStatus.DRAFT), None
        )
        current = draft or published or (ordered[0] if ordered else None)
        if current is None:
            raise AgentNotFound("agent has no versions")
        content = current.content
        return AgentDetail(
            id=row.id,
            name=content.name,
            description=content.description,
            icon=content.icon,
            category=content.category,
            builtin=False,
            preset_role=None,
            published_version=published.version if published is not None else None,
            published_version_id=published.id if published is not None else None,
            latest_version=ordered[0].version if ordered else 0,
            draft_version=draft.version if draft is not None else None,
            has_unpublished_changes=draft is not None,
            created_at=row.created_at,
            updated_at=row.updated_at,
            published=published,
            draft=draft,
            versions=ordered,
        )

    # ---- 校验 ----

    def _validate_content(self, content: AgentContent) -> None:
        unknown: list[str] = []
        forbidden: list[str] = []
        for name in content.spec.tools:
            tool = self._c.registry.get(name)
            if tool is None:
                unknown.append(name)
            elif not tool.custom_accessible:
                forbidden.append(name)
        if unknown:
            raise AgentValidationError(f"unknown tool(s): {', '.join(sorted(unknown))}")
        if forbidden:
            raise AgentValidationError(
                f"tool(s) not open to custom agents: {', '.join(sorted(forbidden))}"
            )
        try:
            resolve_model_provider(content.spec.model, self._c.settings)
        except ValueError as exc:
            raise AgentValidationError(str(exc)) from exc

    @staticmethod
    def _content_from_parts(  # noqa: PLR0913 -- 创建请求的可选覆盖字段
        *,
        base: AgentContent | None,
        name: str | None,
        description: str | None,
        icon: str | None,
        category: str | None,
        spec: AgentSpec | None,
    ) -> AgentContent:
        payload: dict[str, Any] = base.model_dump() if base is not None else {}
        if name is not None:
            payload["name"] = name
        if description is not None:
            payload["description"] = description
        if icon is not None:
            payload["icon"] = icon
        if category is not None:
            payload["category"] = category
        if spec is not None:
            payload["spec"] = spec.model_dump()
        if "name" not in payload or "spec" not in payload:
            raise AgentValidationError("name and spec are required")
        try:
            return AgentContent.model_validate(payload)
        except ValidationError as exc:
            raise AgentValidationError(str(exc)) from exc

    # ---- 写操作 ----

    async def create_agent(self, body: AgentCreateBody) -> AgentDetail:
        base: AgentContent | None = None
        source_preset: str | None = None
        if body.preset_id is not None:
            role = role_from_preset_id(body.preset_id)
            if role is None:
                raise AgentNotFound("preset not found")
            base = preset_content(role, self._c.registry)
            source_preset = body.preset_id
        content = self._content_from_parts(
            base=base,
            name=body.name,
            description=body.description,
            icon=body.icon,
            category=body.category,
            spec=body.spec,
        )
        self._validate_content(content)
        agent_id = uuid4().hex
        await self._repository.create(agent_id, content, source_preset_id=source_preset)
        return await self.get_agent(agent_id)

    async def update_agent(self, agent_id: str, content: AgentContent) -> AgentDetail:
        if is_preset_id(agent_id):
            raise AgentConflict("built-in preset is read-only; copy it to a custom agent first")
        if await self._repository.get_definition(agent_id) is None:
            raise AgentNotFound("agent not found")
        self._validate_content(content)
        await self._repository.save_draft(agent_id, content)
        return await self.get_agent(agent_id)

    async def publish_agent(self, agent_id: str, version_id: str | None = None) -> AgentDetail:
        if is_preset_id(agent_id):
            raise AgentConflict("built-in preset is read-only")
        if await self._repository.get_definition(agent_id) is None:
            raise AgentNotFound("agent not found")
        versions = await self._repository.list_versions(agent_id)
        if version_id is None:
            draft = next((v for v in versions if v.status is AgentVersionStatus.DRAFT), None)
            if draft is None:
                raise AgentConflict("no draft version to publish")
            version_id = draft.id
        target = next((v for v in versions if v.id == version_id), None)
        if target is None:
            raise AgentNotFound("agent version not found")
        if target.status is not AgentVersionStatus.DRAFT:
            raise AgentConflict(f"version {target.version} is already published or superseded")
        self._validate_content(target.content)
        try:
            await self._repository.publish(agent_id, version_id)
        except ValueError as exc:
            raise AgentConflict(str(exc)) from exc
        return await self.get_agent(agent_id)

    async def rollback_agent(self, agent_id: str, version: int) -> AgentDetail:
        if is_preset_id(agent_id):
            raise AgentConflict("built-in preset is read-only")
        if await self._repository.get_definition(agent_id) is None:
            raise AgentNotFound("agent not found")
        target = await self._repository.get_version(agent_id, version=version)
        if target is None:
            raise AgentNotFound("agent version not found")
        self._validate_content(target.content)
        await self._repository.rollback(agent_id, target)
        return await self.get_agent(agent_id)

    async def copy_agent(self, agent_id: str, name: str | None = None) -> AgentDetail:
        detail = await self.get_agent(agent_id)
        base = detail.draft or detail.published or (detail.versions[0] if detail.versions else None)
        if base is None:
            raise AgentNotFound("agent has no version to copy")
        new_name = (name or f"{detail.name} 副本").strip()
        if len(new_name) > _NAME_MAX:
            new_name = new_name[:_NAME_MAX]
        content = base.content.model_copy(update={"name": new_name})
        self._validate_content(content)
        new_id = uuid4().hex
        source = detail.id if detail.builtin else None
        await self._repository.create(new_id, content, source_preset_id=source)
        return await self.get_agent(new_id)

    async def delete_agent(self, agent_id: str) -> None:
        if is_preset_id(agent_id):
            raise AgentConflict("built-in preset cannot be deleted")
        if await self._repository.get_definition(agent_id) is None:
            raise AgentNotFound("agent not found")
        task_service = getattr(self._c, "service", None)
        running_ids = task_service.running_agent_ids() if task_service is not None else set()
        if agent_id in running_ids:
            raise AgentConflict("agent definition is used by a running task and cannot be deleted")
        await self._repository.delete(agent_id)

    # ---- 导入导出 ----

    async def export_agent(self, agent_id: str) -> dict[str, Any]:
        detail = await self.get_agent(agent_id)
        content = (
            detail.draft.content
            if detail.draft is not None
            else detail.published.content
            if detail.published is not None
            else detail.versions[0].content
        )
        return {
            "format": EXPORT_FORMAT,
            "exported_at": utcnow().isoformat(),
            "agent": content.model_dump(mode="json"),
        }

    async def import_agent(self, body: AgentImportBody) -> AgentDetail:
        self._validate_content(body.agent)
        agent_id = uuid4().hex
        await self._repository.create(agent_id, body.agent)
        return await self.get_agent(agent_id)

    # ---- 任务解析与快照 ----

    async def resolve_snapshot(
        self,
        agent_id: str,
        version: int | None = None,
    ) -> AgentSnapshot:
        if is_preset_id(agent_id):
            raise AgentValidationError(
                "built-in presets cannot be selected directly; copy it to a custom agent first"
            )
        row = await self._repository.get_definition(agent_id)
        if row is None:
            raise AgentNotFound("agent not found")
        if version is None:
            if row.published_version_id is None:
                raise AgentValidationError(f"agent '{row.name}' has no published version")
            target = await self._repository.get_version(
                agent_id, version_id=row.published_version_id
            )
        else:
            target = await self._repository.get_version(agent_id, version=version)
        if target is None:
            raise AgentNotFound("agent version not found")
        if target.status is not AgentVersionStatus.PUBLISHED:
            raise AgentValidationError(
                f"version {target.version} of agent '{row.name}' is not published"
            )
        try:
            resolve_model_provider(target.content.spec.model, self._c.settings)
        except ValueError as exc:
            raise AgentValidationError(str(exc)) from exc
        return self._snapshot(target)

    @staticmethod
    def _snapshot(version: AgentVersion) -> AgentSnapshot:
        content = version.content
        return AgentSnapshot(
            definition_id=version.agent_id,
            version_id=version.id,
            version=version.version,
            name=content.name,
            description=content.description,
            icon=content.icon,
            category=content.category,
            builtin=False,
            preset_role=None,
            spec=content.spec,
        )

    async def _resolve_version_for_dry_run(
        self,
        agent_id: str,
        *,
        version_id: str | None,
        version: int | None,
    ) -> tuple[AgentSnapshot, AgentContent]:
        role = role_from_preset_id(agent_id)
        if role is not None:
            if version_id is not None or (version is not None and version != 1):
                raise AgentNotFound("preset only has version 1")
            preset_version_value = preset_version(role, self._c.registry)
            content = preset_version_value.content
            snapshot = AgentSnapshot(
                definition_id=agent_id,
                version_id=preset_version_value.id,
                version=1,
                name=content.name,
                description=content.description,
                icon=content.icon,
                category=content.category,
                builtin=True,
                preset_role=role,
                spec=content.spec,
            )
            self._validate_content(content)
            return snapshot, content
        row = await self._repository.get_definition(agent_id)
        if row is None:
            raise AgentNotFound("agent not found")
        target: AgentVersion | None
        if version_id is not None:
            target = await self._repository.get_version(agent_id, version_id=version_id)
        elif version is not None:
            target = await self._repository.get_version(agent_id, version=version)
        else:
            versions = await self._repository.list_versions(agent_id)
            target = next(
                (v for v in versions if v.status is AgentVersionStatus.DRAFT),
                None,
            )
            if target is None and row.published_version_id is not None:
                target = next((v for v in versions if v.id == row.published_version_id), None)
            if target is None and versions:
                target = versions[0]
        if target is None:
            raise AgentNotFound("agent version not found")
        self._validate_content(target.content)
        return self._snapshot(target), target.content

    async def prepare_dry_run(
        self, agent_id: str, body: DryRunBody
    ) -> tuple[AgentSnapshot, AgentContent]:
        """解析试运行目标版本（在开始 SSE 响应前校验，便于正确返回 404/422）."""
        return await self._resolve_version_for_dry_run(
            agent_id, version_id=body.version_id, version=body.version
        )

    # ---- 流式试运行 ----

    async def stream_dry_run(
        self,
        snapshot: AgentSnapshot,
        content: AgentContent,
        body: DryRunBody,
    ) -> AsyncIterator[dict[str, str]]:
        settings = self._c.settings
        effective = effective_settings(settings, content.spec.model).model_copy(
            update={
                "max_steps": content.spec.max_steps,
                "budget_tokens": min(settings.budget_tokens, content.spec.token_budget),
                # 试运行支持真实审批：等待人工批准/拒绝，超时后按现有 reject 逻辑跳过工具
                "approval_timeout_action": "reject",
            }
        )
        provider = self._c.provider_factory(effective, "run")
        ephemeral_bus = MessageBus(settings.artifacts_dir)
        gate = ApprovalGate(ephemeral_bus, timeout_s=settings.approval_timeout_s)
        task_id = f"dryrun-{uuid4().hex}"
        task = Task(id=task_id, title="Agent 试运行", goal=body.message, mode="run", agent=snapshot)
        state = State(task=task)
        logical_role = "supervisor"
        system_prompt = compose_custom_system_prompt(content.spec.system_prompt, logical_role)
        initial = [
            Message(role="system", content=system_prompt),
            *[Message(role=item.role, content=item.content) for item in body.history],
            Message(role="user", content=body.message),
        ]
        orchestrator = Orchestrator(
            provider,
            self._c.registry,
            ephemeral_bus,
            effective,
            gate,
            role=logical_role,
            system_prompt=system_prompt,
            allowed_tools=frozenset(content.spec.tools),
            agent_ref=agent_ref(snapshot, "dry_run"),
            initial_messages=initial,
        )
        queue = ephemeral_bus.subscribe(task_id)
        session = _DryRunSession(agent_id=snapshot.definition_id, gate=gate)
        self._dry_runs[task_id] = session
        runner = asyncio.create_task(orchestrator.run(state))
        session.runner = runner
        try:
            while True:
                if queue.empty() and runner.done():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=_DRY_RUN_PING_S)
                except TimeoutError:
                    if runner.done():
                        break
                    yield {"comment": "ping"}
                    continue
                safe = event.model_copy(update={"payload": redact_event_payload(event.payload)})
                yield {
                    "event": safe.type.value,
                    "id": str(safe.seq),
                    "data": safe.model_dump_json(),
                }
                if safe.type.value.startswith("task.") and safe.type.value in {
                    "task.completed",
                    "task.failed",
                    "task.cancelled",
                }:
                    return
            exc = None if runner.cancelled() else runner.exception()
            if exc is not None:
                logger.warning("dry-run runner failed", error=type(exc).__name__)
        finally:
            self._dry_runs.pop(task_id, None)
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await runner
            await gate.discard_task(task_id)
            ephemeral_bus.unsubscribe(task_id, queue)
            ephemeral_bus.forget(task_id)
            if provider is not self._c.shared_provider:
                try:
                    await provider.aclose()
                except Exception:
                    logger.exception("failed to close dry-run provider")

    async def approve_dry_run(
        self, agent_id: str, run_id: str, approval_id: str, approved: bool
    ) -> bool:
        """对指定试运行中的待审批工具调用作出批准/拒绝决定."""
        session = self._dry_runs.get(run_id)
        if session is None or session.agent_id != agent_id:
            return False
        if session.runner is None or session.runner.done():
            return False
        operator = "api-key" if self._c.settings.api_key is not None else "local-user"
        return session.gate.decide(run_id, approval_id, approved, operator=operator)

    async def aclose(self) -> None:
        """关停时取消仍在等待的试运行并清理临时审批状态."""
        sessions = list(self._dry_runs.items())
        self._dry_runs.clear()
        runners: list[asyncio.Task[State]] = []
        for task_id, session in sessions:
            if session.runner is not None and not session.runner.done():
                session.runner.cancel()
                runners.append(session.runner)
            await session.gate.discard_task(task_id)
        if runners:
            await asyncio.gather(*runners, return_exceptions=True)
