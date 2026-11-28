"""轨迹保留策略（SEC-13）：保留期读取 + 过期任务目录清理.

注意：本模块当前**未接线到生产清理路径**。生产环境的任务清理走
`api/service.py` 的 `TaskService.gc()`（按 `Settings.retention_days` + 任务
`updated_at` 清理 DB 行与产物目录）。本模块保留一个按 `trace.jsonl` 最后写入
时间（mtime）清理的独立入口，供未来接定时任务/CLI 时复用，避免与 gc 的
`updated_at` 口径混用。清理前会校验目录名是 32 位 hex，不误删其他产物。

保留期优先级：AW_TRACE_RETENTION_DAYS 环境变量 → 默认 30 天。
（`Settings.trace_retention_days` 字段尚未落 config，此处 getattr 兜底，保持向前兼容。）
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

DEFAULT_RETENTION_DAYS = 30
_SECONDS_PER_DAY = 86_400
# 仅清理 32 位 hex 命名的任务目录，避免误删 artifacts 下其他含 trace.jsonl 的目录
_TASK_DIR_RE = re.compile(r"[0-9a-f]{32}")


def retention_days(settings: Any = None) -> int:
    value = getattr(settings, "trace_retention_days", None)
    if value is None:
        value = os.environ.get("AW_TRACE_RETENTION_DAYS")
    if value is None:
        value = getattr(settings, "retention_days", None)
    if value is None:
        return DEFAULT_RETENTION_DAYS
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return days if days > 0 else DEFAULT_RETENTION_DAYS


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
