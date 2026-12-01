"""Coder：离线数据分析（每任务禁网沙箱执行代码，高风险需审批）."""

from __future__ import annotations

from agent_workbench.agents.base import WorkerAgent


class Coder(WorkerAgent):
    role = "coder"
