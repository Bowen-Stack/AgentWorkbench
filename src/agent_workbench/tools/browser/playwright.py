"""Playwright 只读浏览器工具集（/ L2）.

白名单操作：fetch_page / search / extract，全部只读；不提供交互式浏览。
URL 策略（security/url_policy）：只允许 http/https，DNS 解析后拒绝内网与保留地址；
page.route 对每个请求（含重定向与子资源）执行同一策略。
可选域白名单 AW_BROWSER_DOMAIN_ALLOWLIST（空=不限，支持子域后缀匹配）。
浏览器句柄是运行时资源，不进 checkpoint；出口一律净化 + data framing。
"""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote, urlparse

import structlog
from playwright.async_api import Browser, Page, Playwright, async_playwright
from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool
from agent_workbench.security.sanitize import frame_untrusted, sanitize_html
from agent_workbench.security.url_policy import (
    DEFAULT_ALLOWED_PORTS,
    ensure_url_allowed,
    parse_allowed_ports,
)
from agent_workbench.tools.browser.proxy import PinnedEgressProxy

if TYPE_CHECKING:
    from agent_workbench.observability.metrics import RuntimeHealth

logger = structlog.get_logger()

# AW-N3：Chromium 默认对 localhost/回环地址绕过代理；显式关闭该隐式绕过，
# 让本机地址请求同样经过 PinnedEgressProxy 的逐请求 URL 策略校验。
_PROXY_LOOPBACK_BYPASS_OFF = "--proxy-bypass-list=<-loopback>"

_HTTP_ERROR_MIN = 400
_HTML_SNAPSHOT_LIMIT = 2_000_000


class PlaywrightBrowser:
    """进程级浏览器管理器：懒启动，API lifespan 负责关闭.

    allow_loopback 是显式测试开关（本地 fixture 伺服在回环地址上），生产恒为 False。
    """

    def __init__(
        self,
        headless: bool = True,
        allowlist: str = "",
        allow_loopback: bool = False,
        allowed_ports: str | None = None,
        runtime_health: RuntimeHealth | None = None,
    ) -> None:
        self._headless = headless
        self._runtime_health = runtime_health
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._ensure_lock = asyncio.Lock()
        self.allowlist = _parse_allowlist(allowlist)
        self.allow_loopback = allow_loopback
        # 生产默认只放行 80/443；allow_loopback 是测试开关（本地 fixture 用临时端口），
        # 仅在未显式给 allowed_ports 时不限端口。显式配置（AW_BROWSER_ALLOWED_PORTS）始终生效。
        if allowed_ports is not None:
            self.allowed_ports: frozenset[int] | None = parse_allowed_ports(allowed_ports)
        elif allow_loopback:
            self.allowed_ports = None
        else:
            self.allowed_ports = DEFAULT_ALLOWED_PORTS
        self._egress_proxy = PinnedEgressProxy(
            self.allowlist, self.allow_loopback, allowed_ports=self.allowed_ports
        )

    async def _ensure(self) -> Browser:
        if self._browser is None:
            async with self._ensure_lock:
                # 锁内双检：可能在等待锁期间已被另一协程初始化
                if self._browser is None:
                    try:
                        self._playwright = await async_playwright().start()
                        proxy_url = await self._egress_proxy.start()
                        self._browser = await self._playwright.chromium.launch(
                            headless=self._headless,
                            proxy={"server": proxy_url},
                            args=[_PROXY_LOOPBACK_BYPASS_OFF],
                        )
                        if self._runtime_health is not None:
                            self._runtime_health.clear("browser")
                    except BaseException as exc:
                        if self._runtime_health is not None:
                            self._runtime_health.mark("browser", f"{type(exc).__name__}: {exc}")
                        # 启动任一步失败都逐层回收；重试前不遗留旧句柄。
                        await self.close()
                        raise
        return self._browser

    async def close(self) -> None:
        browser, self._browser = self._browser, None
        playwright, self._playwright = self._playwright, None
        if browser is not None:
            try:
                await browser.close()
            except Exception as exc:  # noqa: BLE001 -- 继续清理其余层，保留初始化原异常
                logger.warning("browser cleanup failed", error=f"{type(exc).__name__}: {exc}")
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception as exc:  # noqa: BLE001 -- 继续清理代理
                logger.warning("playwright cleanup failed", error=f"{type(exc).__name__}: {exc}")
        await self._egress_proxy.close()

    async def _new_page(self, url: str) -> Page:
        await ensure_url_allowed(
            url,
            self.allowlist,
            allow_loopback=self.allow_loopback,
            allowed_ports=self.allowed_ports,
        )
        browser = await self._ensure()
        # The proxy, not Chromium DNS, owns resolution for every request and redirect.
        return await browser.new_page()

    @staticmethod
    async def _goto(page: Page, url: str, timeout_ms: int) -> None:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        # 404/5xx 错误页不是来源：当作工具错误，避免错误页正文被当作证据引用
        if response is None or response.status >= _HTTP_ERROR_MIN:
            status = response.status if response is not None else "no response"
            raise ValueError(f"HTTP {status} for {url}")

    async def fetch_html(self, url: str, timeout_ms: int = 20_000) -> str:
        page = await self._new_page(url)
        try:
            await self._goto(page, url, timeout_ms)
            return str(
                await page.evaluate(
                    "(limit) => document.documentElement.outerHTML.slice(0, limit)",
                    _HTML_SNAPSHOT_LIMIT,
                )
            )
        finally:
            await page.close()

    async def fetch_text(self, url: str, timeout_ms: int = 20_000, max_chars: int = 20_000) -> str:
        """快速路径：在页面侧截取可见文本，避免整页跨进程进入 Python 后再截断.

        出口仍会经过解析器净化（sanitize_html），纵深防御不因此省略。
        注意：上限约束的是传输与 Python 侧内存，Chromium 渲染 DOM 的内存由进程限额另管。
        """
        page = await self._new_page(url)
        try:
            await self._goto(page, url, timeout_ms)
            return str(
                await page.evaluate(
                    "(limit) => (document.body?.innerText || '').slice(0, limit)", max_chars
                )
            )
        finally:
            await page.close()

    async def extract_texts(self, url: str, selector: str, timeout_ms: int = 20_000) -> list[str]:
        page = await self._new_page(url)
        try:
            await self._goto(page, url, timeout_ms)
            elements = await page.query_selector_all(selector)
            texts = [(await el.text_content()) or "" for el in elements]
            return [t.strip() for t in texts if t.strip()]
        finally:
            await page.close()


def _parse_allowlist(raw: str) -> frozenset[str]:
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def _host_allowed(hostname: str | None, allowlist: frozenset[str]) -> bool:
    """L13：与 url_policy.ensure_url_allowed 一致的后缀匹配，支持子域.

    host 精确等于域名，或为该域名的子域（`sub.example.com` 命中 `example.com`）。
    """
    if not hostname:
        return False
    host = hostname.lower()
    return any(host == d or host.endswith("." + d) for d in allowlist)


class FetchPageArgs(BaseModel):
    url: str = Field(description="要抓取的网页 URL（只读）")


class SearchArgs(BaseModel):
    query: str = Field(description="搜索关键词")


class ExtractArgs(BaseModel):
    url: str = Field(description="网页 URL")
    selector: str = Field(description="CSS 选择器（只读提取文本）")


class PlaywrightFetchPageTool(Tool):
    name = "browser.fetch_page"
    description = "用无头浏览器抓取网页正文（只读，返回净化后的不可信数据框架）"
    args_model = FetchPageArgs
    risk = "low"
    allowed_roles = frozenset({"researcher", "reviewer"})
    timeout_s = 30.0

    def __init__(self, browser: PlaywrightBrowser, max_chars: int, allowlist: str = "") -> None:
        self._browser = browser
        self._max_chars = max_chars
        self._allowlist = _parse_allowlist(allowlist)

    # args_model 驱动参数（url），registry 校验后 **kwargs 展开调用；见 core/tool.py 说明
    async def run(self, url: str) -> str:  # type: ignore[override]
        await ensure_url_allowed(
            url,
            self._allowlist,
            allow_loopback=self._browser.allow_loopback,
            allowed_ports=self._browser.allowed_ports,
        )
        text = await self._browser.fetch_text(url, max_chars=self._max_chars)
        return frame_untrusted(url, sanitize_html(text, self._max_chars))


class PlaywrightSearchTool(Tool):
    name = "browser.search"
    description = "网页搜索（DuckDuckGo HTML 端点，只读，返回结果 URL 列表）"
    args_model = SearchArgs
    risk = "low"
    allowed_roles = frozenset({"researcher"})
    timeout_s = 30.0

    def __init__(self, browser: PlaywrightBrowser, allowlist: str = "") -> None:
        self._browser = browser
        self._allowlist = _parse_allowlist(allowlist)

    # args_model 驱动参数（query），registry 校验后 **kwargs 展开调用；见 core/tool.py 说明
    async def run(self, query: str) -> str:  # type: ignore[override]
        url = f"https://html.duckduckgo.com/html/?q={quote(query)}"
        html = await self._browser.fetch_html(url)
        links = [unquote(m) for m in re.findall(r"uddg=([^&\"]+)", html)]
        if self._allowlist:
            links = [u for u in links if _host_allowed(urlparse(u).hostname, self._allowlist)]
        deduped = list(dict.fromkeys(links))[:8]
        return "\n".join(deduped) if deduped else "(no results)"


class PlaywrightExtractTool(Tool):
    name = "browser.extract"
    description = "按 CSS 选择器只读提取网页元素文本"
    args_model = ExtractArgs
    risk = "low"
    allowed_roles = frozenset({"researcher", "reviewer"})
    timeout_s = 30.0

    def __init__(self, browser: PlaywrightBrowser, max_chars: int, allowlist: str = "") -> None:
        self._browser = browser
        self._max_chars = max_chars
        self._allowlist = _parse_allowlist(allowlist)

    # args_model 驱动参数（url/selector），registry 校验后 **kwargs 展开调用；见 core/tool.py 说明
    async def run(self, url: str, selector: str) -> str:  # type: ignore[override]
        await ensure_url_allowed(
            url,
            self._allowlist,
            allow_loopback=self._browser.allow_loopback,
            allowed_ports=self._browser.allowed_ports,
        )
        texts = await self._browser.extract_texts(url, selector)
        joined = "\n".join(texts)[: self._max_chars]
        return frame_untrusted(url, sanitize_html(joined, self._max_chars))
