"""评测用小样本统计（纯标准库，无 scipy 依赖）：配对二分类与配对连续量的检验.

只实现跨任务验证预注册（`docs/eval-runs/protocol-cross-task-20261215.md`）用到的检验，
全部带固定随机种子、可复现：

- 精确 McNemar（双侧二项）/ 任务级精确符号检验
- 配对符号翻转置换检验（n<=14 精确枚举，否则固定种子 Monte Carlo）
- 任务级整群 bootstrap 百分位 CI
- Clopper-Pearson 单侧上界（等价性：不一致率上界 < 边际）
- Holm 校正

口径约束：这些函数只做数学，不读取任何运行结果；报告怎么写结论由 `cross_task.py`
的措辞模板约束。
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence

_ZERO_TOL = 1e-12
_HALF = 0.5

DEFAULT_SEED = 20261215
EXACT_ENUM_MAX_N = 14


def exact_binomial_two_sided(k: int, n: int) -> float:
    """精确双侧二项检验 p 值（p=0.5）：min(1, 2 * P(X ≥ k))，与 McNemar/符号检验口径一致."""
    if n <= 0:
        return 1.0
    if k < 0 or k > n:
        raise ValueError(f"k={k} 超出 [0, {n}]")
    numerator: int = sum(math.comb(n, i) for i in range(k, n + 1))
    tail: float = numerator / (2**n)
    return float(min(1.0, 2.0 * tail))


def exact_mcnemar_p(b: int, c: int) -> float:
    """配对 2x2 表的精确 McNemar 双侧 p 值（原假设 b、c 来自同一 Binomial(n, 0.5)）."""
    n = b + c
    if n == 0:
        return 1.0
    return exact_binomial_two_sided(max(b, c), n)


def mcnemar_min_discordant(alpha: float = 0.05) -> int:
    """N 个配对全为同一方向不一致时，达到双侧显著所需的最少不一致对数 d."""
    d = 1
    while exact_mcnemar_p(d, 0) >= alpha:
        d += 1
    return d


def exact_sign_test_p(wins: int, losses: int) -> float:
    """任务级符号检验（平局已剔除）；wins/losses 是方向相反的配对任务数."""
    n = wins + losses
    if n == 0:
        return 1.0
    return exact_binomial_two_sided(max(wins, losses), n)


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def paired_sign_flip_p(
    diffs: Sequence[float],
    *,
    n_resamples: int = 50_000,
    seed: int = DEFAULT_SEED,
) -> tuple[float, str]:
    """配对符号翻转置换检验双侧 p（统计量 = 均值；n<=14 精确枚举，否则 Monte Carlo）.

    零差异全部为 0 时，任意翻转的统计量都等于观测值 → p=1.0。
    """
    values = [float(x) for x in diffs]
    n = len(values)
    if n == 0:
        return 1.0, "empty"
    observed = abs(_mean(values))
    eps = _ZERO_TOL
    if n <= EXACT_ENUM_MAX_N:
        extreme = 0
        total = 1 << n
        for mask in range(total):
            total_sum = 0.0
            for i, value in enumerate(values):
                total_sum += -value if (mask >> i) & 1 else value
            if abs(total_sum / n) >= observed - eps:
                extreme += 1
        return extreme / total, "exact"
    rng = random.Random(seed)  # noqa: S311 - 统计采样固定种子，非密码学用途
    extreme = 0
    for _ in range(n_resamples):
        total_sum = 0.0
        for value in values:
            if rng.random() < _HALF:
                total_sum -= value
            else:
                total_sum += value
        if abs(total_sum / n) >= observed - eps:
            extreme += 1
    return (extreme + 1) / (n_resamples + 1), "monte_carlo"


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    pos = (len(sorted_values) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_values[lo]
    frac = pos - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def paired_bootstrap_ci(
    diffs: Sequence[float],
    *,
    level: float = 0.95,
    n_resamples: int = 10_000,
    seed: int = DEFAULT_SEED,
) -> tuple[float, float]:
    """任务级整群 bootstrap 百分位 CI（重抽任务，而不是重抽轮次）."""
    values = [float(x) for x in diffs]
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    rng = random.Random(seed)  # noqa: S311 - 统计采样固定种子，非密码学用途
    means = sorted(
        sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_resamples)
    )
    alpha = (1.0 - level) / 2.0
    return _quantile(means, alpha), _quantile(means, 1.0 - alpha)


def _binom_cdf_le(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * (p**i) * ((1.0 - p) ** (n - i)) for i in range(k + 1))


def clopper_pearson_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """Clopper-Pearson 精确单侧置信上界：P(X ≤ k | n, p_upper) = alpha."""
    if n <= 0:
        return 1.0
    if k >= n:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if _binom_cdf_le(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def holm_adjust(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni 校正（保持检验族内的单调性）."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 0.0
    for index, (name, p) in enumerate(items):
        running = max(running, min(1.0, (m - index) * p))
        adjusted[name] = running
    return adjusted


def summary_stats(values: Sequence[float]) -> dict[str, float]:
    """描述性统计：n / mean / median / min / max."""
    xs = sorted(float(v) for v in values)
    if not xs:
        return {"n": 0, "mean": 0.0, "median": 0.0, "min": 0.0, "max": 0.0}
    return {
        "n": len(xs),
        "mean": round(_mean(xs), 4),
        "median": round(_quantile(xs, 0.5), 4),
        "min": round(xs[0], 4),
        "max": round(xs[-1], 4),
    }
