"""S4 §6.3 LangGraph 实现对照：自研 Supervisor vs LangGraph StateGraph 编排.

预注册计划见 `docs/eval-runs/protocol-langgraph-20261216.md`（结果未见时写定）：
- 唯一变量 = 编排实现（`custom` = 命令式 `Supervisor`，`langgraph` = `LangGraphSupervisor`）；
- 同 24 个真实任务（12 dev + 12 holdout）、同模型/同工具/同输入/同预算/同确定性质量轴、
  R 轮重复、每（轮次, 任务）内随机化臂顺序；
- 主终点 `task_success` 做任务级配对符号翻转置换检验 + 精确符号检验 + 整群 bootstrap CI +
  精确 McNemar 敏感性 + ±15pp 边际等价性；tokens/steps 做置换 + Holm 校正；wall_s 仅描述。

对照不设通过/失败，退出码恒 0（无密钥/回放模式拒绝出结果）。
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import random
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_workbench.agents.langgraph_supervisor import LangGraphSupervisor
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.config import Settings, get_settings
from agent_workbench.eval.compare import LOCKED, ComparisonRefused, error_report
from agent_workbench.eval.cross_task import TASKS
from agent_workbench.eval.judge import LLMJudge
from agent_workbench.eval.runner import CaseReport, run_case
from agent_workbench.eval.stats import (
    DEFAULT_SEED,
    clopper_pearson_upper,
    exact_mcnemar_p,
    exact_sign_test_p,
    holm_adjust,
    mcnemar_min_discordant,
    paired_bootstrap_ci,
    paired_sign_flip_p,
    summary_stats,
)
from agent_workbench.llm.factory import build_provider

ARMS: tuple[str, ...] = ("custom", "langgraph")
SUPERVISORS: dict[str, Any] = {"custom": Supervisor, "langgraph": LangGraphSupervisor}
ROUNDS_DEFAULT = 2
TASK_PARALLELISM = 2
ARM_ORDER_SEED = 20261216
STATS_SEED = DEFAULT_SEED
ALPHA = 0.05
EQUIVALENCE_MARGIN = 0.15
MIN_ROUNDS = 2
_DIFF_EPS = 1e-12
N_RESAMPLES = 50_000
BOOTSTRAP_RESAMPLES = 10_000
SPLITS: tuple[str, ...] = ("dev", "holdout")
SECONDARY_METRICS: tuple[str, ...] = ("tokens", "steps")
DESCRIPTIVE_METRICS: tuple[str, ...] = ("wallS",)

LOCKED_IMPLEMENTATION: dict[str, Any] = {
    **LOCKED,
    "variable": (
        "orchestration_implementation（custom=命令式 Supervisor，langgraph=StateGraph 编排）"
    ),
    "tool_protocol": "native（生产默认，两臂相同）",
    "rounds": ROUNDS_DEFAULT,
    "task_parallelism": TASK_PARALLELISM,
    "arm_order": "每个（轮次, 任务）内按种子 20261216 随机化两臂顺序，配对按（任务, 轮次）",
    "shared_ops": "agents/supervisor_ops.py（两臂共用同一提示词/重试/回访/记账/记忆实现）",
    "primary_endpoint": (
        "task_success（执行完成 && 确定性质量轴通过 && 引用全部可核验且必引来源已核验）"
    ),
    "primary_test": (
        "任务级配对符号翻转置换检验（n=24；50,000 次 Monte Carlo，种子 20261215），"
        "精确符号检验作交叉核对；精确 McNemar 仅作敏感性"
    ),
    "secondary_test": "tokens/steps 任务级符号翻转置换 + Holm 校正；wall_s 仅描述",
    "equivalence_margin": EQUIVALENCE_MARGIN,
    "analysis_plan": "docs/eval-runs/protocol-langgraph-20261216.md",
}


def _settings_for(
    base: Settings, arm: str, out_dir: Path, round_idx: int, task_id: str
) -> Settings:
    run_dir = out_dir / f"r{round_idx}" / arm / task_id
    return base.model_copy(
        update={
            "tool_protocol": "native",
            "max_steps": LOCKED["max_steps"],
            "budget_tokens": LOCKED["budget_tokens"],
            "concurrency": LOCKED["concurrency"],
            "browser_max_content_chars": LOCKED["browser_max_content_chars"],
            "tool_result_max_chars": LOCKED["tool_result_max_chars"],
            "review_max_rounds": LOCKED["review_max_rounds"],
            "artifacts_dir": run_dir,
            "checkpoint_db": run_dir / "ck.db",
        }
    )


@dataclass(frozen=True)
class _Job:
    round_idx: int
    split: str
    task: Any
    order: tuple[str, ...]


@dataclass(frozen=True)
class _Context:
    out_dir: Path
    base: Settings
    providers: dict[str, Any]
    judges: dict[str, LLMJudge]
    sem: asyncio.Semaphore


def _arm_order(round_idx: int, task_id: str) -> tuple[str, ...]:
    order = list(ARMS)
    rng = random.Random(f"{ARM_ORDER_SEED}:{round_idx}:{task_id}")  # noqa: S311 - 固定种子
    rng.shuffle(order)
    return tuple(order)


def _record(arm: str, job: _Job, report: CaseReport, error: str | None) -> dict[str, Any]:
    return {
        "arm": arm,
        "round": job.round_idx,
        "taskId": job.task.id,
        "split": job.split,
        "taskSuccess": report.task_success,
        "completed": report.completed,
        "qualityStatus": report.quality_status.value,
        "reviewRounds": report.review_rounds,
        "reviewComments": report.review_comments,
        "citationsVerified": report.citations_verified,
        "citationsTotal": report.citations_total,
        "judge": report.judge.score,
        "judgeReason": report.judge.reasons[:400],
        "tokens": int(report.cost.get("tokens", 0)),
        "steps": int(report.cost.get("steps", 0)),
        "wallS": float(report.cost.get("wall_s", 0.0)),
        "runError": error,
        "pairOrder": list(job.order),
    }


async def _run_one(arm: str, job: _Job, ctx: _Context) -> dict[str, Any]:
    try:
        report = await run_case(
            job.task.to_golden(),
            _settings_for(ctx.base, arm, ctx.out_dir, job.round_idx, job.task.id),
            ctx.providers[arm],
            ctx.judges[arm],
            supervisor_cls=SUPERVISORS[arm],
        )
        error: str | None = None
    except Exception as exc:  # noqa: BLE001 - 单次运行失败降级为数据点，不从样本剔除
        report = error_report(job.task.id, exc)
        error = f"{type(exc).__name__}: {exc}"[:400]
    return _record(arm, job, report, error)


async def _run_pair(job: _Job, ctx: _Context) -> list[dict[str, Any]]:
    async with ctx.sem:
        return [await _run_one(arm, job, ctx) for arm in job.order]


def _langgraph_version() -> str | None:
    try:
        return importlib.metadata.version("langgraph")
    except importlib.metadata.PackageNotFoundError:
        return None


def _conditions(base: Settings, arm: str) -> dict[str, Any]:
    return {
        "arm": arm,
        "implementation": SUPERVISORS[arm].__module__ + "." + SUPERVISORS[arm].__name__,
        "tool_protocol": "native",
        "model": base.llm_model,
        "provider": base.llm_provider,
        "base_url": base.llm_base_url,
        "browser_mode": base.browser_mode,
        "tools": "default_registry（fake browser，按 pages 伺服真实文档/源码原文）",
        "task_parallelism": TASK_PARALLELISM,
        "langgraph_version": _langgraph_version(),
    }


async def run_langgraph_comparison(out_dir: Path, rounds: int = ROUNDS_DEFAULT) -> dict[str, Any]:
    """按预注册计划跑完 R 轮、24 任务、2 臂实现对照，落盘原始记录与统计结果。"""
    base = get_settings()
    if base.llm_api_key is None:
        raise ComparisonRefused("LangGraph 实现对照需要真实模型（AW_LLM_API_KEY 未配置）")
    if base.llm_mode == "replay":
        raise ComparisonRefused("回放模式下同一份记录会喂给两臂，不构成对照")
    if rounds < MIN_ROUNDS:
        raise ComparisonRefused("预注册要求每个任务至少 2 轮重复，rounds 必须 >= 2")
    await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)

    provider_settings = base.model_copy(update={"tool_protocol": "native"})
    providers = {arm: build_provider(provider_settings, "research") for arm in ARMS}
    judges = {arm: LLMJudge(providers[arm]) for arm in ARMS}
    ctx = _Context(
        out_dir=out_dir,
        base=base,
        providers=providers,
        judges=judges,
        sem=asyncio.Semaphore(TASK_PARALLELISM),
    )
    jobs = [
        _Job(round_idx, split, task, _arm_order(round_idx, task.id))
        for round_idx in range(1, rounds + 1)
        for split, task in TASKS
    ]
    coros: list[Awaitable[list[dict[str, Any]]]] = [_run_pair(job, ctx) for job in jobs]
    batches = await asyncio.gather(*coros)
    runs: list[dict[str, Any]] = sorted(
        [run for batch in batches for run in batch],
        key=lambda r: (r["round"], r["taskId"], r["arm"]),
    )
    run_errors = [
        {"round": r["round"], "taskId": r["taskId"], "arm": r["arm"], "error": r["runError"]}
        for r in runs
        if r["runError"]
    ]

    stats = analyze_runs(runs)
    summaries = {
        "all": {arm: summarize_runs(runs, arm) for arm in ARMS},
        "dev": {arm: summarize_runs(runs, arm, split="dev") for arm in ARMS},
        "holdout": {arm: summarize_runs(runs, arm, split="holdout") for arm in ARMS},
    }
    conclusion = build_conclusion(stats, rounds=rounds)
    report: dict[str, Any] = {
        "layer": "langgraph_implementation_comparison",
        "protocol": "docs/eval-runs/protocol-langgraph-20261216.md",
        "generatedAt": datetime.now(UTC).isoformat(),
        "variable": "orchestration_implementation",
        "arms": list(ARMS),
        "rounds": rounds,
        "locked": {**LOCKED_IMPLEMENTATION, "rounds": rounds},
        "conditions": {arm: _conditions(base, arm) for arm in ARMS},
        "inputs": [
            {
                "taskId": task.id,
                "split": split,
                "goal": task.goal,
                "sources": list(task.source_meta),
                "requiredKeywords": list(task.required_keywords),
            }
            for split, task in TASKS
        ],
        "summaries": summaries,
        "stats": stats,
        "perTask": stats["all"]["perTask"],
        "conclusion": conclusion,
        "runErrors": run_errors,
        "deviations": [],
        "runs": runs,
    }
    (out_dir / "comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


# ---------------------------------------------------------------------------
# 纯函数分析层（不读模型、不读磁盘；可用合成数据单测）
# ---------------------------------------------------------------------------


def _task_ids(runs: list[dict[str, Any]]) -> list[str]:
    seen: dict[str, str] = {}
    for run in runs:
        seen.setdefault(run["taskId"], run["split"])
    return sorted(seen)


def _rounds_of(runs: list[dict[str, Any]]) -> list[int]:
    return sorted({int(r["round"]) for r in runs})


def _task_level_rows(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按任务聚合两臂各指标（轮次上取均值），并给出配对差（langgraph - custom）."""
    lookup = {(int(r["round"]), r["taskId"], r["arm"]): r for r in runs}
    rounds = _rounds_of(runs)
    rows: list[dict[str, Any]] = []
    for task_id in _task_ids(runs):
        split = next(r["split"] for r in runs if r["taskId"] == task_id)
        row: dict[str, Any] = {"taskId": task_id, "split": split}
        for arm in ARMS:
            cells = [lookup[(rd, task_id, arm)] for rd in rounds if (rd, task_id, arm) in lookup]
            row[arm] = {
                "n": len(cells),
                "successes": sum(1 for c in cells if c["taskSuccess"]),
                "successRate": (
                    sum(1 for c in cells if c["taskSuccess"]) / len(cells) if cells else 0.0
                ),
                "tokensMean": summary_stats([c["tokens"] for c in cells])["mean"],
                "stepsMean": summary_stats([c["steps"] for c in cells])["mean"],
                "wallSMean": summary_stats([c["wallS"] for c in cells])["mean"],
                "citationsVerified": sum(int(c["citationsVerified"]) for c in cells),
                "citationsTotal": sum(int(c["citationsTotal"]) for c in cells),
                "judgeMean": summary_stats([c["judge"] for c in cells])["mean"],
            }
        row["diff"] = {
            "successRate": round(row["langgraph"]["successRate"] - row["custom"]["successRate"], 6),
            "tokens": round(row["langgraph"]["tokensMean"] - row["custom"]["tokensMean"], 2),
            "steps": round(row["langgraph"]["stepsMean"] - row["custom"]["stepsMean"], 2),
            "wallS": round(row["langgraph"]["wallSMean"] - row["custom"]["wallSMean"], 2),
        }
        rows.append(row)
    return rows


def _paired_block(runs: list[dict[str, Any]], rounds: list[int]) -> dict[str, Any]:
    rows = _task_level_rows(runs)
    task_ids = [r["taskId"] for r in rows]
    lookup = {(int(r["round"]), r["taskId"], r["arm"]): r for r in runs}
    n_tasks = len(rows)
    n_pairs = 0
    both_pass = only_langgraph = only_custom = both_fail = 0
    for task_id in task_ids:
        for rd in rounds:
            cus = lookup.get((rd, task_id, "custom"))
            lgg = lookup.get((rd, task_id, "langgraph"))
            if cus is None or lgg is None:
                continue
            n_pairs += 1
            c_ok, l_ok = bool(cus["taskSuccess"]), bool(lgg["taskSuccess"])
            if c_ok and l_ok:
                both_pass += 1
            elif l_ok and not c_ok:
                only_langgraph += 1
            elif c_ok and not l_ok:
                only_custom += 1
            else:
                both_fail += 1

    diffs = [float(r["diff"]["successRate"]) for r in rows]
    mean_diff = round(sum(diffs) / n_tasks, 6) if n_tasks else 0.0
    perm_p, perm_method = paired_sign_flip_p(diffs, n_resamples=N_RESAMPLES, seed=STATS_SEED)
    wins = sum(1 for d in diffs if d > _DIFF_EPS)
    losses = sum(1 for d in diffs if d < -_DIFF_EPS)
    ties = n_tasks - wins - losses
    sign_p = exact_sign_test_p(wins, losses)
    ci_low, ci_high = paired_bootstrap_ci(diffs, n_resamples=BOOTSTRAP_RESAMPLES, seed=STATS_SEED)
    discordant_tasks = 0
    for task_id in task_ids:
        if any(
            bool(lookup[(rd, task_id, "custom")]["taskSuccess"])
            != bool(lookup[(rd, task_id, "langgraph")]["taskSuccess"])
            for rd in rounds
            if (rd, task_id, "custom") in lookup and (rd, task_id, "langgraph") in lookup
        ):
            discordant_tasks += 1
    cp_upper = clopper_pearson_upper(discordant_tasks, n_tasks, alpha=ALPHA) if n_tasks else 1.0
    mcnemar_p = exact_mcnemar_p(only_langgraph, only_custom)

    secondary: dict[str, Any] = {}
    raw_p: dict[str, float] = {}
    for metric in SECONDARY_METRICS:
        metric_diffs = [float(r["diff"][metric]) for r in rows]
        p_value, method = paired_sign_flip_p(metric_diffs, n_resamples=N_RESAMPLES, seed=STATS_SEED)
        lo, hi = paired_bootstrap_ci(metric_diffs, n_resamples=BOOTSTRAP_RESAMPLES, seed=STATS_SEED)
        raw_p[metric] = p_value
        secondary[metric] = {
            "meanDiff": round(sum(metric_diffs) / n_tasks, 2) if n_tasks else 0.0,
            "medianDiff": summary_stats(metric_diffs)["median"],
            "permP": round(p_value, 6),
            "method": method,
            "ci95": [round(lo, 2), round(hi, 2)],
        }
    holm = holm_adjust(raw_p)
    for metric, adjusted in holm.items():
        secondary[metric]["holmP"] = round(adjusted, 6)
        secondary[metric]["significant"] = adjusted < ALPHA

    descriptive: dict[str, Any] = {}
    for metric in DESCRIPTIVE_METRICS:
        metric_diffs = [float(r["diff"][metric]) for r in rows]
        lo, hi = paired_bootstrap_ci(metric_diffs, n_resamples=BOOTSTRAP_RESAMPLES, seed=STATS_SEED)
        descriptive[metric] = {
            "meanDiff": round(sum(metric_diffs) / n_tasks, 2) if n_tasks else 0.0,
            "medianDiff": summary_stats(metric_diffs)["median"],
            "ci95": [round(lo, 2), round(hi, 2)],
            "inferential": False,
        }

    return {
        "nTasks": n_tasks,
        "nPairs": n_pairs,
        "perTask": rows,
        "primary": {
            "endpoint": "task_success",
            "unit": "task（各臂轮次均值之差，langgraph - custom）",
            "meanDiff": mean_diff,
            "permP": round(perm_p, 6),
            "permMethod": perm_method,
            "nResamples": N_RESAMPLES if perm_method == "monte_carlo" else None,
            "seed": STATS_SEED,
            "signTest": {
                "winsLanggraph": wins,
                "winsCustom": losses,
                "ties": ties,
                "exactP": round(sign_p, 6),
            },
            "bootstrapCi95": [round(ci_low, 6), round(ci_high, 6)],
            "significant": perm_p < ALPHA,
        },
        "mcnemar": {
            "nPairs": n_pairs,
            "bothPass": both_pass,
            "onlyLanggraphPass": only_langgraph,
            "onlyCustomPass": only_custom,
            "bothFail": both_fail,
            "exactP": round(mcnemar_p, 6),
            "minDiscordantForSig": mcnemar_min_discordant(ALPHA),
            "role": "敏感性检验（同任务两轮可能相关，不满足独立性假设）",
        },
        "equivalence": {
            "margin": EQUIVALENCE_MARGIN,
            "discordantTasks": discordant_tasks,
            "nTasks": n_tasks,
            "clopperPearsonUpper": round(cp_upper, 6),
            "equivalent": cp_upper < EQUIVALENCE_MARGIN,
            "basis": "任务级不一致率 95% 单侧精确上界 < 边际（|成功率差| ≤ 不一致率）",
        },
        "secondary": secondary,
        "descriptive": descriptive,
    }


def analyze_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """主分析（全部 24 任务）+ 探索性亚组（dev/holdout）."""
    rounds = _rounds_of(runs)
    by_split = {"all": runs}
    for split in SPLITS:
        subset = [r for r in runs if r["split"] == split]
        if subset:
            by_split[split] = subset
    result: dict[str, Any] = {}
    for key, subset in by_split.items():
        block = _paired_block(subset, _rounds_of(subset))
        block["exploratory"] = key != "all"
        block["splits"] = sorted({r["split"] for r in subset})
        result[key] = block
    result["rounds"] = rounds
    result["alpha"] = ALPHA
    return result


def summarize_runs(
    runs: list[dict[str, Any]], arm: str, split: str | None = None
) -> dict[str, Any]:
    subset = [r for r in runs if r["arm"] == arm and (split is None or r["split"] == split)]
    n = len(subset)
    tokens = [float(r["tokens"]) for r in subset]
    steps = [float(r["steps"]) for r in subset]
    wall = [float(r["wallS"]) for r in subset]
    judge = [float(r["judge"]) for r in subset]
    verified = sum(int(r["citationsVerified"]) for r in subset)
    total = sum(int(r["citationsTotal"]) for r in subset)
    successes = sum(1 for r in subset if r["taskSuccess"])
    return {
        "nRuns": n,
        "taskSuccess": successes,
        "taskSuccessRate": round(successes / n, 4) if n else None,
        "completedRate": round(sum(1 for r in subset if r["completed"]) / n, 4) if n else None,
        "citationsVerified": verified,
        "citationsTotal": total,
        "citationVerifyRate": round(verified / total, 4) if total else None,
        "tokens": {"total": int(sum(tokens)), **summary_stats(tokens)},
        "steps": {"total": int(sum(steps)), **summary_stats(steps)},
        "wallS": summary_stats(wall),
        "judgeMean": summary_stats(judge)["mean"],
        "reviewRoundsMean": (
            round(sum(int(r["reviewRounds"]) for r in subset) / n, 4) if n else None
        ),
        "runErrors": sum(1 for r in subset if r["runError"]),
    }


def build_conclusion(stats: dict[str, Any], *, rounds: int) -> dict[str, Any]:
    """按预注册模板生成结论措辞：只陈述数据支持的判断，禁止词不出现."""
    block = stats["all"]
    primary = block["primary"]
    equiv = block["equivalence"]
    secondary = block["secondary"]
    descriptive = block["descriptive"]
    dev_n = stats.get("dev", {}).get("nTasks", 0)
    holdout_n = stats.get("holdout", {}).get("nTasks", 0)
    n_tasks = block["nTasks"]

    if primary["significant"]:
        direction = "langgraph 高于 custom" if primary["meanDiff"] > 0 else "custom 高于 langgraph"
        lead = (
            f"任务级配对符号翻转置换检验 p={primary['permP']:.4f}（alpha={ALPHA}），"
            f"观察到显著差异（{direction}，均值差 {primary['meanDiff']:+.4f}，"
            f"95% CI [{primary['bootstrapCi95'][0]:+.4f}, {primary['bootstrapCi95'][1]:+.4f}]）"
        )
    else:
        lead = (
            f"任务级配对符号翻转置换检验 p={primary['permP']:.4f}（alpha={ALPHA}），"
            f"未观察到显著差异（均值差 {primary['meanDiff']:+.4f}，"
            f"95% CI [{primary['bootstrapCi95'][0]:+.4f}, {primary['bootstrapCi95'][1]:+.4f}]）"
        )

    if equiv["equivalent"]:
        eq_text = (
            f"任务级不一致率 95% 上界 {equiv['clopperPearsonUpper'] * 100:.1f}%，"
            f"±{EQUIVALENCE_MARGIN * 100:.0f}pp 边际内等价成立"
        )
    else:
        eq_text = (
            f"任务级不一致率 95% 上界 {equiv['clopperPearsonUpper'] * 100:.1f}%，"
            f"±{EQUIVALENCE_MARGIN * 100:.0f}pp 边际内等价未确立"
        )

    cost_parts: list[str] = []
    for metric in SECONDARY_METRICS:
        item = secondary[metric]
        verdict = "显著" if item["significant"] else "不显著"
        cost_parts.append(
            f"{metric} 任务级置换 p={item['permP']:.4f}、Holm 校正 p={item['holmP']:.4f}"
            f"（{verdict}，均值差 {item['meanDiff']:+.1f}）"
        )
    for metric in DESCRIPTIVE_METRICS:
        item = descriptive[metric]
        cost_parts.append(
            f"{metric} 仅描述（均值差 {item['meanDiff']:+.1f}s，"
            f"95% CI [{item['ci95'][0]:+.1f}, {item['ci95'][1]:+.1f}]）"
        )

    wording = (
        f"实现对照结论（限定范围）：{n_tasks} 个真实任务（{dev_n} dev + {holdout_n} holdout）"
        f"· {rounds} 轮 · 2 臂，同模型/同工具/同输入/同预算，task_success 为确定性判据，"
        f"变量为编排实现（custom=命令式 Supervisor，langgraph=StateGraph）。{lead}；{eq_text}。"
        + "；".join(cost_parts)
        + "。judge 不参与推断。结论只适用于本任务集与本次运行。"
    )
    return {
        "wording": wording,
        "primarySignificant": primary["significant"],
        "equivalenceEstablished": equiv["equivalent"],
        "equivalenceMargin": EQUIVALENCE_MARGIN,
        "alpha": ALPHA,
        "bannedPhrasesAbsent": all(
            banned not in wording for banned in ("优于", "更好", "显著提升", "证明等价")
        ),
    }
