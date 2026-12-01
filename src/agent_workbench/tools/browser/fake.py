"""Fake 浏览器抓取：fixture 伺服网页，出口一律净化 + data framing.

M3 替换为 Playwright 实现，工具名与白名单不变。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool
from agent_workbench.security.sanitize import frame_untrusted, sanitize_html

DEFAULT_PAGES = {
    "https://example.com/llm-trends": (
        "<html><head><title>2026 LLM Agent 框架趋势</title>"
        "<script>var x = 1;</script></head>"
        "<body><p>2026 年 LLM Agent 框架趋势：多 Agent 监督式协作、工具治理与效果评测驱动选型。"
        "自研编排循环与框架路线（LangGraph 等）各有适用场景。</p></body></html>"
    ),
}


class FetchPageArgs(BaseModel):
    url: str = Field(description="要抓取的网页 URL（只读）")


class FakeFetchPageTool(Tool):
    name = "browser.fetch_page"
    description = "抓取网页正文（只读，返回净化后的不可信数据框架）"
    args_model = FetchPageArgs
    risk = "low"
    allowed_roles = frozenset({"researcher", "reviewer"})
    timeout_s = 15.0

    def __init__(self, max_chars: int, pages: dict[str, str] | None = None) -> None:
        self._max_chars = max_chars
        self._pages = dict(DEFAULT_PAGES if pages is None else pages)

    # args_model 驱动参数（url），registry 校验后 **kwargs 展开调用；见 core/tool.py 说明
    async def run(self, url: str) -> str:  # type: ignore[override]
        html = self._pages.get(url)
        if html is None:
            raise ValueError(f"page not in fake browser fixtures: {url}")
        return frame_untrusted(url, sanitize_html(html, self._max_chars))
