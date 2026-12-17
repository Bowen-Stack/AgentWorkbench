"""LangGraph 实现对照（eval/langgraph_compare.py）的离线可验部分.

守住的是：预注册锁定的条件与变量、两臂共用同一评测集/任务集、分析函数在合成数据上
给出正确的显著性/等价性判断、措辞不含禁止说法、记录字段与 cross-task 同构。
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("langgraph")

from agent_workbench.eval.cross_task import TASKS
from agent_workbench.eval.langgraph_compare import (
    ALPHA,
    ARMS,
    EQUIVALENCE_MARGIN,
    LOCKED_IMPLEMENTATION,
    analyze_runs,
    build_conclusion,
    summarize_runs,
)


def _synthetic_runs(
    *,
    n_tasks: int = 24,
    rounds: int = 2,
    failures: dict[tuple[str, str], bool] | None = None,
    token_bias: float = 0.0,
    step_bias: float = 0.0,
) -> list[dict[str, Any]]:
    failures = failures or {}
    runs: list[dict[str, Any]] = []
    for index in range(n_tasks):
        task_id = f"t{index + 1:02d}" if index < 12 else f"x{index - 11:02d}"
        split = "dev" if index < 12 else "holdout"
        for rd in range(1, rounds + 1):
            for arm in ARMS:
                ok = not failures.get((task_id, arm), False)
                tokens = 1000 + index * 10 + (token_bias if arm == "langgraph" else 0.0)
                steps = 4 if arm == "custom" else 4 + step_bias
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
                        "citationsTotal": 2 if ok else 0,
                        "judge": 0.8 if ok else 0.0,
                        "judgeReason": "",
                        "tokens": tokens,
                        "steps": steps,
                        "wallS": 10.0,
                        "runError": None,
                        "pairOrder": ["custom", "langgraph"],
                    }
                )
    return runs


def test_locked_conditions_and_arms_are_explicit() -> None:
    assert ARMS == ("custom", "langgraph")
    for key in (
        "variable",
        "rounds",
        "task_parallelism",
        "arm_order",
        "shared_ops",
        "primary_endpoint",
        "primary_test",
        "secondary_test",
        "equivalence_margin",
        "analysis_plan",
    ):
        assert key in LOCKED_IMPLEMENTATION
    assert LOCKED_IMPLEMENTATION["tool_protocol"].startswith("native")
    assert LOCKED_IMPLEMENTATION["quality_axis"].startswith("DeterministicReviewer")
    assert LOCKED_IMPLEMENTATION["rounds"] == 2
    assert EQUIVALENCE_MARGIN == 0.15
    assert ALPHA == 0.05


def test_comparison_uses_same_24_real_tasks() -> None:
    assert len(TASKS) == 24
    assert sum(1 for split, _ in TASKS if split == "dev") == 12
    assert sum(1 for split, _ in TASKS if split == "holdout") == 12


def test_identical_arms_show_no_difference_and_equivalence() -> None:
    runs = _synthetic_runs()
    stats = analyze_runs(runs)
    block = stats["all"]
    assert block["nTasks"] == 24
    assert block["nPairs"] == 48
    assert block["primary"]["meanDiff"] == 0.0
    assert block["primary"]["permP"] == 1.0
    assert block["primary"]["significant"] is False
    assert block["primary"]["signTest"] == {
        "winsLanggraph": 0,
        "winsCustom": 0,
        "ties": 24,
        "exactP": 1.0,
    }
    assert block["equivalence"]["discordantTasks"] == 0
    assert block["equivalence"]["equivalent"] is True
    conclusion = build_conclusion(stats, rounds=2)
    assert conclusion["primarySignificant"] is False
    assert conclusion["bannedPhrasesAbsent"] is True
    for banned in ("优于", "更好", "显著提升", "证明等价"):
        assert banned not in conclusion["wording"]
    assert "24 个真实任务" in conclusion["wording"]
    assert "2 轮" in conclusion["wording"]
    assert "custom" in conclusion["wording"] and "langgraph" in conclusion["wording"]


def test_failure_on_one_arm_is_counted_not_dropped() -> None:
    runs = _synthetic_runs(failures={("t01", "langgraph"): True})
    stats = analyze_runs(runs)
    block = stats["all"]
    assert block["nTasks"] == 24
    assert block["primary"]["meanDiff"] == round(-1 / 24, 6)
    assert block["primary"]["signTest"]["winsLanggraph"] == 0
    assert block["primary"]["signTest"]["winsCustom"] == 1
    assert block["primary"]["signTest"]["ties"] == 23
    assert block["equivalence"]["discordantTasks"] == 1
    # 1/24 不一致的 CP 95% 单侧上界高于 0.15 边际，不能宣称等价（样本量不足）
    assert block["equivalence"]["equivalent"] is False
    row = next(r for r in block["perTask"] if r["taskId"] == "t01")
    assert row["custom"]["successRate"] == 1.0
    assert row["langgraph"]["successRate"] == 0.0
    assert row["diff"]["successRate"] == -1.0


def test_cost_bias_is_detected_but_kept_separate_from_quality() -> None:
    runs = _synthetic_runs(token_bias=500.0, step_bias=2.0)
    stats = analyze_runs(runs)
    block = stats["all"]
    assert block["primary"]["significant"] is False
    assert block["secondary"]["tokens"]["meanDiff"] == 500.0
    assert block["secondary"]["tokens"]["significant"] is True
    assert block["secondary"]["steps"]["meanDiff"] == 2.0
    assert block["secondary"]["steps"]["significant"] is True
    assert block["descriptive"]["wallS"]["inferential"] is False
    conclusion = build_conclusion(stats, rounds=2)
    assert conclusion["bannedPhrasesAbsent"] is True
    for banned in ("优于", "更好", "显著提升", "证明等价"):
        assert banned not in conclusion["wording"]


def test_summaries_split_by_arm_and_split() -> None:
    runs = _synthetic_runs(failures={("t01", "langgraph"): True})
    custom_all = summarize_runs(runs, "custom")
    lg_all = summarize_runs(runs, "langgraph")
    assert custom_all["taskSuccess"] == 48
    assert custom_all["nRuns"] == 48
    assert lg_all["taskSuccess"] == 46
    dev_lg = summarize_runs(runs, "langgraph", split="dev")
    assert dev_lg["nRuns"] == 24
    assert dev_lg["taskSuccess"] == 22
    holdout = summarize_runs(runs, "langgraph", split="holdout")
    assert holdout["taskSuccess"] == 24
    assert custom_all["citationsTotal"] == 96
