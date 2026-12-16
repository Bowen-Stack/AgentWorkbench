"""真实任务对照骨架的离线可验部分：任务集合法性、汇总口径、措辞边界。

对照本身要真模型（`--compare`），这里守住的是它不会变成「用假数据凑结论」：
任务必须建在真实仓库文档上、关键词必须真的出现在投喂原文里、输入 sha256 必须留档、
观察结果必须带「非显著性」措辞、以及 smoke 集合必须自我声明。
"""

from __future__ import annotations

import html
from pathlib import Path

import pytest

from agent_workbench.config import get_settings
from agent_workbench.core.models import QualityStatus
from agent_workbench.eval.compare import (
    ARMS,
    EVAL_HOST,
    LOCKED,
    REAL_TASKS,
    REPO_ROOT,
    WORDING,
    ComparisonRefused,
    compare_arms,
    per_task,
    run_comparison,
    summarize,
)
from agent_workbench.eval.golden import SMOKE_ONLY
from agent_workbench.eval.judge import JudgeScore
from agent_workbench.eval.runner import CaseReport


def test_smoke_set_declares_its_level() -> None:
    # golden 集是手写 fixture，只能做链路冒烟；声明丢了等于允许拿它当效果结论
    assert SMOKE_ONLY is True


def test_real_task_count_and_unique_ids() -> None:
    assert 10 <= len(REAL_TASKS) <= 15
    assert len({t.id for t in REAL_TASKS}) == len(REAL_TASKS)


def test_every_task_reads_real_repo_files_and_records_sha256() -> None:
    for task in REAL_TASKS:
        assert task.sources, f"{task.id} 没有来源文件"
        assert len(task.source_meta) == len(task.sources)
        for meta in task.source_meta:
            path = REPO_ROOT / meta["path"]
            assert path.is_file(), f"{task.id} 引用了不存在的文件 {meta['path']}"
            assert len(meta["sha256"]) == 64
            assert int(meta["chars"]) > 0


def test_pages_contain_the_source_verbatim() -> None:
    """输入必须逐字：页面里必须能找到原文（HTML 转义后）的完整子串。"""
    for task in REAL_TASKS:
        for meta in task.source_meta:
            raw = (REPO_ROOT / meta["path"]).read_text(encoding="utf-8")
            page = task.pages[meta["url"]]
            assert html.escape(raw) in page, f"{task.id} 的 {meta['path']} 被改写过"


def test_required_keywords_really_appear_in_sources() -> None:
    for task in REAL_TASKS:
        joined = "\n".join((REPO_ROOT / s).read_text(encoding="utf-8") for s in task.sources)
        for keyword in task.required_keywords:
            assert keyword in joined, f"{task.id} 的关键词 {keyword!r} 不在来源原文中"


def test_citations_point_at_served_pages() -> None:
    for task in REAL_TASKS:
        for url in task.required_citations:
            assert url.startswith(EVAL_HOST + "/")
            assert url in task.pages


def test_locked_conditions_are_explicit() -> None:
    # 对照成立的前提条件必须逐项写死，缺一项就不是「同条件」
    for key in ("max_steps", "budget_tokens", "judge_rubric", "scoring", "temperature"):
        assert key in LOCKED
    assert LOCKED["max_steps"] == 24
    assert len(ARMS) == 2 and set(ARMS) == {"native", "json"}


def _report(success: bool, judge: float, verified: int = 1, total: int = 1) -> CaseReport:
    return CaseReport(
        task_id="t",
        completed=True,
        judge=JudgeScore(score=judge, reasons="r"),
        citations_verified=verified,
        citations_total=total,
        cost={"tokens": 100, "steps": 5, "wall_s": 1.5},
        quality_status=QualityStatus.PASSED if success else QualityStatus.FAILED,
        task_success=success,
    )


def test_summarize_reports_success_and_citation_rates() -> None:
    reports = [_report(True, 1.0), _report(False, 0.5, verified=0, total=2)]
    summary = summarize(reports)
    assert summary["n"] == 2
    assert summary["taskSuccess"] == 1
    assert summary["taskSuccessRate"] == 0.5
    assert summary["judgeMean"] == 0.75
    assert summary["citationsVerified"] == 1
    assert summary["citationsTotal"] == 3
    assert summary["citationVerifyRate"] == round(1 / 3, 4)
    assert summary["tokens"] == 200


def test_per_task_flags_only_observed_differences() -> None:
    rows = per_task(
        {
            "native": [_report(True, 1.0), _report(True, 1.0)],
            "json": [_report(True, 1.0), _report(False, 0.5)],
        }
    )
    assert [r["observedDifference"] for r in rows] == [False, True]


def test_compare_arms_reports_delta_without_significance_claim() -> None:
    summaries = {
        "native": summarize([_report(True, 1.0)]),
        "json": summarize([_report(False, 0.5)]),
    }
    comparison = compare_arms(summaries)
    assert comparison["delta"]["taskSuccessRate"] == -1.0
    assert comparison["delta"]["judgeMean"] == -0.5
    assert comparison["notASignificanceTest"] is True
    assert comparison["wording"] == WORDING
    # 质量轴确定性化后可以下「限定范围结论」，但必须自带边界与依据
    assert comparison["wording"].startswith("同条件对照结论（限定范围）")
    assert "确定性判据" in comparison["wording"]
    assert "不依赖同源 judge" in comparison["wording"]
    assert "不支持统计显著性" in comparison["wording"]
    assert "单轮" in comparison["wording"]
    for banned in ("优于", "更好", "显著提升"):
        assert banned not in comparison["wording"]


async def test_run_comparison_refuses_without_model(tmp_path: Path, monkeypatch) -> None:
    """没有真模型时必须明确拒绝，不能落一份假对照（Mock provider 跑出来的不是对照）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", None, raising=False)
    with pytest.raises(ComparisonRefused, match="AW_LLM_API_KEY"):
        await run_comparison(tmp_path / "cmp")
    assert not (tmp_path / "cmp" / "comparison.json").exists()
