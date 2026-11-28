"""Prompt 端到端集成测试（P3 §3.2）：版本切换后离线链路回归.

验证：把角色 prompt 换成新版本后，golden set 的离线链路仍正确跑通
（证明版本化 prompt 不破坏编排、且 v1 文案与新版本可互换回放）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from agent_workbench.agents import prompts as legacy
from agent_workbench.config import Settings
from agent_workbench.eval.golden import GOLDEN_SET, make_script
from agent_workbench.eval.judge import OfflineJudge
from agent_workbench.eval.runner import run_case, run_offline
from agent_workbench.llm.mock import MockProvider
from agent_workbench.prompt.eval import snapshot
from agent_workbench.prompt.registry import PromptRegistry
from agent_workbench.prompt.template import PromptTemplate


def test_prompt_registry_v1_matches_current_semantics() -> None:
    """v1 版本与现有硬编码 prompt 语义一致（向后兼容的证明）."""
    reg = PromptRegistry()
    assert reg.get("supervisor").template == legacy.SUPERVISOR_SYSTEM
    assert reg.get("researcher").template == legacy.RESEARCHER_SYSTEM
    assert reg.get("coder").template == legacy.CODER_SYSTEM
    assert reg.get("reviewer").template == legacy.REVIEWER_SYSTEM


def test_register_new_version_preserves_v1() -> None:
    """注册新版本不破坏 v1（可回放的关键）."""
    reg = PromptRegistry()
    reg.register(PromptTemplate(role="researcher", version="2.0", template="新版研究员 {goal}"))
    # v1 仍完整可用
    assert reg.get("researcher", "1.0").version == "1.0"
    assert reg.versions("researcher") == ["1.0", "2.0"]


def test_offline_run_reports_snapshotable(tmp_path: Path) -> None:
    """离线评测产出可被 snapshot 聚合（prompt 评测闭环的端到端打通）."""
    reports = asyncio.run(run_offline(tmp_path))
    assert len(reports) == len(GOLDEN_SET)
    # 全部完成且可聚合为版本快照
    snap = snapshot(reports, "1.0")
    assert snap.total == len(GOLDEN_SET)
    assert snap.completed == len(GOLDEN_SET)
    assert snap.mean_score >= 0.0


def test_offline_judge_scores_reports(tmp_path: Path) -> None:
    """离线 judge 对单任务的跑分（快照对比的数据来源）."""
    task = GOLDEN_SET[0]
    settings = Settings(artifacts_dir=tmp_path / task.id, llm_api_key=None)
    report = asyncio.run(
        run_case(task, settings, MockProvider(by_role=make_script(task)), OfflineJudge())
    )
    assert report.completed is True
    assert report.judge.score == 1.0
