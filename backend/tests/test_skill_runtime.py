"""SkillRuntime 单测（P3 §2.2）：知识注入 + 工具注册."""

from __future__ import annotations

from agent_workbench.core.registry import ToolRegistry
from agent_workbench.skill.model import Skill
from agent_workbench.skill.registry import SkillRegistry
from agent_workbench.skill.runtime import SkillRuntime
from agent_workbench.tools.builtin.artifacts import ListArtifactsTool


def _registry_with_tools(tmp_path) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ListArtifactsTool(tmp_path))
    return reg


def test_augment_empty_returns_base() -> None:
    rt = SkillRuntime(SkillRegistry())
    assert rt.augment_system_prompt("BASE") == "BASE"


def test_augment_appends_skill_knowledge() -> None:
    reg = SkillRegistry()
    reg.register(Skill(name="finance", description="d", prompt="财报分析方法"))
    rt = SkillRuntime(reg)
    out = rt.augment_system_prompt("BASE")
    assert out.startswith("BASE")
    assert "已加载技能" in out
    assert "财报分析方法" in out
    assert "技能：finance" in out


def test_register_tools_skips_missing(tmp_path) -> None:
    skills = SkillRegistry()
    skills.register(
        Skill(name="a", description="d", tools=["builtin.list_artifacts", "ghost.tool"])
    )
    rt = SkillRuntime(skills)
    tool_registry = _registry_with_tools(tmp_path)
    registered = rt.register_tools(tool_registry)
    # 存在的工具被记录；不存在的跳过
    assert registered == ["builtin.list_artifacts"]
    assert tool_registry.get("builtin.list_artifacts") is not None
    assert tool_registry.get("ghost.tool") is None


def test_register_tools_no_skill_tools(tmp_path) -> None:
    skills = SkillRegistry()
    skills.register(Skill(name="a", description="d"))
    rt = SkillRuntime(skills)
    assert rt.register_tools(_registry_with_tools(tmp_path)) == []
