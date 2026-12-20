"""报告产物写入（risk=high → 强制审批，L3）."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool
from agent_workbench.security.egress import scrub_persisted_text
from agent_workbench.tools.builtin.artifacts import resolve_safe

Scrubber = Callable[[str], str]


class WriteReportArgs(BaseModel):
    content: str = Field(description="Markdown 报告内容")
    filename: str = Field(
        default="report.md", description="报告文件名（写入本任务 report/ 目录，自动版本化）"
    )


class WriteReportTool(Tool):
    name = "builtin.write_report"
    description = "把报告写入本任务 report/ 目录（版本化不覆盖；高风险，需人工审批）"
    args_model = WriteReportArgs
    risk = "high"
    allowed_roles = frozenset({"supervisor"})
    timeout_s = 10.0
    context_fields = frozenset({"task_id"})

    def __init__(self, artifacts_dir: Path, scrub: Scrubber | None = None) -> None:
        """``scrub`` masks credential-shaped strings before anything reaches disk.

        It is injected so the tool can be built with a different scrubber in
        tests; production code always uses :func:`scrub_persisted_text`.
        """
        self._root = Path(artifacts_dir)
        self._scrub: Scrubber = scrub if scrub is not None else scrub_persisted_text

    # args_model 驱动参数（content/filename），task_id 来自 context_fields；见 core/tool.py 说明
    async def run(  # type: ignore[override]
        self, content: str, task_id: str, filename: str = "report.md"
    ) -> str:
        return await asyncio.to_thread(
            _write_report, self._root, task_id, content, filename, self._scrub
        )


def _write_report(root: Path, task_id: str, content: str, filename: str, scrub: Scrubber) -> str:
    report_dir = resolve_safe(root / task_id, "report")
    report_dir.mkdir(parents=True, exist_ok=True)
    name = Path(filename).name
    stem, suffix = Path(name).stem, Path(name).suffix or ".md"
    version = 1
    while (report_dir / f"{stem}-v{version:03d}{suffix}").exists():
        version += 1
    target = report_dir / f"{stem}-v{version:03d}{suffix}"
    # 落盘前掩码秘密材料，避免模型复述的密钥明文写入产物
    target.write_text(scrub(content), encoding="utf-8")
    return f"written: {task_id}/report/{target.name}"
