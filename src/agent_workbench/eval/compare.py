"""真实任务对照骨架：同模型 / 同工具 / 同输入 / 同预算 / 同评分，仅一个变量不同。

**与 golden set 的分工**

- `golden.py` 的 5 个任务是为评测手写的网页 fixture，只做**链路冒烟**，不得用于
  任何「效果」结论（见 `smoke.py` 与文档口径）；
- 本模块的 12 个任务跑在**仓库真实文档原文**上（逐字读取，sha256 留档），
  任务目标与输入都是真实的，只固定了两个变量：`tool_protocol` 取 `native` 与 `json`。

**锁定的条件**（`LOCKED` 逐项写进报告，缺一项对照就不成立）

模型、base_url、工具集、输入内容（sha256）、最大步数、token 预算、
**确定性质量轴**、并发、单次内容截断长度。`temperature` 不在本项目配置面内
（`openai_compat` 不发送该字段），两臂因此共享同一默认值——报告里如实写
「未暴露、两臂相同」，不写「已设为 0」。

**质量轴已确定性化（2026-12-15）**：评测链路的质量评审用
`eval/quality.py::DeterministicReviewer`（必答要素 / 必引来源摘录与 URL / 报告标题）
替代同源 LLM `Reviewer`；`task_success` 的执行、质量、引用三项全部是机械判据，
不依赖同源 judge。`LLMJudge` 仍在每任务跑一次，但只作低可信交叉参考
（`judgeMean` 不参与 `task_success`，也不参与任何门禁）。

**结论措辞**：可在限定范围内下「同条件对照结论」（见 `WORDING`），但 n=12 单轮
不支持统计显著性，也不外推到本任务集之外；仍不写「A 优于 B」「显著提升」。
对照结果**不设通过/失败**，避免把对照结论变成新的门禁。
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_workbench.config import Settings, get_settings
from agent_workbench.core.models import QualityStatus
from agent_workbench.eval.golden import GoldenTask
from agent_workbench.eval.judge import RUBRIC, JudgeScore, LLMJudge
from agent_workbench.eval.runner import CaseReport, run_case
from agent_workbench.llm.factory import build_provider

REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_HOST = "https://aw-eval.local"

# 两臂唯一不同的变量
ARMS: tuple[str, ...] = ("native", "json")

LOCKED: dict[str, Any] = {
    "max_steps": 24,
    "budget_tokens": 120_000,
    "concurrency": 2,
    "browser_max_content_chars": 30_000,
    "tool_result_max_chars": 8_000,
    "review_max_rounds": 2,
    "judge_rubric": RUBRIC,
    "quality_axis": (
        "DeterministicReviewer（必答要素关键词 / 必引来源摘录与 URL / 报告含标题），非 LLM Reviewer"
    ),
    "judge_role": "LLMJudge 只作低可信交叉参考，不参与 task_success 与门禁",
    "temperature": "未暴露：openai_compat 不发送 temperature，两臂取同一 provider 默认值",
    "scoring": (
        "task_success = 执行完成 && 确定性质量轴通过 && "
        "（要求引用时全部引用可核验且每个必引来源 URL 已被核验）"
    ),
}

WORDING = (
    "同条件对照结论（限定范围）：n=12 单轮、同模型/同工具/同输入/同预算；"
    "task_success 的执行、质量、引用三项均为确定性判据（质量轴已由同源 Reviewer 换成机械判据），"
    "不依赖同源 judge。结论只适用于本任务集与本次运行，n=12 单轮不支持统计显著性或跨任务泛化。"
)


@dataclass(frozen=True)
class RealTask:
    id: str
    goal: str
    sources: tuple[str, ...]
    required_keywords: tuple[str, ...]
    pages: dict[str, str] = field(default_factory=dict)
    source_meta: tuple[dict[str, str], ...] = ()

    @property
    def required_citations(self) -> list[str]:
        return [f"{EVAL_HOST}/{Path(s).as_posix()}" for s in self.sources]

    def to_golden(self) -> GoldenTask:
        """转成执行器认识的任务类型：goal 里补上可用来源，避免模型去搜公网。"""
        return GoldenTask(
            id=self.id,
            goal=self.goal
            + "\n可用来源（直接用 browser.fetch_page 抓取，不要搜索外网）："
            + "、".join(self.required_citations),
            pages=self.pages,
            required_keywords=list(self.required_keywords),
            required_citations=self.required_citations,
        )


def wrap_page(title: str, text: str) -> str:
    """把原文逐字包进 HTML：只加外壳，不改一个字符，便于引用逐字回访。"""
    return (
        f"<html><head><title>{html.escape(title)}</title></head><body>"
        f"<h1>{html.escape(title)}</h1><pre>{html.escape(text)}</pre></body></html>"
    )


def load_source(rel: str) -> tuple[str, str]:
    text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), text


_TASK_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "t01",
        "sources": ("README.md", "docs/ARCHITECTURE.md"),
        "goal": "调研本项目的核心组件构成与 research 模式的运行时数据流",
        "keywords": ("Supervisor", "MessageBus"),
    },
    {
        "id": "t02",
        "sources": ("docs/SECURITY.md", "README.md"),
        "goal": "调研本项目的六层安全防线与工具白名单机制",
        "keywords": ("L1", "L6", "白名单"),
    },
    {
        "id": "t03",
        "sources": ("docs/OPERATIONS.md", "README.md"),
        "goal": "调研模型与运行方式相关的环境变量配置，并说明 docker compose 启动路径",
        "keywords": ("AW_LLM_MODEL", "docker compose"),
    },
    {
        "id": "t04",
        "sources": ("docs/API.md", "docs/ARCHITECTURE.md"),
        "goal": "调研 HTTP 接口、SSE 事件流与事件类型的组织方式",
        "keywords": ("SSE", "EventType"),
    },
    {
        "id": "t05",
        "sources": ("docs/PLAN.md", "docs/OPERATIONS.md"),
        "goal": "调研本项目的评测设计与 LLM 录制回放机制",
        "keywords": ("评测", "回放"),
    },
    {
        "id": "t06",
        "sources": ("docs/ROADMAP.md", "docs/INDEX.md"),
        "goal": "调研路线图中 P0 止血阶段的范围与验收口径",
        "keywords": ("P0", "止血"),
    },
    {
        "id": "t07",
        "sources": ("docs/INDEX.md", "docs/CONTRIBUTING.md"),
        "goal": "调研文档体系的阅读顺序、可信度说明与维护规则",
        "keywords": ("可靠", "维护"),
    },
    {
        "id": "t08",
        "sources": ("docs/SECURITY.md", "docs/OPERATIONS.md"),
        "goal": "调研代码执行沙箱的隔离手段与已知缺口",
        "keywords": ("沙箱", "缺口"),
    },
    {
        "id": "t09",
        "sources": ("docs/CONTRIBUTING.md", "README.md"),
        "goal": "调研测试约定与质量检查命令",
        "keywords": ("pytest", "ruff"),
    },
    {
        "id": "t10",
        "sources": ("docs/OPERATIONS.md", "docs/ARCHITECTURE.md"),
        "goal": "调研本项目的部署方式与运行环境要求",
        "keywords": ("部署", "环境要求"),
    },
    {
        "id": "t11",
        "sources": ("docs/PLAN.md", "docs/API.md"),
        "goal": "调研可观测性设计：trace、OTel 与 SSE 事件的关系",
        "keywords": ("OTel", "trace"),
    },
    {
        "id": "t12",
        "sources": ("docs/PLAN.md", "README.md"),
        "goal": "调研本项目声明的已知限制与降级策略",
        "keywords": ("限制", "降级"),
    },
)


def build_tasks() -> tuple[RealTask, ...]:
    """按真实文件构建任务集；关键词必须真的出现在所投喂的原文里，否则直接报错。"""
    tasks: list[RealTask] = []
    for spec in _TASK_SPECS:
        pages: dict[str, str] = {}
        metas: list[dict[str, str]] = []
        corpus: list[str] = []
        for rel in spec["sources"]:
            sha, text = load_source(rel)
            url = f"{EVAL_HOST}/{rel}"
            pages[url] = wrap_page(rel, text)
            corpus.append(text)
            metas.append({"path": rel, "url": url, "sha256": sha, "chars": str(len(text))})
        joined = "\n".join(corpus)
        missing = [k for k in spec["keywords"] if k not in joined]
        if missing:
            raise ValueError(f"{spec['id']} 的关键词不在所投喂原文中: {missing}")
        tasks.append(
            RealTask(
                id=spec["id"],
                goal=spec["goal"],
                sources=spec["sources"],
                required_keywords=spec["keywords"],
                pages=pages,
                source_meta=tuple(metas),
            )
        )
    return tuple(tasks)


REAL_TASKS: tuple[RealTask, ...] = build_tasks()


def _arm_settings(base: Settings, arm: str, out_dir: Path, task_id: str) -> Settings:
    return base.model_copy(
        update={
            "tool_protocol": arm,
            "max_steps": LOCKED["max_steps"],
            "budget_tokens": LOCKED["budget_tokens"],
            "concurrency": LOCKED["concurrency"],
            "browser_max_content_chars": LOCKED["browser_max_content_chars"],
            "tool_result_max_chars": LOCKED["tool_result_max_chars"],
            "review_max_rounds": LOCKED["review_max_rounds"],
            "artifacts_dir": out_dir / arm / task_id,
            "checkpoint_db": out_dir / arm / task_id / "ck.db",
        }
    )


def error_report(task_id: str, exc: BaseException) -> CaseReport:
    """单个任务异常不拖垮整批：记为未完成 + 质量未评，原因写进 judge.reasons 前缀。"""
    return CaseReport(
        task_id=task_id,
        completed=False,
        judge=JudgeScore(score=0.0, reasons=f"运行异常：{type(exc).__name__}: {exc}"[:400]),
        citations_verified=0,
        citations_total=0,
        cost={},
        quality_status=QualityStatus.NOT_EVALUATED,
        task_success=False,
    )


async def run_arm(
    arm: str, out_dir: Path
) -> tuple[list[CaseReport], dict[str, Any], dict[str, str]]:
    base = get_settings()
    settings = base.model_copy(update={"tool_protocol": arm})
    provider = build_provider(settings, "research")
    judge = LLMJudge(provider)
    reports: list[CaseReport] = []
    errors: dict[str, str] = {}
    for task in REAL_TASKS:
        try:
            reports.append(
                await run_case(
                    task.to_golden(),
                    _arm_settings(base, arm, out_dir, task.id),
                    provider,
                    judge,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 单任务失败必须降级成数据点，不能丢整批
            errors[task.id] = f"{type(exc).__name__}: {exc}"[:400]
            reports.append(error_report(task.id, exc))
    conditions = {
        "arm": arm,
        "tool_protocol": arm,
        "model": settings.llm_model,
        "provider": settings.llm_provider,
        "base_url": settings.llm_base_url,
        "browser_mode": settings.browser_mode,
        "tools": "default_registry（fake browser，按 pages 伺服真实文档原文）",
    }
    return reports, conditions, errors


def summarize(reports: list[CaseReport]) -> dict[str, Any]:
    n = len(reports)
    judge = [r.judge.score for r in reports]
    cited = sum(r.citations_total for r in reports)
    verified = sum(r.citations_verified for r in reports)
    return {
        "n": n,
        "completed": sum(1 for r in reports if r.completed),
        "taskSuccess": sum(1 for r in reports if r.task_success),
        "taskSuccessRate": round(sum(1 for r in reports if r.task_success) / n, 4) if n else None,
        "qualityPassed": sum(1 for r in reports if r.quality_status.value == "passed"),
        "judgeMean": round(sum(judge) / n, 4) if n else None,
        "judgeScores": judge,
        "citationsVerified": verified,
        "citationsTotal": cited,
        "citationVerifyRate": round(verified / cited, 4) if cited else None,
        "tokens": int(sum(r.cost.get("tokens", 0) for r in reports)),
        "steps": int(sum(r.cost.get("steps", 0) for r in reports)),
        "wallS": round(sum(r.cost.get("wall_s", 0) for r in reports), 2),
        # 受限重规划触发次数（replan_max_rounds=0 时恒为 0；用于评估重规划对成功率/成本的影响）
        "replans": int(sum(r.replans for r in reports)),
    }


def per_task(
    reports_by_arm: dict[str, list[CaseReport]], errors: dict[str, dict[str, str]] | None = None
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ids = [r.task_id for r in reports_by_arm[ARMS[0]]]
    for index, task_id in enumerate(ids):
        row: dict[str, Any] = {"taskId": task_id}
        for arm in ARMS:
            report = reports_by_arm[arm][index]
            row[arm] = {
                "taskSuccess": report.task_success,
                "qualityStatus": report.quality_status.value,
                "reviewRounds": report.review_rounds,
                "replans": report.replans,
                "judge": report.judge.score,
                "citations": f"{report.citations_verified}/{report.citations_total}",
                "tokens": int(report.cost.get("tokens", 0)),
                "steps": int(report.cost.get("steps", 0)),
                "wallS": report.cost.get("wall_s", 0),
            }
        if errors:
            for arm in ARMS:
                if task_id in errors.get(arm, {}):
                    row[arm]["runError"] = errors[arm][task_id]
        row["observedDifference"] = row[ARMS[0]]["taskSuccess"] != row[ARMS[1]]["taskSuccess"] or (
            row[ARMS[0]]["judge"] != row[ARMS[1]]["judge"]
        )
        rows.append(row)
    return rows


def compare_arms(summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    a, b = ARMS
    deltas: dict[str, Any] = {}
    for key in ("taskSuccessRate", "judgeMean", "citationVerifyRate", "tokens", "steps", "wallS"):
        left, right = summaries[a].get(key), summaries[b].get(key)
        if left is None or right is None:
            continue
        deltas[key] = round(right - left, 4) if isinstance(left, float) else right - left
    return {
        "direction": f"{b} 相对 {a}",
        "delta": deltas,
        "wording": WORDING,
        "notASignificanceTest": True,
    }


class ComparisonRefused(RuntimeError):
    """条件不满足时拒绝出对照结果——宁可没有结果，也不出假结果。"""


async def run_comparison(out_dir: Path) -> dict[str, Any]:
    """跑两臂，落盘完整对照记录；不返回通过/失败（对照不做门禁）。"""
    base = get_settings()
    if base.llm_api_key is None:
        # 无密钥时 build_provider 会退回 MockProvider：那样跑出来的不是对照，是脚本
        raise ComparisonRefused("对照需要真实模型（AW_LLM_API_KEY 未配置）")
    if base.llm_mode == "replay":
        raise ComparisonRefused("回放模式下同一份记录会喂给两臂，不构成对照")
    await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
    reports_by_arm: dict[str, list[CaseReport]] = {}
    conditions_by_arm: dict[str, dict[str, Any]] = {}
    errors_by_arm: dict[str, dict[str, str]] = {}
    for arm in ARMS:
        reports, conditions, errors = await run_arm(arm, out_dir)
        reports_by_arm[arm] = reports
        conditions_by_arm[arm] = conditions
        errors_by_arm[arm] = errors

    summaries = {arm: summarize(reports_by_arm[arm]) for arm in ARMS}
    report: dict[str, Any] = {
        "layer": "real_task_comparison",
        "generatedAt": datetime.now(UTC).isoformat(),
        "variable": "tool_protocol",
        "arms": list(ARMS),
        "locked": LOCKED,
        # 受限重规划开关（AW_REPLAN_MAX_ROUNDS，默认 0=关闭）：非零时 summary.replans 才有值，
        # 可与同一任务集关闭态对照观察「重规划是否把评审失败任务救回」及其 token/步数代价。
        "replanMaxRounds": base.replan_max_rounds,
        "conditions": conditions_by_arm,
        "inputs": [
            {"taskId": t.id, "goal": t.goal, "sources": list(t.source_meta)} for t in REAL_TASKS
        ],
        "summaries": summaries,
        "comparison": compare_arms(summaries),
        "perTask": per_task(reports_by_arm, errors_by_arm),
        "runErrors": errors_by_arm,
        "judgeReasons": {arm: [r.judge.reasons for r in reports_by_arm[arm]] for arm in ARMS},
        "qualityReasons": {arm: [r.review_comments for r in reports_by_arm[arm]] for arm in ARMS},
    }
    (out_dir / "comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
