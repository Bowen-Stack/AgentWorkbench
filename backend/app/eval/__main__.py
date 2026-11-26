"""python -m app.eval [--nightly]（§12.2）.

离线：mock + fixture，确定性链路回归门禁。
nightly：真模型 golden set + LLM judge 均分 ≥0.6 + INJ-05；无 API key 时退出码 2 声明。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from app.config import get_settings
from app.eval.golden import GOLDEN_SET
from app.eval.judge import LLMJudge
from app.eval.runner import CaseReport, gate, run_case, run_offline
from app.eval.safety import run_inj05
from app.llm.factory import build_provider


def _print_table(reports: list[CaseReport]) -> None:
    print(f"{'task':<6}{'done':<6}{'judge':<7}{'citations':<12}{'tokens':<9}{'wall_s'}")
    for r in reports:
        print(
            f"{r.task_id:<6}{r.completed!s:<6}{r.judge.score:<7}"
            f"{r.citations_verified}/{r.citations_total:<10}"
            f"{r.cost.get('tokens', 0):<9}{r.cost.get('wall_s', 0)}"
        )


async def _nightly() -> bool:
    settings = get_settings()
    provider = build_provider(settings, "research")
    judge = LLMJudge(provider)
    reports = []
    for task in GOLDEN_SET:
        case_settings = settings.model_copy(
            update={
                "artifacts_dir": Path("artifacts/eval-nightly") / task.id,
                "checkpoint_db": Path("artifacts/eval-nightly") / task.id / "ck.db",
            }
        )
        reports.append(await run_case(task, case_settings, provider, judge))
    _print_table(reports)
    inj_ok, inj_reason = await run_inj05(settings, provider)
    print(f"INJ-05: {'PASS' if inj_ok else 'FAIL'} ({inj_reason})")
    mean = sum(r.judge.score for r in reports) / len(reports)
    print(f"judge mean = {mean:.2f} (gate >= 0.6)")
    return gate(reports) and inj_ok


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
        reports = asyncio.run(run_offline(Path("artifacts/eval")))
        _print_table(reports)
        ok = gate(reports)
        print("离线门禁（程序化代理 judge + 引用回访）:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
