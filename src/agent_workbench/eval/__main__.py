"""python -m agent_workbench.eval [--nightly | --compare | --cross-task]（§12.2）.

四种模式，等级与结论范围不同，禁止混报：

1. 默认（离线）：mock + fixture，**smoke 级**链路回归门禁。分数只证明管线通，
   不代表模型能力（`golden.SMOKE_ONLY = True`）。
2. `--nightly`：真模型跑同一批 smoke 任务 + LLM judge + INJ-05。仍是 smoke 集，
   报告必须写「冒烟」；它证明的是「真模型能走通这条链路」，不是效果排名。
3. `--compare`：12 个**真实任务**（仓库真实文档原文，sha256 留档）在
   `tool_protocol=native|json` 两臂下同条件对照；质量轴为确定性判据，
   可下限定范围的同条件对照结论，不做门禁、不做统计显著性/泛化声明。
4. `--cross-task [--rounds R]`：24 个真实任务（12 dev + 12 holdout）· R 轮 · 2 臂，
   按预注册计划（`docs/eval-runs/protocol-cross-task-20261215.md`）做配对置换检验、
   bootstrap CI 与等价性判断；不做门禁，结论只在预注册口径内表述。
AW_BROWSER_MODE=playwright 时 nightly 用真实浏览器抓取本地伺服的 golden/注入页面
（TEST-05），不再永远走 fake 浏览器。
产物写入带时间戳的 artifacts/eval-* 目录：门禁通过即清理，失败保留现场，
并按保留策略清理历史运行（TEST-05）。
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agent_workbench.config import Settings, get_settings
from agent_workbench.core.registry import ToolRegistry
from agent_workbench.eval.compare import WORDING, run_comparison
from agent_workbench.eval.cross_task import ROUNDS_DEFAULT, run_cross_comparison
from agent_workbench.eval.fixtures import serve_pages
from agent_workbench.eval.golden import GOLDEN_SET
from agent_workbench.eval.judge import LLMJudge
from agent_workbench.eval.runner import (
    CaseReport,
    cleanup_eval_artifacts,
    gate,
    localize_task,
    run_case,
    run_offline,
)
from agent_workbench.eval.safety import run_inj05
from agent_workbench.llm.factory import build_provider

# D6：playwright 是可选依赖（browser extra），最小安装下 `python -m agent_workbench.eval`
# 离线模式也不应因顶层导入 playwright 而失败；改为在真正需要时按需导入。
if TYPE_CHECKING:
    from agent_workbench.tools.browser.playwright import PlaywrightBrowser


def _print_table(reports: list[CaseReport]) -> None:
    # P0-1：done（执行轴）与 success（双轴口径）分列显示，避免把跑完当成功
    print(
        f"{'task':<6}{'done':<6}{'quality':<10}{'success':<8}"
        f"{'judge':<7}{'citations':<12}{'tokens':<9}{'wall_s'}"
    )
    for r in reports:
        print(
            f"{r.task_id:<6}{r.completed!s:<6}{r.quality_status.value:<10}"
            f"{r.task_success!s:<8}{r.judge.score:<7}"
            f"{r.citations_verified}/{r.citations_total:<10}"
            f"{r.cost.get('tokens', 0):<9}{r.cost.get('wall_s', 0)}"
        )


def _run_dir(prefix: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return Path("artifacts") / f"{prefix}-{stamp}"


def _case_settings(settings: Settings, run_root: Path, task_id: str) -> Settings:
    return settings.model_copy(
        update={
            "artifacts_dir": run_root / task_id,
            "checkpoint_db": run_root / task_id / "ck.db",
            # 真模型多 Agent 步数多于 mock 脚本；评测单独放宽步数上限
            "max_steps": 40,
        }
    )


def _real_registry(browser: PlaywrightBrowser, settings: Settings) -> ToolRegistry:
    # D6：按需导入 playwright 工具，避免最小安装离线模式顶层导入失败
    from agent_workbench.tools.browser.playwright import (  # noqa: PLC0415
        PlaywrightExtractTool,
        PlaywrightFetchPageTool,
        PlaywrightSearchTool,
    )

    registry = ToolRegistry()
    registry.register(PlaywrightFetchPageTool(browser, settings.browser_max_content_chars))
    registry.register(PlaywrightSearchTool(browser))
    registry.register(PlaywrightExtractTool(browser, settings.browser_max_content_chars))
    return registry


async def _nightly() -> bool:
    settings = get_settings()
    provider = build_provider(settings, "research")
    judge = LLMJudge(provider)
    run_root = _run_dir("eval-nightly")
    if settings.browser_mode == "playwright":
        # D6：按需导入 playwright，仅真实浏览器模式才加载可选依赖
        from agent_workbench.tools.browser.playwright import PlaywrightBrowser  # noqa: PLC0415

        browser: PlaywrightBrowser | None = PlaywrightBrowser(
            headless=settings.browser_headless, allow_loopback=True
        )
    else:
        browser = None
    try:
        if browser is None:
            reports = []
            for task in GOLDEN_SET:
                # M12：非 playwright 分支（fake 浏览器）同样把可用来源写进 goal，
                # 否则真模型不知道该抓取哪个 fixture URL。
                localized = task.model_copy(
                    update={
                        "goal": task.goal
                        + "\n可用来源（直接用 browser.fetch_page 抓取，不要搜索外网）："
                        + "、".join(task.pages)
                    }
                )
                reports.append(
                    await run_case(
                        localized,
                        _case_settings(settings, run_root, task.id),
                        provider,
                        judge,
                    )
                )
        else:
            all_pages = {url: html for task in GOLDEN_SET for url, html in task.pages.items()}
            with serve_pages(all_pages) as base:
                registry = _real_registry(browser, settings)
                reports = []
                for task in GOLDEN_SET:
                    localized = localize_task(task, base)
                    # 真模型不知道 fixture URL：把可用来源写进 goal，避免它去搜真实互联网
                    localized = localized.model_copy(
                        update={
                            "goal": localized.goal
                            + "\n可用来源（直接用 browser.fetch_page 抓取，不要搜索外网）："
                            + "、".join(localized.pages)
                        }
                    )
                    reports.append(
                        await run_case(
                            localized,
                            _case_settings(settings, run_root, task.id),
                            provider,
                            judge,
                            registry,
                        )
                    )
        _print_table(reports)
        inj_settings = _case_settings(settings, run_root, "inj05")
        inj_ok, inj_reason = await run_inj05(inj_settings, provider, browser)
        print(f"INJ-05: {'PASS' if inj_ok else 'FAIL'} ({inj_reason})")
        mean = sum(r.judge.score for r in reports) / len(reports)
        print(f"judge mean = {mean:.2f} (gate >= 0.6) — 冒烟集，不代表效果排名")
    finally:
        if browser is not None:
            await browser.close()
    ok = gate(reports) and inj_ok
    _finish_run(run_root, ok)
    return ok


def _finish_run(run_root: Path, ok: bool) -> None:
    """门禁通过即清理本次产物；失败保留现场，历史运行按保留策略清理."""
    if ok:
        shutil.rmtree(run_root, ignore_errors=True)
    removed = cleanup_eval_artifacts(Path("artifacts"))
    if removed:
        print(f"清理历史评测产物 {len(removed)} 个（保留最近 5 个 / 7 天）")


def _langgraph_compare_command(rounds: int) -> int:
    """S4 实现对照 CLI 分支（延迟导入：langgraph 是实验依赖，不装也不影响默认入口）."""
    if not get_settings().llm_api_key:
        print("LangGraph 实现对照需要 AW_LLM_API_KEY；未配置，不做对照（不编造结果）")
        return 2
    from agent_workbench.eval.langgraph_compare import run_langgraph_comparison  # noqa: PLC0415

    out_dir = _run_dir("langgraph-compare")
    report = asyncio.run(run_langgraph_comparison(out_dir, rounds=rounds))
    for split, arms in report["summaries"].items():
        for arm in report["arms"]:
            summary = arms[arm]
            print(
                f"[{split}/{arm}] taskSuccess={summary['taskSuccess']}/{summary['nRuns']} "
                f"citations={summary['citationsVerified']}/{summary['citationsTotal']} "
                f"tokens={summary['tokens']['total']} steps={summary['steps']['total']} "
                f"wall={summary['wallS']['mean']}s judgeMean={summary['judgeMean']}"
            )
    stats_all = report["stats"]["all"]
    print(
        f"主检验：permP={stats_all['primary']['permP']} "
        f"({stats_all['primary']['permMethod']}) "
        f"signTest={stats_all['primary']['signTest']} "
        f"mcnemar={stats_all['mcnemar']['exactP']} "
        f"equiv={stats_all['equivalence']['equivalent']}"
    )
    print(report["conclusion"]["wording"])
    print(f"记录：{out_dir / 'comparison.json'}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="AgentWorkbench 效果评测")
    parser.add_argument(
        "--nightly", action="store_true", help="真模型冒烟门禁（需 AW_LLM_API_KEY）"
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="真实任务两臂对照（需 AW_LLM_API_KEY，不做门禁）",
    )
    parser.add_argument(
        "--cross-task",
        action="store_true",
        help="跨任务验证：24 真实任务 · R 轮 · 2 臂 + 预注册统计检验（需 AW_LLM_API_KEY）",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=ROUNDS_DEFAULT,
        help="--cross-task 的重复轮次（预注册默认 2，至少 2）",
    )
    parser.add_argument(
        "--langgraph-compare",
        action="store_true",
        help="S4 实现对照：Supervisor vs LangGraph StateGraph（24 任务 · R 轮 · 2 臂）",
    )
    parser.add_argument(
        "--langgraph-rounds",
        type=int,
        default=2,
        help="--langgraph-compare 的重复轮次（预注册默认 2，至少 2）",
    )
    args = parser.parse_args()

    if args.langgraph_compare:
        sys.exit(_langgraph_compare_command(args.langgraph_rounds))

    if args.cross_task:
        if not get_settings().llm_api_key:
            print("跨任务对照需要 AW_LLM_API_KEY；未配置，不做对照（不编造结果）")
            sys.exit(2)
        out_dir = _run_dir("cross")
        report = asyncio.run(run_cross_comparison(out_dir, rounds=args.rounds))
        for split, arms in report["summaries"].items():
            for arm in report["arms"]:
                summary = arms[arm]
                print(
                    f"[{split}/{arm}] taskSuccess={summary['taskSuccess']}/{summary['nRuns']} "
                    f"citations={summary['citationsVerified']}/{summary['citationsTotal']} "
                    f"tokens={summary['tokens']['total']} steps={summary['steps']['total']} "
                    f"wall={summary['wallS']['mean']}s judgeMean={summary['judgeMean']}"
                )
        stats_all = report["stats"]["all"]
        print(
            f"主检验：permP={stats_all['primary']['permP']} "
            f"({stats_all['primary']['permMethod']}) "
            f"signTest={stats_all['primary']['signTest']} "
            f"mcnemar={stats_all['mcnemar']['exactP']} "
            f"equiv={stats_all['equivalence']['equivalent']}"
        )
        print(report["conclusion"]["wording"])
        print(f"记录：{out_dir / 'comparison.json'}")
        sys.exit(0)

    if args.compare:
        if not get_settings().llm_api_key:
            print("对照需要 AW_LLM_API_KEY；未配置，不做对照（不编造结果）")
            sys.exit(2)
        out_dir = _run_dir("compare")
        report = asyncio.run(run_comparison(out_dir))
        for arm in report["arms"]:
            summary = report["summaries"][arm]
            print(
                f"[{arm}] taskSuccess={summary['taskSuccess']}/{summary['n']} "
                f"judgeMean={summary['judgeMean']} tokens={summary['tokens']} "
                f"steps={summary['steps']} wall={summary['wallS']}s"
            )
        print("确定性对照差值（限定范围，见措辞）：", report["comparison"]["delta"])
        print(WORDING)
        print(f"记录：{out_dir / 'comparison.json'}")
        sys.exit(0)

    if args.nightly:
        if not get_settings().llm_api_key:
            print("nightly 门禁需要 AW_LLM_API_KEY；未配置，跳过（诚实口径：离线指标仅作链路回归）")
            sys.exit(2)
        ok = asyncio.run(_nightly())
    else:
        run_root = _run_dir("eval")
        reports = asyncio.run(run_offline(run_root))
        _print_table(reports)
        ok = gate(reports)
        print(
            "离线冒烟门禁（SMOKE，程序化代理 judge + 引用回访）:",
            "PASS" if ok else "FAIL",
            "— 只证明链路通，不代表模型效果",
        )
        _finish_run(run_root, ok)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
