"""Prompt 评测快照对比单测（P3 §3.2）."""

from __future__ import annotations

from agent_workbench.eval.judge import JudgeScore
from agent_workbench.eval.runner import CaseReport
from agent_workbench.prompt.eval import diff, snapshot


def _report(score: float, completed: bool = True) -> CaseReport:
    return CaseReport(
        task_id="t",
        completed=completed,
        judge=JudgeScore(score=score),
        citations_verified=1,
        citations_total=1,
    )


def test_snapshot_aggregates() -> None:
    v = snapshot([_report(1.0), _report(0.5)], "1.0")
    assert v.version == "1.0"
    assert v.mean_score == 0.75
    assert v.completed == 2
    assert v.total == 2


def test_snapshot_empty() -> None:
    v = snapshot([], "1.0")
    assert v.mean_score == 0.0
    assert v.total == 0


def test_diff_candidate_better() -> None:
    d = diff(snapshot([_report(0.5)], "1.0"), snapshot([_report(1.0)], "2.0"))
    assert d.delta == 0.5
    assert d.verdict() == "candidate better"


def test_diff_candidate_worse() -> None:
    d = diff(snapshot([_report(1.0)], "1.0"), snapshot([_report(0.0)], "2.0"))
    assert d.delta == -1.0
    assert d.verdict() == "candidate worse"


def test_diff_no_change() -> None:
    d = diff(snapshot([_report(0.5)], "1.0"), snapshot([_report(0.5)], "2.0"))
    assert d.delta == 0.0
    assert d.verdict() == "no change"
