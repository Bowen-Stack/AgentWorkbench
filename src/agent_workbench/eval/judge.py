"""judge 与引用回访核验.

LLMJudge：nightly 真模型门禁用。OfflineJudge：程序化代理，仅离线链路回归，
不是 LLM judge（self-judging 偏差与代理局限在 README 诚实口径中声明）。
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from agent_workbench.core.models import AgentEvent, Message, Result
from agent_workbench.eval.golden import GoldenTask
from agent_workbench.eval.urls import normalize_citation_url
from agent_workbench.llm.provider import LLMProvider, extract_json_object
from agent_workbench.security.sanitize import sanitize_html

_FRAME_LINES = 2


class JudgeScore(BaseModel):
    score: float = Field(ge=0, le=1)
    reasons: str = ""


RUBRIC = (
    "按 rubric 打分（0 / 0.5 / 1）：子任务覆盖度、报告结构（有标题与结论）、结论有据（引用支撑）。"
    '输出 JSON：{"score": 0|0.5|1, "reasons": "..."}'
)


class LLMJudge:
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    async def score(self, goal: str, report: str) -> JudgeScore:
        messages = [
            Message(role="system", content="你是独立评审 judge。" + RUBRIC),
            Message(role="user", content=f"任务目标：{goal}\n报告：\n{report}"),
        ]
        response = await self._provider.generate(messages)
        # M12：模型常输出代码围栏，剥掉再解析；分数由 Field 约束在 [0,1]
        return JudgeScore.model_validate_json(extract_json_object(response.content or ""))


class OfflineJudge:
    def score(self, task: GoldenTask, report: str) -> JudgeScore:
        hits = sum(1 for k in task.required_keywords if k in report)
        structure = report.lstrip().startswith("#")
        cited = all(u in report for u in task.required_citations)
        if hits == len(task.required_keywords) and structure and cited:
            return JudgeScore(score=1.0, reasons="关键词/结构/引用齐全（程序化代理）")
        if hits > 0:
            return JudgeScore(score=0.5, reasons="部分覆盖（程序化代理）")
        return JudgeScore(score=0.0, reasons="未覆盖（程序化代理）")


def verify_citations(
    task: GoldenTask, results: list[Result], max_chars: int = 20_000
) -> tuple[int, int]:
    verified = 0
    total = 0
    pages = {normalize_citation_url(url): html for url, html in task.pages.items()}
    for result in results:
        for citation in result.citations:
            total += 1
            page = pages.get(normalize_citation_url(citation.url))
            if page is None:
                continue
            text = _normalize_ws(sanitize_html(page, max_chars))
            lines = citation.excerpt.split("\n")
            inner = "\n".join(lines[1:-1]) if len(lines) > _FRAME_LINES else citation.excerpt
            # 真实浏览器 inner_text 与解析器 get_text 的块边界空白不同，归一后比较
            if inner[:60] and _normalize_ws(inner[:60]) in text:
                verified += 1
    return verified, total


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def cost_metrics(events: list[AgentEvent]) -> dict[str, float]:
    steps = [e for e in events if e.type.value == "agent.step"]
    tokens = max((int(e.payload.get("tokens_used", 0)) for e in steps), default=0)
    wall = 0.0
    if len(events) > 1:
        wall = (events[-1].ts - events[0].ts).total_seconds()
    return {"steps": float(len(steps)), "tokens": float(tokens), "wall_s": round(wall, 2)}
