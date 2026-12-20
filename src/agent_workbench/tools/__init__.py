"""工具层：注册表入口 + builtin / browser / sandbox."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_workbench.config import Settings
    from agent_workbench.core.registry import ToolRegistry
    from agent_workbench.observability.metrics import RuntimeHealth
    from agent_workbench.tools.browser.playwright import PlaywrightBrowser


def default_registry(
    artifacts_dir: Path,
    browser_max_chars: int = 20_000,
    browser_pages: dict[str, str] | None = None,
) -> ToolRegistry:
    from agent_workbench.core.registry import ToolRegistry
    from agent_workbench.tools.browser.fake import FakeFetchPageTool
    from agent_workbench.tools.builtin.artifacts import ListArtifactsTool, ReadArtifactTool
    from agent_workbench.tools.builtin.write_report import WriteReportTool

    registry = ToolRegistry()
    registry.register(ReadArtifactTool(artifacts_dir))
    registry.register(ListArtifactsTool(artifacts_dir))
    registry.register(WriteReportTool(artifacts_dir))
    registry.register(FakeFetchPageTool(browser_max_chars, browser_pages))
    return registry


def build_registry(
    settings: Settings,
    browser: PlaywrightBrowser | None = None,
    *,
    runtime_health: RuntimeHealth | None = None,
) -> ToolRegistry:
    """按配置选择浏览器实现（fake/playwright）并注册沙箱工具."""
    from agent_workbench.core.registry import ToolRegistry
    from agent_workbench.tools.builtin.artifacts import ListArtifactsTool, ReadArtifactTool
    from agent_workbench.tools.builtin.write_report import WriteReportTool
    from agent_workbench.tools.sandbox.runner import SandboxRunPythonTool

    registry = ToolRegistry()
    registry.register(ReadArtifactTool(settings.artifacts_dir))
    registry.register(ListArtifactsTool(settings.artifacts_dir))
    registry.register(WriteReportTool(settings.artifacts_dir))
    registry.register(
        SandboxRunPythonTool(
            settings.artifacts_dir,
            mode=settings.sandbox_mode,
            mem_limit=settings.sandbox_mem_limit,
            timeout_s=settings.sandbox_timeout_s,
            image=settings.sandbox_image,
            runtime_health=runtime_health,
        )
    )
    if settings.browser_mode == "playwright" and browser is not None:
        from agent_workbench.tools.browser.playwright import (
            PlaywrightExtractTool,
            PlaywrightFetchPageTool,
            PlaywrightSearchTool,
        )

        registry.register(
            PlaywrightFetchPageTool(
                browser, settings.browser_max_content_chars, settings.browser_domain_allowlist
            )
        )
        registry.register(PlaywrightSearchTool(browser, settings.browser_domain_allowlist))
        registry.register(
            PlaywrightExtractTool(
                browser, settings.browser_max_content_chars, settings.browser_domain_allowlist
            )
        )
    else:
        from agent_workbench.tools.browser.fake import FakeFetchPageTool

        registry.register(FakeFetchPageTool(settings.browser_max_content_chars))
    return registry
