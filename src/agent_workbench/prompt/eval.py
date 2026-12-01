"""Prompt 评测（P3 §3.2）：版本快照对比.

诚实口径（沿用项目既有 golden set 口径）：
- **离线对比**：MockProvider 脚本化输出与 prompt 版本无关，离线对比验证的是
  「prompt 版本切换后编排链路仍正确跑通」，是**链路回归**，不是 prompt 质量证据。
- **在线对比**（真模型）：同一 golden set 在两个 prompt 版本下跑 LLMJudge 得分，
  diff 出「哪个版本更好」，这才是 prompt 质量的可信证据。

两者都建立在「版本可追踪」之上：没有版本号，就无法证明「这次改动更好」。
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from agent_workbench.eval.runner import CaseReport


class VersionScore(BaseModel):
    """某 prompt 版本在 golden set 上的得分快照."""

    version: str
    mean_score: float
    completed: int
    total: int


@dataclass(frozen=True)
class PromptDiff:
    """两版 prompt 的得分对比结论."""

    baseline: VersionScore
    candidate: VersionScore
    delta: float  # candidate - baseline（正 = 候选更好）

    def verdict(self) -> str:
        if self.delta > 0:
            return "candidate better"
        if self.delta < 0:
            return "candidate worse"
        return "no change"


def snapshot(reports: list[CaseReport], version: str) -> VersionScore:
    """从一组评测报告聚合成单版本快照."""
    if not reports:
        return VersionScore(version=version, mean_score=0.0, completed=0, total=0)
    mean = sum(r.judge.score for r in reports) / len(reports)
    return VersionScore(
        version=version,
        mean_score=round(mean, 4),
        completed=sum(1 for r in reports if r.completed),
        total=len(reports),
    )


def diff(baseline: VersionScore, candidate: VersionScore) -> PromptDiff:
    """对比两个版本快照，返回差异结论."""
    return PromptDiff(
        baseline=baseline,
        candidate=candidate,
        delta=round(candidate.mean_score - baseline.mean_score, 4),
    )
