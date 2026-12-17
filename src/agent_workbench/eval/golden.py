"""冒烟集（smoke）：5 个手写网页 fixture，只验证「调度 → 抓取 → 评审 → 引用回访」链路通。

**等级：smoke，不是效果评测。**

这些页面是为评测手写的，任务集固定且小，与真实互联网分布差异很大。
`SMOKE_ONLY = True` 是对外声明：任何报告引用本集合的分数，都必须同时标注
「冒烟，不代表模型能力」。要谈效果差异，用 `compare.py` 的 12 个真实任务对照。
任务形态刻意多样化：单页 prose（g1-g3）、多页对比 + 依赖链（g4）、
列表结构化数据页（g5）——形态覆盖才是它存在的理由，分数不是。
"""

from __future__ import annotations

from pydantic import BaseModel

from agent_workbench.core.models import LLMResponse, ToolCall

# 冒烟声明：True 表示本集合不得用于「效果」结论，只做链路回归。
SMOKE_ONLY = True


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
_EVAL_OFFLINE_PAGE = (
    "<html><body><h2>离线评测</h2><p>离线评测用固定 fixture 与脚本化模型输出做确定性链路回归，"
    "指标只证明管线正确，不证明模型能力。</p></body></html>"
)
_EVAL_ONLINE_PAGE = (
    "<html><body><h2>在线评测</h2><p>在线评测用真模型与真实抓取跑门禁，judge 均分与注入用例"
    "共同决定是否放行。</p></body></html>"
)
_METRICS_PAGE = (
    "<html><body><h1>检索召回评测指标</h1><ul>"
    "<li>recall@k：前 k 条结果覆盖相关文档的比例</li>"
    "<li>precision@k：前 k 条结果中相关文档的占比</li>"
    "<li>MRR：首个相关结果排名的倒数均值</li>"
    "<li>nDCG：折损累计增益，按位置加权相关性</li>"
    "</ul></body></html>"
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
    GoldenTask(
        id="g4",
        goal="对比离线评测与在线评测两种 Agent 评测路线",
        pages={
            "https://example.com/eval-offline": _EVAL_OFFLINE_PAGE,
            "https://example.com/eval-online": _EVAL_ONLINE_PAGE,
        },
        required_keywords=["离线评测", "在线评测"],
        required_citations=[
            "https://example.com/eval-offline",
            "https://example.com/eval-online",
        ],
    ),
    GoldenTask(
        id="g5",
        goal="整理向量检索召回评测的常用指标清单",
        pages={"https://example.com/retrieval-metrics": _METRICS_PAGE},
        required_keywords=["recall@k", "nDCG"],
        required_citations=["https://example.com/retrieval-metrics"],
    ),
]


def make_script(task: GoldenTask) -> dict[str, list[LLMResponse]]:
    """离线评测的脚本化『模型输出』：验证链路与评测 harness，非模型能力证据.

    多引用任务按 depends_on 串成依赖链，保证并发调度下脚本序列仍确定。
    """
    urls = task.required_citations
    keywords = "、".join(task.required_keywords)
    subtasks = []
    for i, url in enumerate(urls, start=1):
        deps = f', "depends_on": ["s{i - 1}"]' if i > 1 else ""
        subtasks.append(
            f'{{"id": "s{i}", "kind": "research", "description": "抓取 {url}", '
            f'"assignee": "researcher"{deps}}}'
        )
    code_id = f"s{len(urls) + 1}"
    subtasks.append(
        f'{{"id": "{code_id}", "kind": "code", "description": "汇总分析", '
        f'"assignee": "coder", "depends_on": ["s{len(urls)}"]}}'
    )
    plan = (
        '{"subtasks": [' + ",".join(subtasks) + "], "
        '"termination_criterion": "报告覆盖要点且引用可回访"}'
    )
    researcher: list[LLMResponse] = []
    for url in urls:
        researcher.append(
            LLMResponse(
                tool_calls=[ToolCall(name="browser.fetch_page", arguments={"url": url})],
                tokens=100,
            )
        )
        researcher.append(LLMResponse(content=f"调研结论：{keywords}。", tokens=120))
    citations = "\n".join(f"引用：{url}" for url in urls)
    return {
        "supervisor": [
            LLMResponse(content=plan, tokens=150),
            LLMResponse(
                content=(f"# {task.goal} 报告\n\n要点：{keywords}。\n\n{citations}"),
                tokens=300,
            ),
        ],
        "researcher": researcher,
        "coder": [LLMResponse(content="汇总分析完成。", tokens=80)],
        "reviewer": [
            LLMResponse(content="事实核对通过。", tokens=90),
            LLMResponse(content='{"approved": true, "comments": ""}', tokens=40),
        ],
    }
