"""确定性质量评审器（评测质量轴）：判据逐条可复现，并在 run_case 中证明已替换同源 Reviewer."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent_workbench.config import Settings
from agent_workbench.core.models import Citation, QualityStatus, Result, Task
from agent_workbench.core.state import State
from agent_workbench.eval.golden import GOLDEN_SET, GoldenTask, make_script
from agent_workbench.eval.judge import OfflineJudge
from agent_workbench.eval.quality import DeterministicReviewer
from agent_workbench.eval.runner import run_case
from agent_workbench.llm.mock import MockProvider

URL_A = "https://aw-eval.local/a.md"
URL_B = "https://aw-eval.local/b.md"

TASK = GoldenTask(
    id="q1",
    goal="调研组件与消息总线",
    pages={URL_A: "<html>A</html>", URL_B: "<html>B</html>"},
    required_keywords=["Supervisor", "MessageBus"],
    required_citations=[URL_A, URL_B],
)

GOOD_DRAFT = f"# 调研报告\n\nSupervisor 与 MessageBus 的关系。\n来源：{URL_A}、{URL_B}\n"


def _state(*urls: str, excerpts: dict[str, str] | None = None) -> State:
    citations = [Citation(url=url, excerpt=(excerpts or {}).get(url, "来源摘录")) for url in urls]
    return State(
        task=Task(title="t", goal="g", mode="research"),
        results=[
            Result(
                subtask_id="s1",
                agent="researcher",
                summary="摘要",
                content="内容",
                citations=citations,
            )
        ],
    )


def _review(state: State, draft: str) -> object:
    return asyncio.run(DeterministicReviewer(TASK).review(state, draft))


def test_approved_when_all_criteria_satisfied() -> None:
    verdict = _review(_state(URL_A, URL_B), GOOD_DRAFT)
    assert verdict.approved is True
    assert "确定性评审通过" in verdict.comments


def test_rejects_missing_keyword_and_lists_it() -> None:
    verdict = _review(_state(URL_A, URL_B), f"# 报告\n\nSupervisor 说明\n{URL_A} {URL_B}")
    assert verdict.approved is False
    assert "缺少必答要素" in verdict.comments
    assert "MessageBus" in verdict.comments


def test_keyword_match_is_ascii_case_insensitive() -> None:
    draft = f"# 报告\n\nsupervisor 与 messagebus。\n{URL_A} {URL_B}"
    assert _review(_state(URL_A, URL_B), draft).approved is True


def test_rejects_required_url_without_captured_citation() -> None:
    verdict = _review(_state(URL_A), GOOD_DRAFT)
    assert verdict.approved is False
    assert "缺少已抓取来源的引用摘录" in verdict.comments
    assert URL_B in verdict.comments


def test_empty_excerpt_counts_as_no_citation() -> None:
    verdict = _review(_state(URL_A, URL_B, excerpts={URL_B: ""}), GOOD_DRAFT)
    assert verdict.approved is False
    assert URL_B in verdict.comments


def test_citation_url_match_ignores_query_fragment_case_and_trailing_slash() -> None:
    """AW-N2 残留：引用记录带查询参数/片段时仍能匹配必引 URL（不改记录本身）."""
    messy_a = "HTTPS://AW-EVAL.LOCAL/a.md/?utm_source=model#section"
    messy_b = "https://aw-eval.local/b.md?task_id=abc#frag"
    state = _state(messy_a, messy_b)
    verdict = _review(state, GOOD_DRAFT)
    assert verdict.approved is True
    assert state.results[0].citations[0].url == messy_a


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://aw-eval.local/other.md?utm_source=model",
        "https://other-host.local/a.md?utm_source=model",
        "http://aw-eval.local/a.md?utm_source=model",
    ],
)
def test_rejects_citation_with_different_path_host_or_scheme(bad_url: str) -> None:
    verdict = _review(_state(bad_url, URL_B), GOOD_DRAFT)
    assert verdict.approved is False
    assert "缺少已抓取来源的引用摘录" in verdict.comments
    assert URL_A in verdict.comments


def test_rejects_report_that_drops_source_urls() -> None:
    draft = "# 报告\n\nSupervisor 与 MessageBus 的关系。\n"
    verdict = _review(_state(URL_A, URL_B), draft)
    assert verdict.approved is False
    assert "报告未保留来源 URL" in verdict.comments
    assert URL_A in verdict.comments and URL_B in verdict.comments


def test_rejects_draft_without_markdown_heading() -> None:
    draft = f"Supervisor 与 MessageBus 的关系。\n{URL_A} {URL_B}"
    verdict = _review(_state(URL_A, URL_B), draft)
    assert verdict.approved is False
    assert "缺少 Markdown 标题" in verdict.comments


def test_collects_multiple_failures_in_one_pass() -> None:
    verdict = _review(State(task=Task(title="t", goal="g", mode="research")), "无标题无要素")
    assert verdict.approved is False
    for fragment in ("缺少必答要素", "缺少已抓取来源", "报告未保留来源 URL", "缺少 Markdown 标题"):
        assert fragment in verdict.comments


def test_run_case_uses_deterministic_reviewer_not_llm_reviewer(tmp_path: Path) -> None:
    """即使脚本里 LLM reviewer 写 approved=true，质量轴也应听确定性判据的。

    构造：脚本的报告故意缺关键词/URL/标题，而 reviewer 脚本仍返回 approved=true，
    且 review_max_rounds=1（不触发修订）。若还在用 LLM Reviewer，结果会是 PASSED。
    """
    task = GOLDEN_SET[0]
    script = make_script(task)
    script["supervisor"][1] = script["supervisor"][1].model_copy(
        update={"content": "这是一份没有标题、没有关键词、没有来源 URL 的报告。"}
    )
    assert script["reviewer"][-1].content is not None
    assert '"approved": true' in script["reviewer"][-1].content

    settings = Settings(
        _env_file=None,
        artifacts_dir=tmp_path / task.id,
        checkpoint_db=tmp_path / task.id / "ck.db",
        llm_api_key=None,
        review_max_rounds=1,
    )
    report = asyncio.run(run_case(task, settings, MockProvider(by_role=script), OfflineJudge()))
    assert report.quality_status is QualityStatus.FAILED
    assert report.task_success is False
    assert report.review_rounds == 1
    assert "确定性评审未通过" in report.review_comments
    assert "缺少必答要素" in report.review_comments


@pytest.mark.parametrize("task_id", [t.id for t in GOLDEN_SET])
def test_golden_script_passes_deterministic_reviewer(task_id: str) -> None:
    task = next(t for t in GOLDEN_SET if t.id == task_id)
    state = _state(*task.required_citations)
    draft = f"# {task.goal}\n\n要点：{'、'.join(task.required_keywords)}\n"
    draft += "\n".join(f"引用：{url}" for url in task.required_citations)
    assert _review_with(task, state, draft).approved is True


def _review_with(task: GoldenTask, state: State, draft: str) -> object:
    return asyncio.run(DeterministicReviewer(task).review(state, draft))
