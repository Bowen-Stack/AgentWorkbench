"""Researcher：浏览器研究员（只读白名单；fake/playwright 由配置切换）.

FUNC-01：子任务完成后把 summary/content/citations 落盘到
{artifacts}/{task_id}/research/{subtask_id}.json（agent 级写入，不是模型工具），
产物路径写入 Result.artifacts，供下游 Coder 的上下文投影消费。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_workbench.agents.base import WorkerAgent

if TYPE_CHECKING:
    from agent_workbench.core.models import Result, SubTask
    from agent_workbench.core.state import State


class Researcher(WorkerAgent):
    role = "researcher"

    async def run_subtask(self, state: State, subtask: SubTask) -> Result:
        result = await super().run_subtask(state, subtask)
        root = (self._artifacts_dir / state.task.id / "research").resolve()
        # subtask.id 来自模型输出：fail-closed，禁止穿越出本任务 research/ 目录
        path = (root / f"{subtask.id}.json").resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"subtask id escapes research directory: {subtask.id!r}")
        payload: dict[str, Any] = {
            "summary": result.summary,
            "content": result.content,
            "citations": [c.model_dump() for c in result.citations],
        }
        await asyncio.to_thread(_write_json, path, payload)
        result.artifacts.append(str(path))
        return result


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
