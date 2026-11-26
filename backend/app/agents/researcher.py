"""Researcher：浏览器研究员（只读白名单；fake/playwright 由配置切换）."""

from __future__ import annotations

from app.agents.base import WorkerAgent


class Researcher(WorkerAgent):
    role = "researcher"
