"""评测用确定性质量评审器：把质量轴从同源 LLM Reviewer 换成机械判据.

**为什么要有它**

`Reviewer` 由被评模型自己充当（同一个 `provider` / 同一模型），它给的
`approved` 直接决定 `quality_status`，而 `quality_status` 又是 `task_success`
的三个组成项之一（S1 双轴口径）。这等于让被评模型给自己判卷；
2026-12-14 的实测还证明同源 judge 会在理由里编造页面不存在的事实
。

**判据（只用任务契约与已有产物，全部可复现）**

1. 必答要素：`required_keywords` 全部出现在报告草稿（拉丁字符大小写不敏感）；
2. 必引来源：`required_citations` 每个 URL 都在 `state.results` 的引用中拿到非空摘录，
   且该 URL 保留在报告草稿中（`REPORT_SYSTEM` 明确要求「保留实际来源 URL」）；
3. 报告结构：草稿含至少一个 Markdown 标题（`#` 开头）。

3 不通过时把缺口逐条写入 `comments`，Supervisor 的评审循环据此修订（最多
`review_max_rounds` 轮）；两轮后仍不通过，`quality_status` 落 `FAILED`。

**它不判什么**：语义正确性、论证质量、覆盖深度。机械判据只能证明「要素齐、
来源在、有结构」，不能证明「报告写对了」——这一点在 `docs/EVAL.md` 已知限制里
明写，不用它冒充语义评审。引用摘录是否真在页面原文中可核验由 `runner.py`
的 `citation_ok`（含必引来源 URL 核验）另行把关。
"""

from __future__ import annotations

import re

from agent_workbench.core.models import ReviewVerdict
from agent_workbench.core.state import State
from agent_workbench.eval.golden import GoldenTask
from agent_workbench.eval.urls import normalize_citation_url

_HEADING = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)


class DeterministicReviewer:
    """替代同源 `Reviewer` 充当评测质量轴的确定性评审器（接口与 `Reviewer.review` 一致）。"""

    deterministic = True

    def __init__(self, task: GoldenTask) -> None:
        self._task = task

    async def review(self, state: State, draft: str) -> ReviewVerdict:
        text = draft or ""
        failures: list[str] = []

        lowered = text.casefold()
        missing_keywords = [
            keyword for keyword in self._task.required_keywords if keyword.casefold() not in lowered
        ]
        if missing_keywords:
            failures.append("缺少必答要素：" + "、".join(missing_keywords))

        cited_urls = {
            normalize_citation_url(citation.url)
            for result in state.results
            for citation in result.citations
            if citation.excerpt.strip()
        }
        missing_citations = [
            url
            for url in self._task.required_citations
            if normalize_citation_url(url) not in cited_urls
        ]
        if missing_citations:
            failures.append("缺少已抓取来源的引用摘录：" + "、".join(missing_citations))

        urls_not_in_report = [url for url in self._task.required_citations if url not in text]
        if urls_not_in_report:
            failures.append("报告未保留来源 URL：" + "、".join(urls_not_in_report))

        if not _HEADING.search(text):
            failures.append("缺少 Markdown 标题（报告结构）")

        if failures:
            return ReviewVerdict(
                approved=False,
                comments="确定性评审未通过：" + "；".join(failures),
            )
        return ReviewVerdict(
            approved=True,
            comments="确定性评审通过：必答要素齐全、必引来源已抓取且 URL 保留、报告含标题",
        )
