"""内置只读工具：artifact 读取 / 目录列举（§5.2.4 绑定表）."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from app.tools.base import Tool


class ReadArtifactArgs(BaseModel):
    path: str = Field(description="artifacts 目录下的相对路径")


class ListArtifactsArgs(BaseModel):
    subdir: str = Field(default="", description="artifacts 下的子目录（空=根目录）")


def resolve_safe(root: Path, relative: str) -> Path:
    root = root.resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"path escapes artifacts root: {relative}")
    return target


class ReadArtifactTool(Tool):
    name = "builtin.read_artifact"
    description = "读取 artifacts 目录下的产物文件（只读）"
    args_model = ReadArtifactArgs
    risk = "low"
    allowed_roles = frozenset({"supervisor", "researcher", "coder", "reviewer"})
    timeout_s = 10.0

    def __init__(self, artifacts_dir: Path) -> None:
        self._root = Path(artifacts_dir)

    async def run(self, path: str) -> str:
        target = resolve_safe(self._root, path)
        if not target.is_file():
            raise FileNotFoundError(f"artifact not found: {path}")
        return target.read_text(encoding="utf-8")


class ListArtifactsTool(Tool):
    name = "builtin.list_artifacts"
    description = "列举 artifacts 目录下的文件（只读）"
    args_model = ListArtifactsArgs
    risk = "low"
    allowed_roles = frozenset({"supervisor", "researcher", "coder", "reviewer"})
    timeout_s = 10.0

    def __init__(self, artifacts_dir: Path) -> None:
        self._root = Path(artifacts_dir)

    async def run(self, subdir: str = "") -> str:
        target = resolve_safe(self._root, subdir) if subdir else self._root.resolve()
        if not target.is_dir():
            return "(empty)"
        entries = sorted(str(p.relative_to(self._root.resolve())) for p in target.rglob("*"))
        return "\n".join(entries) if entries else "(empty)"
