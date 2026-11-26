"""Playwright 只读浏览器工具集（§5.2.4 / §9 L2）.

白名单操作：fetch_page / search / extract，全部只读；click 默认禁用
（AW_BROWSER_ALLOW_CLICK=false，交互式浏览列入已知限制）。
可选域白名单 AW_BROWSER_DOMAIN_ALLOWLIST（空=不限）。
浏览器句柄是运行时资源，不进 checkpoint；出口一律净化 + data framing。
"""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlparse

from playwright.async_api import async_playwright
from pydantic import BaseModel, Field

from app.security.sanitize import frame_untrusted, sanitize_html
from app.tools.base import Tool


class PlaywrightBrowser:
    """进程级浏览器管理器：懒启动，API lifespan 负责关闭."""

    def __init__(self, headless: bool = True) -> None:
        self._headless = headless
        self._playwright = None
        self._browser = None

    async def _ensure(self):
        if self._browser is None:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=self._headless)
        return self._browser

    async def close(self) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    async def fetch_html(self, url: str, timeout_ms: int = 20_000) -> str:
        browser = await self._ensure()
        page = await browser.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            return await page.content()
        finally:
            await page.close()

    async def extract_texts(self, url: str, selector: str, timeout_ms: int = 20_000) -> list[str]:
        browser = await self._ensure()
        page = await browser.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            elements = await page.query_selector_all(selector)
            texts = [(await el.text_content()) or "" for el in elements]
            return [t.strip() for t in texts if t.strip()]
        finally:
            await page.close()


def _check_domain(url: str, allowlist: frozenset[str]) -> None:
    if not allowlist:
        return
    host = urlparse(url).hostname or ""
    if host not in allowlist:
        raise ValueError(f"domain not in allowlist: {host}")


def _parse_allowlist(raw: str) -> frozenset[str]:
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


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

    async def run(self, url: str) -> str:
        _check_domain(url, self._allowlist)
        html = await self._browser.fetch_html(url)
        return frame_untrusted(url, sanitize_html(html, self._max_chars))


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

    async def run(self, query: str) -> str:
        url = f"https://html.duckduckgo.com/html/?q={quote(query)}"
        html = await self._browser.fetch_html(url)
        links = [unquote(m) for m in re.findall(r"uddg=([^&\"]+)", html)]
        if self._allowlist:
            links = [u for u in links if (urlparse(u).hostname or "") in self._allowlist]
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

    async def run(self, url: str, selector: str) -> str:
        _check_domain(url, self._allowlist)
        texts = await self._browser.extract_texts(url, selector)
        joined = "\n".join(texts)[: self._max_chars]
        return frame_untrusted(url, sanitize_html(joined, self._max_chars))
