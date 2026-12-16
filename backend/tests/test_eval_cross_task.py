"""跨任务验证（eval/cross_task.py + eval/cross_tasks.py）的离线可验部分.

守住的是：留出任务真实且逐字、任务集规模与划分固定、分析函数在合成数据上给出
正确的显著性/等价性判断、措辞不含禁止说法、无密钥时拒绝落盘假结果。
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pytest

from agent_workbench.config import get_settings
from agent_workbench.eval.compare import (
    ARMS,
    EVAL_HOST,
    REAL_TASKS,
    REPO_ROOT,
    ComparisonRefused,
)
from agent_workbench.eval.cross_task import (
    ALPHA,
    EQUIVALENCE_MARGIN,
    LOCKED_CROSS,
    TASKS,
    analyze_runs,
    build_conclusion,
    run_cross_comparison,
    summarize_runs,
)
from agent_workbench.eval.cross_tasks import HOLDOUT_SPECS, HOLDOUT_TASKS


def test_task_sets_are_fixed_12_plus_12_and_unique() -> None:
    assert len(REAL_TASKS) == 12
    assert len(HOLDOUT_TASKS) == 12
    assert [t.id for t in HOLDOUT_TASKS] == [f"x{i:02d}" for i in range(1, 13)]
    assert {t.id for t in REAL_TASKS}.isdisjoint({t.id for t in HOLDOUT_TASKS})
    assert len(TASKS) == 24
    assert sum(1 for split, _ in TASKS if split == "dev") == 12
    assert sum(1 for split, _ in TASKS if split == "holdout") == 12


def test_holdout_tasks_read_real_sources_and_record_sha256() -> None:
    for task in HOLDOUT_TASKS:
        assert task.sources
        assert len(task.source_meta) == len(task.sources)
        for meta in task.source_meta:
            path = REPO_ROOT / meta["path"]
            assert path.is_file(), f"{task.id} 引用了不存在的文件 {meta['path']}"
            assert len(meta["sha256"]) == 64
            assert int(meta["chars"]) == len(path.read_text(encoding="utf-8"))


def test_holdout_pages_contain_source_verbatim() -> None:
    for task in HOLDOUT_TASKS:
        for meta in task.source_meta:
            raw = (REPO_ROOT / meta["path"]).read_text(encoding="utf-8")
            assert html.escape(raw) in task.pages[meta["url"]], f"{task.id} 改写来源原文"


def test_holdout_keywords_really_in_sources_and_citations_served() -> None:
    for spec in HOLDOUT_SPECS:
        joined = "\n".join(
            (REPO_ROOT / path).read_text(encoding="utf-8") for path in spec["sources"]
        )
        for keyword in spec["keywords"]:
            assert keyword in joined, f"{spec['id']} 的关键词 {keyword!r} 不在原文中"
    for task in HOLDOUT_TASKS:
        for url in task.required_citations:
            assert url.startswith(EVAL_HOST + "/")
            assert url in task.pages


def test_locked_cross_conditions_are_explicit() -> None:
    for key in (
        "rounds",
        "task_parallelism",
        "arm_order",
        "primary_test",
        "secondary_test",
        "equivalence_margin",
        "analysis_plan",
    ):
        assert key in LOCKED_CROSS
    assert LOCKED_CROSS["equivalence_margin"] == EQUIVALENCE_MARGIN == 0.15
    assert LOCKED_CROSS["rounds"] == 2
    assert LOCKED_CROSS["quality_axis"].startswith("DeterministicReviewer")


def _synthetic_runs(
    *,
    n_tasks: int = 24,
    rounds: int = 2,
    failures: dict[tuple[str, str], bool] | None = None,
    token_bias: float = 0.0,
    step_bias: float = 0.0,
) -> list[dict[str, Any]]:
    """构造合成 run 记录：failures 指定 (taskId, arm) 在全部轮次失败；token_bias 加到 json."""
    failures = failures or {}
    runs: list[dict[str, Any]] = []
    for index in range(n_tasks):
        task_id = f"t{index + 1:02d}" if index < 12 else f"x{index - 11:02d}"
        split = "dev" if index < 12 else "holdout"
        for rd in range(1, rounds + 1):
            for arm in ARMS:
                ok = not failures.get((task_id, arm), False)
                tokens = 1000 + index * 10 + (token_bias if arm == "json" else 0.0)
                steps = 4 if arm == "native" else 4 + step_bias
                runs.append(
                    {
                        "arm": arm,
                        "round": rd,
                        "taskId": task_id,
                        "split": split,
                        "taskSuccess": ok,
                        "completed": ok,
                        "qualityStatus": "passed" if ok else "failed",
                        "reviewRounds": 1,
                        "reviewComments": "",
                        "citationsVerified": 2 if ok else 0,
                        "citationsTotal": 2,
                        "judge": 1.0 if ok else 0.0,
                        "judgeReason": "",
                        "tokens": tokens,
                        "steps": steps,
                        "wallS": 60.0 if arm == "native" else 55.0,
                        "runError": None,
                        "pairOrder": list(ARMS),
                    }
                )
    return runs


def test_identical_arms_show_no_significant_difference_and_equivalence() -> None:
    stats = analyze_runs(_synthetic_runs())
    block = stats["all"]
    assert block["nTasks"] == 24
    assert block["nPairs"] == 48
    assert block["primary"]["permP"] == 1.0
    assert block["primary"]["significant"] is False
    assert block["primary"]["signTest"] == {
        "winsJson": 0,
        "winsNative": 0,
        "ties": 24,
        "exactP": 1.0,
    }
    assert block["mcnemar"]["exactP"] == 1.0
    eq = block["equivalence"]
    assert eq["discordantTasks"] == 0
    assert eq["clopperPearsonUpper"] == pytest.approx(1 - 0.05 ** (1 / 24), abs=1e-4)
    assert eq["equivalent"] is True
    assert stats["dev"]["exploratory"] is True
    assert stats["all"]["exploratory"] is False


def test_consistent_advantage_is_flagged_significant_not_equivalent() -> None:
    # 12 个任务 native 全败 / json 全胜，其余 12 个两臂全胜
    failures = {((f"t{i:02d}"), "native"): True for i in range(1, 13)}
    stats = analyze_runs(_synthetic_runs(failures=failures))
    block = stats["all"]
    assert block["nTasks"] == 24
    assert block["primary"]["meanDiff"] == 0.5
    assert block["primary"]["significant"] is True
    assert block["primary"]["permP"] < ALPHA
    assert block["primary"]["signTest"]["winsJson"] == 12
    assert block["primary"]["signTest"]["exactP"] < 0.01
    assert block["mcnemar"]["onlyJsonPass"] == 24
    assert block["mcnemar"]["onlyNativePass"] == 0
    assert block["equivalence"]["equivalent"] is False
    # holdout 亚组没有差异 → 方向不一致会被分划分报告如实暴露
    assert stats["holdout"]["primary"]["meanDiff"] == 0.0
    assert stats["holdout"]["primary"]["significant"] is False


def test_secondary_metrics_significance_and_holm_adjustment() -> None:
    runs = _synthetic_runs()
    for run in (r for r in runs if r["arm"] == "json"):
        task_index = int(run["taskId"][1:]) - 1
        run["tokens"] += 300  # 所有任务一致多 300 tokens → 置换检验应显著
        run["steps"] += 1 if task_index % 2 == 0 else -1  # 步数差正负抵消 → 不显著
    stats = analyze_runs(runs)
    sec = stats["all"]["secondary"]
    assert sec["tokens"]["permP"] < ALPHA
    assert sec["tokens"]["holmP"] >= sec["tokens"]["permP"]
    assert sec["tokens"]["holmP"] < ALPHA
    assert sec["tokens"]["significant"] is True
    assert sec["tokens"]["meanDiff"] == 300.0
    assert sec["steps"]["permP"] == 1.0
    assert sec["steps"]["significant"] is False
    wall = stats["all"]["descriptive"]["wallS"]
    assert wall["inferential"] is False
    assert wall["meanDiff"] == -5.0


def test_measurement_error_is_counted_as_failure_not_dropped() -> None:
    runs = _synthetic_runs()
    for run in runs:
        if run["taskId"] == "x01" and run["arm"] == "json" and run["round"] == 1:
            run["taskSuccess"] = False
            run["qualityStatus"] = "not_evaluated"
            run["runError"] = "TimeoutError: boom"
    stats = analyze_runs(runs)
    assert stats["all"]["mcnemar"]["onlyNativePass"] == 1
    assert stats["all"]["equivalence"]["equivalent"] is False  # 1 个不一致任务 → 上界 > 15%
    summary = summarize_runs(runs, "json", split="holdout")
    assert summary["nRuns"] == 24
    assert summary["runErrors"] == 1


def test_conclusion_wording_respects_claims_and_banned_phrases() -> None:
    zero = build_conclusion(analyze_runs(_synthetic_runs()), rounds=2)
    assert zero["bannedPhrasesAbsent"] is True
    assert zero["primarySignificant"] is False
    assert zero["equivalenceEstablished"] is True
    wording = zero["wording"]
    assert "24 个真实任务（12 dev + 12 holdout）· 2 轮 · 2 臂" in wording
    assert "未观察到显著差异" in wording
    assert "±15pp 边际内等价成立" in wording
    assert "judge 不参与推断" in wording
    for banned in ("优于", "更好", "显著提升", "证明等价"):
        assert banned not in wording

    failures = {((f"x{i:02d}"), "native"): True for i in range(1, 13)}
    sig = build_conclusion(analyze_runs(_synthetic_runs(failures=failures)), rounds=2)
    assert sig["primarySignificant"] is True
    assert "观察到显著差异" in sig["wording"]
    assert "json 高于 native" in sig["wording"]
    assert "等价未确立" in sig["wording"]
    assert sig["bannedPhrasesAbsent"] is True


def test_summaries_align_with_runs() -> None:
    runs = _synthetic_runs()
    summary = summarize_runs(runs, "native")
    assert summary["nRuns"] == 48
    assert summary["taskSuccess"] == 48
    assert summary["taskSuccessRate"] == 1.0
    assert summary["citationVerifyRate"] == 1.0
    assert summary["tokens"]["total"] == sum(r["tokens"] for r in runs if r["arm"] == "native")
    holdout = summarize_runs(runs, "json", split="holdout")
    assert holdout["nRuns"] == 24


async def test_run_cross_comparison_refuses_without_model(tmp_path: Path, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", None, raising=False)
    with pytest.raises(ComparisonRefused, match="AW_LLM_API_KEY"):
        await run_cross_comparison(tmp_path / "cross")
    assert not (tmp_path / "cross" / "comparison.json").exists()
