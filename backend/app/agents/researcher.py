"""Researcher：浏览器研究员（只读白名单，M2 用 fake 浏览器，M3 接 Playwright）."""

from __future__ import annotations

from app.agents.base import WorkerAgent


class Researcher(WorkerAgent):
    role = "researcher"
