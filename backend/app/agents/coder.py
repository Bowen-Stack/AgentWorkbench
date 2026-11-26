"""Coder：离线数据分析（禁网沙箱在 M3 接入，M2 只做离线汇总）."""

from __future__ import annotations

from app.agents.base import WorkerAgent


class Coder(WorkerAgent):
    role = "coder"
