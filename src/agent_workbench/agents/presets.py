"""内置四角色只读预设：把现有硬编码角色作为可复制模板暴露.

预设不落库、不可修改/删除；复制后生成用户自己的自定义 Agent 草稿。
"""

from __future__ import annotations

from datetime import UTC, datetime

from agent_workbench.agents.prompts import ROLE_PROMPTS
from agent_workbench.core.models import (
    AgentContent,
    AgentDetail,
    AgentModelConfig,
    AgentSnapshot,
    AgentSpec,
    AgentVersion,
    AgentVersionStatus,
)
from agent_workbench.core.registry import ToolRegistry

PRESET_ORDER = ("supervisor", "researcher", "coder", "reviewer")

_PRESET_META: dict[str, tuple[str, str, str]] = {
    "supervisor": (
        "Supervisor 督导",
        "任务拆解、子任务派发、进度汇总与报告定稿。",
        "supervisor",
    ),
    "researcher": (
        "Researcher 调研",
        "使用只读浏览器工具抓取网页、提炼信息并保留引用。",
        "researcher",
    ),
    "coder": (
        "Coder 编码",
        "对上游数据做离线分析，必要时在审批后使用代码沙箱。",
        "coder",
    ),
    "reviewer": (
        "Reviewer 评审",
        "事实核对、引用回访校验与报告质量把关。",
        "reviewer",
    ),
}

_PRESET_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def preset_id(role: str) -> str:
    return f"preset-{role}"


def is_preset_id(agent_id: str) -> bool:
    return agent_id in {preset_id(role) for role in PRESET_ORDER}


def role_from_preset_id(agent_id: str) -> str | None:
    for role in PRESET_ORDER:
        if agent_id == preset_id(role):
            return role
    return None


def preset_tools(role: str, registry: ToolRegistry | None = None) -> list[str]:
    if registry is not None:
        return sorted(tool.name for tool in registry.tools_for(role))
    fallback: dict[str, list[str]] = {
        "supervisor": ["builtin.list_artifacts", "builtin.read_artifact", "builtin.write_report"],
        "researcher": [
            "browser.fetch_page",
            "browser.search",
            "builtin.list_artifacts",
            "builtin.read_artifact",
        ],
        "coder": ["builtin.list_artifacts", "builtin.read_artifact", "sandbox.run_python"],
        "reviewer": [
            "browser.extract",
            "browser.fetch_page",
            "builtin.list_artifacts",
            "builtin.read_artifact",
        ],
    }
    return fallback.get(role, [])


def preset_content(role: str, registry: ToolRegistry | None = None) -> AgentContent:
    name, description, icon = _PRESET_META[role]
    return AgentContent(
        name=name,
        description=description,
        icon=icon,
        category="preset",
        spec=AgentSpec(
            system_prompt=ROLE_PROMPTS[role],
            model=AgentModelConfig(),
            tools=preset_tools(role, registry),
            max_steps=40 if role in {"researcher", "coder", "reviewer"} else 20,
            token_budget=200_000,
        ),
    )


def preset_version(role: str, registry: ToolRegistry | None = None) -> AgentVersion:
    return AgentVersion(
        id=f"{preset_id(role)}-v1",
        agent_id=preset_id(role),
        version=1,
        status=AgentVersionStatus.PUBLISHED,
        content=preset_content(role, registry),
        created_at=_PRESET_EPOCH,
        published_at=_PRESET_EPOCH,
    )


def preset_detail(role: str, registry: ToolRegistry | None = None) -> AgentDetail:
    version = preset_version(role, registry)
    content = version.content
    return AgentDetail(
        id=preset_id(role),
        name=content.name,
        description=content.description,
        icon=content.icon,
        category=content.category,
        builtin=True,
        preset_role=role,
        published_version=1,
        published_version_id=version.id,
        latest_version=1,
        draft_version=None,
        has_unpublished_changes=False,
        created_at=_PRESET_EPOCH,
        updated_at=_PRESET_EPOCH,
        published=version,
        draft=None,
        versions=[version],
    )


def preset_snapshot(role: str, registry: ToolRegistry | None = None) -> AgentSnapshot:
    version = preset_version(role, registry)
    return AgentSnapshot(
        definition_id=version.agent_id,
        version_id=version.id,
        version=version.version,
        name=version.content.name,
        description=version.content.description,
        icon=version.content.icon,
        category=version.content.category,
        builtin=True,
        preset_role=role,
        spec=version.content.spec,
    )


# 仅暴露给 MockProvider 角色路由的常量，避免其它模块重复 import prompts
__all__ = [
    "PRESET_ORDER",
    "ROLE_PROMPTS",
    "is_preset_id",
    "preset_content",
    "preset_detail",
    "preset_id",
    "preset_snapshot",
    "preset_tools",
    "preset_version",
    "role_from_preset_id",
]
