"""SkillRegistry（P3 §2.3）：统一管理 Skill 的加载、去重、关联工具.

- 加载：从配置目录扫描，单个失败 fail-closed（不静默降级）。
- 去重：同名 Skill 后者覆盖前者（后加载优先），并记录来源便于审计。
- 关联工具：Skill.tools 是工具名列表，注入前由调用方把对应 Tool 注册进 ToolRegistry。
"""

from __future__ import annotations

from pathlib import Path

from agent_workbench.skill.loader import SkillLoadError, discover_skills
from agent_workbench.skill.model import Skill


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, Skill] = {}

    def register(self, skill: Skill) -> None:
        """注册/覆盖一个 Skill（同名覆盖，后者优先）."""
        self._skills[skill.name] = skill

    def load_dir(self, skills_dir: Path | str) -> None:
        """扫描目录加载全部 Skill；目录缺失/空/单个失败 → SkillLoadError."""
        discovered = discover_skills(Path(skills_dir))
        for skill in discovered:
            self.register(skill)

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def all(self) -> list[Skill]:
        return list(self._skills.values())

    def names(self) -> list[str]:
        return sorted(self._skills)

    def render_all(self) -> str:
        """把所有已加载 Skill 的知识渲染为一段可注入 system prompt 的文本.

        空注册表返回空串，调用方可据此决定是否注入。
        """
        if not self._skills:
            return ""
        blocks = [skill.render() for skill in self._skills.values()]
        return "\n\n".join(blocks)

    def __len__(self) -> int:
        return len(self._skills)


__all__ = ["Skill", "SkillLoadError", "SkillRegistry", "discover_skills"]
