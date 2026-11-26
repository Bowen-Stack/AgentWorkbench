"""AppContainer（ARCH-02）：显式依赖装配，create_app 只保留路由与中间件.

所有长生命周期依赖（总线 / 注册表 / 审批 / checkpoint / 任务仓库 / 事件存储 /
provider）在此创建一次；测试可替换 provider_factory 注入脚本化模型。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.api.service import TaskService
from app.config import Settings
from app.core.approval import ApprovalGate
from app.core.bus import MessageBus
from app.llm.factory import build_provider
from app.memory.checkpoint import CheckpointStore
from app.memory.persistence import EventStore, TaskRepository
from app.tools import build_registry

if TYPE_CHECKING:
    from app.core.registry import ToolRegistry
    from app.llm.provider import LLMProvider
    from app.tools.browser.playwright import PlaywrightBrowser


class AppContainer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.started_at = time.monotonic()
        db_path = settings.state_db or settings.artifacts_dir / "workbench.db"
        self.repository = TaskRepository(db_path)
        self.event_store = EventStore(db_path)
        # 事件落库与 trace 共用总线唯一 writer 协程（单写者约定）
        self.bus = MessageBus(settings.artifacts_dir, event_sink=self.event_store)
        self.browser: PlaywrightBrowser | None = None
        if settings.browser_mode == "playwright":
            from app.tools.browser.playwright import (  # noqa: PLC0415 -- 可选重依赖懒加载
                PlaywrightBrowser,
            )

            self.browser = PlaywrightBrowser(
                settings.browser_headless, allowlist=settings.browser_domain_allowlist
            )
        self.registry: ToolRegistry = build_registry(settings, self.browser)
        self.gate = ApprovalGate(self.bus, settings.approval_timeout_s)
        self.checkpoint = CheckpointStore(settings.checkpoint_db)
        # ARCH-08：真实模型客户端只建一次；provider_factory 可被测试替换
        self.provider_factory: Callable[[Settings, str], LLMProvider] = build_provider
        self.shared_provider: LLMProvider | None = (
            build_provider(settings, "run") if settings.llm_api_key is not None else None
        )
        self.service = TaskService(self)

    async def startup(self) -> None:
        await self.service.load_persisted()
        await self.bus.start()

    async def shutdown(self) -> None:
        await self.service.aclose()
        await self.bus.stop()
        if self.browser is not None:
            await self.browser.close()
        if self.shared_provider is not None:
            await self.shared_provider.aclose()
