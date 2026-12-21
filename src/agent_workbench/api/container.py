"""AppContainer：显式依赖装配，create_app 只保留路由与中间件.

所有长生命周期依赖（总线 / 注册表 / 审批 / checkpoint / 任务仓库 / 事件存储 /
provider）在此创建一次；测试可替换 provider_factory 注入脚本化模型。
"""

from __future__ import annotations

import asyncio
import importlib
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import structlog

from agent_workbench.agents.context import ContextProjector
from agent_workbench.api.agent_service import AgentService
from agent_workbench.api.service import TaskService
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import AgentEvent, EventType
from agent_workbench.llm.factory import build_provider
from agent_workbench.mcp.integration import (
    close_mcp_clients,
    load_mcp_tools,
    parse_mcp_servers,
)
from agent_workbench.memory.checkpoint import CheckpointStore
from agent_workbench.memory.longterm import LongTermMemory
from agent_workbench.memory.persistence import AgentRepository, EventStore, TaskRepository
from agent_workbench.memory.users import UserStore
from agent_workbench.observability.metrics import HTTPMetrics, LLMMetrics, RuntimeHealth
from agent_workbench.security.passwords import hash_password
from agent_workbench.skill.registry import SkillRegistry
from agent_workbench.tools import build_registry

if TYPE_CHECKING:
    from agent_workbench.core.registry import ToolRegistry
    from agent_workbench.llm.provider import LLMProvider
    from agent_workbench.mcp.client import MCPClient
    from agent_workbench.tools.browser.playwright import PlaywrightBrowser

logger = structlog.get_logger()


def _require_optional(module: str, extra: str) -> None:
    """按配置检查可选依赖，缺失时给出明确安装提示."""
    try:
        importlib.import_module(module)
    except ImportError as exc:
        raise RuntimeError(
            f"{module} is required by the current configuration but not installed; "
            f"run: pip install 'agent-workbench[{extra}]'"
        ) from exc


class AppContainer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        if settings.browser_mode == "playwright":
            _require_optional("playwright", "browser")
        if settings.sandbox_mode == "docker":
            _require_optional("docker", "sandbox")
        if settings.otel_enabled:
            _require_optional("opentelemetry.sdk", "otel")
        self.started_at = time.monotonic()
        db_path = settings.state_db or settings.artifacts_dir / "workbench.db"
        self.repository = TaskRepository(db_path)
        self.event_store = EventStore(db_path)
        self.agent_repository = AgentRepository(db_path)
        self.user_store = UserStore(db_path)
        # LLM 每调用延迟/tokens 增量记账；enricher 把同协程最近一次
        # LLM 调用的明细挂到 agent.step 事件载荷（duration_ms / tokens）
        self.llm_metrics = LLMMetrics()
        self.http_metrics = HTTPMetrics()
        self.runtime_health = RuntimeHealth()
        # 事件落库与 trace 共用总线唯一 writer 协程（单写者约定）
        self.bus = MessageBus(
            settings.artifacts_dir,
            event_sink=self.event_store,
            history_limit=settings.history_limit,
            history_max_tasks=settings.history_max_tasks,
            subscriber_queue_size=settings.sse_queue_size,
            max_subscribers=settings.max_sse_connections,
            trace_max_bytes=settings.trace_max_bytes,
            enricher=self._enrich_step_event,
        )
        self.browser: PlaywrightBrowser | None = None
        if settings.browser_mode == "playwright":
            from agent_workbench.tools.browser.playwright import (  # noqa: PLC0415 -- 可选重依赖懒加载
                PlaywrightBrowser,
            )

            self.browser = PlaywrightBrowser(
                settings.browser_headless,
                allowlist=settings.browser_domain_allowlist,
                allowed_ports=settings.browser_allowed_ports,
                runtime_health=self.runtime_health,
            )
        self.registry: ToolRegistry = build_registry(
            settings, self.browser, runtime_health=self.runtime_health
        )
        self.gate = ApprovalGate(self.bus, settings.approval_timeout_s, store=self.repository)
        self.checkpoint = CheckpointStore(settings.checkpoint_db)
        # 长期记忆独立库文件（避免与任务仓库 schema 混用）；
        # 单租户本地部署命名空间为 None，容量上限与 TTL 来自配置
        self.longterm_memory = LongTermMemory(
            settings.artifacts_dir / "longterm_memory.db",
            max_items=settings.memory_max_items,
            ttl_days=settings.memory_ttl_days,
        )
        # H1：Skill 注册表在容器构造时加载（skills_dir 非空时扫描），供 system prompt 增强
        self.skill_registry = SkillRegistry()
        if settings.skills_dir:
            self.skill_registry.load_dir(settings.skills_dir)
        # H1：把已加载 Skill 的知识渲染为增强文本，注入 ContextProjector 的 system prompt
        rendered = self.skill_registry.render_all()
        ContextProjector.skill_text = f"# 已加载技能\n{rendered}" if rendered else ""
        # H1：MCP client 列表（startup 时连接，shutdown 时关闭）
        self.mcp_clients: list[MCPClient] = []
        # 真实模型客户端只建一次；provider_factory 可被测试替换
        self.provider_factory: Callable[[Settings, str], LLMProvider] = build_provider
        self.shared_provider: LLMProvider | None = (
            build_provider(settings, "run") if settings.llm_api_key is not None else None
        )
        self.agent_service = AgentService(self)
        self.service = TaskService(self)

    def _enrich_step_event(self, event: AgentEvent) -> None:
        if event.type is not EventType.AGENT_STEP:
            return
        call = self.llm_metrics.pop_last()
        if call is not None and call.task_id == event.task_id:
            event.payload["duration_ms"] = call.duration_ms
            event.payload["tokens"] = call.tokens
            event.payload["input_tokens"] = call.input_tokens
            event.payload["output_tokens"] = call.output_tokens
            if call.model:
                event.payload["model"] = call.model

    async def startup(self) -> None:
        await self.service.load_persisted()
        if self.settings.auth_enabled:
            await self._bootstrap_auth()
        await self.bus.start()
        # 只有仍有活跃 runner 的任务才恢复待审批项；中断任务的残留审批直接清理
        await self.gate.restore(active_task_ids=self.service.active_task_ids())
        # H1：连接配置的 MCP server，工具注册进 registry（allowed_roles 显式授权）
        if self.settings.mcp_servers.strip():
            servers = parse_mcp_servers(self.settings.mcp_servers)
            # 第三方 MCP 工具默认仅 supervisor 可调用（fail-closed），risk=high 需审批
            self.mcp_clients = await load_mcp_tools(
                self.registry,
                servers,
                allowed_roles=frozenset({"supervisor"}),
            )
        # H3：保留策略随启动调度（延迟 1 分钟首跑，之后每小时一次）
        self.service.start_gc()

    async def _bootstrap_auth(self) -> None:
        """确保用户表已迁移、初始管理员存在，并清理过期会话."""
        await self.user_store.ensure_ready()
        username = self.settings.auth_admin_username
        password = self.settings.auth_admin_password
        if username is not None and password is not None:
            normalized = username.strip().lower()
            existing = await self.user_store.get_by_identifier(normalized)
            if existing is None:
                password_hash = await asyncio.to_thread(hash_password, password.get_secret_value())
                await self.user_store.bootstrap_admin(normalized, password_hash)
                logger.info("bootstrap admin created", username=normalized)
            else:
                await self.user_store.bootstrap_admin(normalized, existing.password_hash)
                logger.info("bootstrap admin ensured", username=normalized)
        await self.user_store.delete_expired_sessions()

    async def shutdown(self) -> None:
        await self.agent_service.aclose()
        await self.service.aclose()
        await self.bus.stop()
        # H1：关闭 MCP client 连接（含 stdio 子进程终止）
        if self.mcp_clients:
            await close_mcp_clients(self.mcp_clients)
            self.mcp_clients = []
        if self.browser is not None:
            await self.browser.close()
        if self.shared_provider is not None:
            await self.shared_provider.aclose()
        # M2：关闭持久层缓存的长连接
        await self.event_store.aclose()
        await self.repository.aclose()
        await self.agent_repository.aclose()
        await self.user_store.aclose()
