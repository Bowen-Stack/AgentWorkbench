"""python -m agent_workbench.eval [--nightly]（§12.2）.

离线：mock + fixture，确定性链路回归门禁。
nightly：真模型 golden set + LLM judge 均分 ≥0.6 + INJ-05；无 API key 时退出码 2 声明。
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
    print(f"{'task':<6}{'done':<6}{'judge':<7}{'citations':<12}{'tokens':<9}{'wall_s'}")
    for r in reports:
        print(
            f"{r.task_id:<6}{r.completed!s:<6}{r.judge.score:<7}"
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
        print(f"judge mean = {mean:.2f} (gate >= 0.6)")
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


def main() -> None:
    parser = argparse.ArgumentParser(description="AgentWorkbench 效果评测")
    parser.add_argument("--nightly", action="store_true", help="真模型门禁（需 AW_LLM_API_KEY）")
    args = parser.parse_args()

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
        print("离线门禁（程序化代理 judge + 引用回访）:", "PASS" if ok else "FAIL")
        _finish_run(run_root, ok)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
