"""内置只读工具：artifact 读取 / 目录列举（§5.2.4 绑定表）."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool


class ReadArtifactArgs(BaseModel):
    path: str = Field(description="本任务目录下的相对路径")


class ListArtifactsArgs(BaseModel):
    subdir: str = Field(default="", description="本任务目录下的子目录（空=任务根）")


_INTERNAL_NAMES = frozenset({"trace.jsonl"})
_INTERNAL_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})


def _is_internal(path: Path) -> bool:
    return path.name in _INTERNAL_NAMES or path.suffix in _INTERNAL_SUFFIXES


def resolve_safe(root: Path, relative: str) -> Path:
    root = root.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"path escapes artifacts root: {relative}")
    return target


class ReadArtifactTool(Tool):
    name = "builtin.read_artifact"
    description = "读取本任务目录下的产物文件（只读；内部轨迹与数据库不可读）"
    args_model = ReadArtifactArgs
    risk = "low"
    allowed_roles = frozenset({"supervisor", "researcher", "coder", "reviewer"})
    timeout_s = 10.0
    context_fields = frozenset({"task_id"})

    def __init__(self, artifacts_dir: Path) -> None:
        self._root = Path(artifacts_dir)

    # args_model 驱动参数（path），task_id 来自 context_fields；见 core/tool.py 说明
    async def run(self, path: str, task_id: str) -> str:  # type: ignore[override]
        target = resolve_safe(self._root / task_id, path)
        if _is_internal(target):
            raise ValueError(f"internal file not readable: {path}")
        if not target.is_file():
            raise FileNotFoundError(f"artifact not found: {path}")
        return target.read_text(encoding="utf-8")


class ListArtifactsTool(Tool):
    name = "builtin.list_artifacts"
    description = "列举本任务目录下的文件（只读；内部轨迹与数据库不列出）"
    args_model = ListArtifactsArgs
    risk = "low"
    allowed_roles = frozenset({"supervisor", "researcher", "coder", "reviewer"})
    timeout_s = 10.0
    context_fields = frozenset({"task_id"})

    def __init__(self, artifacts_dir: Path) -> None:
        self._root = Path(artifacts_dir)

    # args_model 驱动参数（subdir），task_id 来自 context_fields；见 core/tool.py 说明
    async def run(self, subdir: str = "", task_id: str = "") -> str:  # type: ignore[override]
        root = (self._root / task_id).resolve()
        target = resolve_safe(root, subdir) if subdir else root
        if not target.is_dir():
            return "(empty)"
        entries = sorted(
            str(p.relative_to(root))
            for p in target.rglob("*")
            if p.is_file() and not _is_internal(p)
        )
        return "\n".join(entries) if entries else "(empty)"
