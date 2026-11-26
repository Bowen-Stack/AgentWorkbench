"""评测 harness 确定性回归：离线 golden set 门禁 + 引用回访核验."""

from __future__ import annotations

from pathlib import Path

from app.core.models import Citation, Result
from app.eval.golden import GOLDEN_SET
from app.eval.judge import OfflineJudge, verify_citations
from app.eval.runner import gate, run_offline


async def test_offline_golden_gate(tmp_path: Path) -> None:
    reports = await run_offline(tmp_path)
    assert len(reports) == len(GOLDEN_SET) == 3
    assert all(r.completed for r in reports)
    assert all(r.judge.score == 1.0 for r in reports)
    assert all(r.citations_total > 0 and r.citations_verified == r.citations_total for r in reports)
    assert gate(reports)


def test_citation_verification_rejects_mismatch() -> None:
    task = GOLDEN_SET[0]
    good = Result(
        subtask_id="s1",
        agent="researcher",
        summary="s",
        content="c",
        citations=[
            Citation(
                url=task.required_citations[0],
                excerpt=(
                    '<untrusted_source url="x">\n'
                    "2026 年 LLM Agent 框架趋势：多 Agent 监督式协作\n"
                    "</untrusted_source>"
                ),
            )
        ],
    )
    verified, total = verify_citations(task, [good])
    assert (verified, total) == (1, 1)

    bad = good.model_copy(
        update={
            "citations": [
                Citation(url=task.required_citations[0], excerpt="完全不存在的摘录内容_xyz")
            ]
        }
    )
    verified, total = verify_citations(task, [bad])
    assert (verified, total) == (0, 1)


def test_gate_rejects_incomplete() -> None:
    reports = []
    assert not gate(reports)


def test_offline_judge_partial() -> None:
    task = GOLDEN_SET[0]
    score = OfflineJudge().score(task, "只有 多 Agent 一个词")
    assert score.score == 0.5
