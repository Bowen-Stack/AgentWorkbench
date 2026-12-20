"""轨迹保留策略：统一走 `Settings.retention_days`.

生产清理路径唯一：`TaskService.gc`（周期任务 + CLI `agent-workbench gc`）。
本模块不再读取独立的 `AW_TRACE_RETENTION_DAYS`——它从未接入生产清理，只会造成
“配置了但无效”的误配置面。旧部署若设置了该变量，pydantic-settings 的
extra=forbid 会在启动时报 unknown env var，提醒清理。

独立入口 `purge_expired_traces` 保留给显式的离线清理场景（按 trace.jsonl mtime），
默认保留期与生产 `retention_days` 同源，避免第二套口径。
"""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_SECONDS_PER_DAY = 86_400
DEFAULT_RETENTION_DAYS = 30
# 仅清理 32 位 hex 命名的任务目录，避免误删 artifacts 下其他含 trace.jsonl 的目录
_TASK_DIR_RE = re.compile(r"[0-9a-f]{32}")


def retention_days(settings: Any = None) -> int:
    """与生产一致的保留期：Settings.retention_days，缺省 30 天."""
    value = getattr(settings, "retention_days", None)
    try:
        days = int(value) if value is not None else 30
    except (TypeError, ValueError):
        return 30
    return days if days > 0 else 30


def _canonical(path: Path) -> Path:
    """resolve 并剥离 Windows 扩展长度前缀，保证根/子路径比较一致."""
    resolved = path.resolve()
    text = str(resolved)
    if text.startswith("\\\\?\\"):
        stripped = text[4:]
        if stripped[:4].upper() == "UNC\\":
            stripped = "\\\\" + stripped[4:]
        resolved = Path(stripped)
    return resolved


def remove_task_artifact_dir(artifacts_dir: Path, task_id: str) -> bool:
    """安全删除单个任务的产物目录：仅允许产物根目录下的 32 位 hex 任务目录."""
    if not _TASK_DIR_RE.fullmatch(task_id):
        return False
    root = _canonical(Path(artifacts_dir))
    target = _canonical(root / task_id)
    if target == root or not target.is_relative_to(root):
        return False
    if not target.is_dir():
        return False
    shutil.rmtree(target, ignore_errors=True)
    return not target.exists()


def purge_orphan_task_dirs(
    artifacts_dir: Path,
    known_task_ids: set[str],
    *,
    older_than: float | None = None,
) -> list[Path]:
    """清理不再对应任何任务记录的孤儿任务产物目录（限 32 位 hex 命名）."""
    root = Path(artifacts_dir)
    if not root.is_dir():
        return []
    removed: list[Path] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or not _TASK_DIR_RE.fullmatch(entry.name):
            continue
        if entry.name in known_task_ids:
            continue
        if older_than is not None:
            trace = entry / "trace.jsonl"
            stamp = trace.stat().st_mtime if trace.is_file() else entry.stat().st_mtime
            if stamp >= older_than:
                continue
        target = _canonical(entry)
        if not target.is_relative_to(_canonical(root)) or target == _canonical(root):
            continue
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            removed.append(entry)
    return removed


def purge_expired_traces(
    artifacts_dir: Path, days: int | None = None, now: float | None = None
) -> list[Path]:
    """删除超过保留期的任务目录（含 trace.jsonl 者），返回被删目录列表."""
    if days is None:
        days = retention_days()
    if days <= 0:
        return []
    cutoff = (time.time() if now is None else now) - days * _SECONDS_PER_DAY
    removed: list[Path] = []
    root = Path(artifacts_dir)
    if not root.is_dir():
        return removed
    for task_dir in sorted(root.iterdir()):
        trace = task_dir / "trace.jsonl"
        if (
            _TASK_DIR_RE.fullmatch(task_dir.name)
            and task_dir.is_dir()
            and trace.is_file()
            and trace.stat().st_mtime < cutoff
        ):
            shutil.rmtree(task_dir)
            removed.append(task_dir)
    return removed


def purge_expired_replay_records(  # noqa: PLR0912 -- 逐行容错解析多种异常记录
    path: Path, days: int, *, now: datetime | None = None
) -> int:
    """清理录制回放文件中超过保留期的记录（按记录内 ISO 时间戳 ts）。

    保留没有 ts 字段的历史记录（无法判断年龄，避免破坏既有回放 fixture）；
    文件不存在返回 0；全部过期时删除文件。返回删除的记录条数。
    """
    if days <= 0:
        return 0
    replay = Path(path)
    if not replay.is_file():
        return 0
    current = now or datetime.now(UTC)
    cutoff = current - timedelta(days=days)
    kept: list[str] = []
    removed = 0
    try:
        lines = replay.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        stamp = record.get("ts") if isinstance(record, dict) else None
        if isinstance(stamp, str):
            try:
                created = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                kept.append(line)
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created < cutoff:
                removed += 1
                continue
        kept.append(line)
    if removed:
        if kept:
            replay.write_text("\n".join(kept) + "\n", encoding="utf-8")
        else:
            replay.unlink(missing_ok=True)
    return removed
