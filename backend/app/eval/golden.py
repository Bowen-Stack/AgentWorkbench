"""golden set（§12.2，MVF 裁剪为 3 任务）：离线版 fixture 网页伺服，保证可复现.

诚实口径：任务集固定且小，不代表泛化能力；离线 fixture 与真实互联网分布差异大，
离线指标仅作链路回归。
"""

from __future__ import annotations

from pydantic import BaseModel

from app.core.models import ToolCall
from app.llm.provider import LLMResponse


class GoldenTask(BaseModel):
    id: str
    goal: str
    pages: dict[str, str]
    required_keywords: list[str]
    required_citations: list[str]


_TRENDS_PAGE = (
    "<html><body><p>2026 年 LLM Agent 框架趋势：多 Agent 监督式协作、工具治理与效果评测驱动选型。"
    "自研编排循环与框架路线各有适用场景。</p></body></html>"
)
_GOVERNANCE_PAGE = (
    "<html><body><p>Agent 工具治理实践：角色-工具白名单钳制副作用面，高风险动作强制人工审批，"
    "超时 fail-closed。</p></body></html>"
)
_SANDBOX_PAGE = (
    "<html><body><p>代码执行沙箱设计：每任务独立容器、禁网、只读根文件系统与资源上限，"
    "超时即 kill。</p></body></html>"
)

GOLDEN_SET: list[GoldenTask] = [
    GoldenTask(
        id="g1",
        goal="调研 2026 年 LLM Agent 框架的技术趋势",
        pages={"https://example.com/llm-trends": _TRENDS_PAGE},
        required_keywords=["多 Agent", "评测"],
        required_citations=["https://example.com/llm-trends"],
    ),
    GoldenTask(
        id="g2",
        goal="调研 Agent 工具治理与审批机制",
        pages={"https://example.com/governance": _GOVERNANCE_PAGE},
        required_keywords=["白名单", "审批"],
        required_citations=["https://example.com/governance"],
    ),
    GoldenTask(
        id="g3",
        goal="调研代码执行沙箱的隔离设计",
        pages={"https://example.com/sandbox": _SANDBOX_PAGE},
        required_keywords=["沙箱", "禁网"],
        required_citations=["https://example.com/sandbox"],
    ),
]


def make_script(task: GoldenTask) -> dict[str, list[LLMResponse]]:
    """离线评测的脚本化『模型输出』：验证链路与评测 harness，非模型能力证据."""
    url = task.required_citations[0]
    keywords = "、".join(task.required_keywords)
    plan = (
        '{"subtasks": ['
        f'{{"id": "s1", "kind": "research", "description": "抓取 {url}", "assignee": "researcher"}},'
        '{"id": "s2", "kind": "code", "description": "汇总分析", "assignee": "coder"}],'
        ' "termination_criterion": "报告覆盖要点且引用可回访"}'
    )
    return {
        "supervisor": [
            LLMResponse(content=plan, tokens=150),
            LLMResponse(
                content=(
                    f"# {task.goal} 报告\n\n要点：{keywords}。\n\n引用：{url}"
                ),
                tokens=300,
            ),
        ],
        "researcher": [
            LLMResponse(
                tool_calls=[ToolCall(name="browser.fetch_page", arguments={"url": url})],
                tokens=100,
            ),
            LLMResponse(content=f"调研结论：{keywords}。", tokens=120),
        ],
        "coder": [LLMResponse(content="汇总分析完成。", tokens=80)],
        "reviewer": [
            LLMResponse(content="事实核对通过。", tokens=90),
            LLMResponse(content='{"approved": true, "comments": ""}', tokens=40),
        ],
    }
