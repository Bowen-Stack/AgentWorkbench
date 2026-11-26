"""报告产物写入（risk=high → 强制审批，§9 L3）."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from app.tools.base import Tool
from app.tools.builtin.artifacts import resolve_safe


class WriteReportArgs(BaseModel):
    path: str = Field(description="artifacts 目录下的相对路径，如 {task_id}/report/report.md")
    content: str = Field(description="Markdown 报告内容")


class WriteReportTool(Tool):
    name = "builtin.write_report"
    description = "把报告产物写入 artifacts 目录（高风险，需人工审批）"
    args_model = WriteReportArgs
    risk = "high"
    allowed_roles = frozenset({"supervisor"})
    timeout_s = 10.0

    def __init__(self, artifacts_dir: Path) -> None:
        self._root = Path(artifacts_dir)

    async def run(self, path: str, content: str) -> str:
        target = resolve_safe(self._root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"written: {path}"
