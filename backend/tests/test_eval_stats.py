"""跨任务验证统计函数（eval/stats.py）的纯函数单测：数值已知答案 + 退化边界."""

from __future__ import annotations

import pytest

from agent_workbench.eval.stats import (
    clopper_pearson_upper,
    exact_mcnemar_p,
    exact_sign_test_p,
    holm_adjust,
    mcnemar_min_discordant,
    paired_bootstrap_ci,
    paired_sign_flip_p,
    summary_stats,
)


def test_exact_mcnemar_zero_discordant_is_one() -> None:
    assert exact_mcnemar_p(0, 0) == 1.0


def test_exact_mcnemar_symmetric_and_known_values() -> None:
    assert exact_mcnemar_p(6, 0) == pytest.approx(2 / 64)
    assert exact_mcnemar_p(2, 0) == pytest.approx(0.5)
    assert exact_mcnemar_p(3, 1) == exact_mcnemar_p(1, 3)
    # b=c 时两侧等价，p=1
    assert exact_mcnemar_p(4, 4) == pytest.approx(1.0)


def test_mcnemar_min_discordant_matches_definition() -> None:
    d = mcnemar_min_discordant(0.05)
    assert d == 6
    assert exact_mcnemar_p(d, 0) < 0.05
    assert exact_mcnemar_p(d - 1, 0) >= 0.05


def test_exact_sign_test_drops_ties_and_is_two_sided() -> None:
    assert exact_sign_test_p(0, 0) == 1.0
    assert exact_sign_test_p(12, 0) < 0.01
    assert exact_sign_test_p(12, 0) == exact_sign_test_p(0, 12)
    assert exact_sign_test_p(3, 3) == pytest.approx(1.0)


def test_sign_flip_permutation_all_zero_is_one() -> None:
    p, method = paired_sign_flip_p([0.0] * 24)
    assert p == 1.0
    assert method == "monte_carlo"  # n=24 > 14


def test_sign_flip_permutation_exact_for_small_n_and_detects_shift() -> None:
    p, method = paired_sign_flip_p([1.0] * 12)
    assert method == "exact"
    assert p == pytest.approx(2 / 2**12)  # 只有全正/全负两个翻转达到统计量 1.0
    tiny, _ = paired_sign_flip_p([0.0, 0.0, 0.5, -0.5])
    assert tiny == pytest.approx(1.0)


def test_sign_flip_permutation_is_seeded_and_heavy_tail_raises_p() -> None:
    diffs = [0.5] * 10 + [0.0] * 14
    p1, method = paired_sign_flip_p(diffs, n_resamples=2000, seed=7)
    p2, _ = paired_sign_flip_p(diffs, n_resamples=2000, seed=7)
    assert method == "monte_carlo"
    assert p1 == p2
    noisy = [1.0] * 12 + [-1.0] * 12
    p_noisy, _ = paired_sign_flip_p(noisy, n_resamples=2000, seed=7)
    assert p_noisy > 0.5


def test_bootstrap_ci_brackets_mean_and_is_seeded() -> None:
    diffs = [0.5] * 10 + [0.0] * 14
    lo, hi = paired_bootstrap_ci(diffs, n_resamples=2000, seed=7)
    mean = sum(diffs) / len(diffs)
    assert lo <= mean <= hi
    assert (lo, hi) == paired_bootstrap_ci(diffs, n_resamples=2000, seed=7)
    assert lo >= 0.0
    # 全 0 差值时退化到 [0, 0]，报告须用不一致率上界而不是这个 CI 做等价判断
    assert paired_bootstrap_ci([0.0] * 24, n_resamples=500, seed=7) == (0.0, 0.0)


def test_clopper_pearson_upper_known_boundaries() -> None:
    # 0/n 的精确 95% 单侧上界 = 1 - 0.05^(1/n)
    assert clopper_pearson_upper(0, 24, 0.05) == pytest.approx(1 - 0.05 ** (1 / 24), abs=1e-4)
    assert clopper_pearson_upper(0, 48, 0.05) == pytest.approx(1 - 0.05 ** (1 / 48), abs=1e-4)
    assert clopper_pearson_upper(24, 24, 0.05) == 1.0
    # 上界随观测事件数单调
    assert clopper_pearson_upper(1, 24, 0.05) > clopper_pearson_upper(0, 24, 0.05)


def test_holm_adjust_monotone_and_capped_at_one() -> None:
    adjusted = holm_adjust({"a": 0.01, "b": 0.02, "c": 0.03})
    assert adjusted["a"] == pytest.approx(0.03)
    assert adjusted["b"] == pytest.approx(0.04)
    assert adjusted["c"] == pytest.approx(0.04)  # 保持单调
    assert holm_adjust({"x": 0.6, "y": 0.9})["x"] == pytest.approx(1.0)


def test_summary_stats_basic() -> None:
    stats = summary_stats([1.0, 3.0, 2.0])
    assert stats == {"n": 3, "mean": 2.0, "median": 2.0, "min": 1.0, "max": 3.0}
    assert summary_stats([])["n"] == 0
