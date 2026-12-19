"""内置只读工具：artifact 读取 / 目录列举（绑定表）."""

from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from agent_workbench.core.tool import Tool


class ReadArtifactArgs(BaseModel):
    path: str = Field(description="本任务目录下的相对路径")


class ListArtifactsArgs(BaseModel):
    subdir: str = Field(default="", description="本任务目录下的子目录（空=任务根）")


_INTERNAL_NAMES = frozenset({"trace.jsonl"})
_INTERNAL_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})
# L20：read_artifact 单次读取上限，超限只读前 64KB 并注明截断
_MAX_READ_CHARS = 64 * 1024


def _is_internal(path: Path) -> bool:
    return path.name in _INTERNAL_NAMES or path.suffix in _INTERNAL_SUFFIXES


def _resolve_canonical(path: Path) -> Path:
    """规范化 resolve 结果，剥离 Windows 扩展长度前缀（``\\\\?\\``）.

    Windows 上 ``Path.resolve()`` 对「刚好存在」的路径可能返回带 ``\\\\?\\``
    前缀的形式（对不存在路径则不带），同一根目录下的父子路径会因此前缀不一致
    而误判为越界；统一剥离后再做包含关系比较。
    """
    resolved = path.resolve()
    text = str(resolved)
    if text.startswith("\\\\?\\"):
        stripped = text[4:]
        if stripped[:4].upper() == "UNC\\":
            stripped = "\\\\" + stripped[4:]
        resolved = Path(stripped)
    return resolved


def resolve_safe(root: Path, relative: str) -> Path:
    root = _resolve_canonical(root)
    target = _resolve_canonical(root / relative)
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
        return await asyncio.to_thread(_read_artifact, target, path)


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
        return await asyncio.to_thread(_list_artifacts, root, target)


def _read_artifact(target: Path, path: str) -> str:
    if _is_internal(target):
        raise ValueError(f"internal file not readable: {path}")
    if not target.is_file():
        raise FileNotFoundError(f"artifact not found: {path}")
    # L20：先检查大小，超大文件只读前 64KB 并注明截断；含 NUL 的二进制拒绝读取
    size = target.stat().st_size
    with target.open("rb") as fh:
        head = fh.read(_MAX_READ_CHARS + 1)
    if b"\x00" in head:
        raise ValueError(f"binary file not readable: {path}")
    truncated = len(head) > _MAX_READ_CHARS
    text = head[:_MAX_READ_CHARS].decode("utf-8", errors="replace")
    if truncated:
        return f"{text}\n…[truncated, read first {_MAX_READ_CHARS} bytes of {size} total bytes]"
    return text


def _list_artifacts(root: Path, target: Path) -> str:
    if not target.is_dir():
        return "(empty)"
    entries = sorted(
        str(p.relative_to(root))
        for p in target.rglob("*")
        if p.is_file() and not _is_internal(p)
    )
    return "\n".join(entries) if entries else "(empty)"
