"""轨迹保留策略：统一走 `Settings.retention_days`（C-H-004 修复）.

生产清理路径唯一：`TaskService.gc()`（周期任务 + CLI `agent-workbench gc`）。
本模块不再读取独立的 `AW_TRACE_RETENTION_DAYS`——它从未接入生产清理，只会造成
“配置了但无效”的误配置面。旧部署若设置了该变量，pydantic-settings 的
extra=forbid 会在启动时报 unknown env var，提醒清理。

独立入口 `purge_expired_traces` 保留给显式的离线清理场景（按 trace.jsonl mtime），
默认保留期与生产 `retention_days` 同源，避免第二套口径。
"""

from __future__ import annotations

import re
import shutil
import time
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
