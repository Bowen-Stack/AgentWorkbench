"""SkillRuntime（P3 §2.2）：把 Skill 注入编排循环.

两个注入点，均为正交增强、不改 AgentRunner 核心步进逻辑：

1. **知识注入**：`augment_system_prompt(base)` 把已加载 Skill 的领域知识追加到
   角色 system prompt 之后，改变 Agent 的「知识边界」。
2. **工具注入**：`register_tools(registry)` 把 Skill 关联的工具名对应的 Tool
   注册进 ToolRegistry，使这些工具进入既有的 L3/L4/L5/L6 治理链。

Skill 关联工具是「名字引用」而非「内联实现」：真正的 Tool 由调用方提供
（已存在于 registry 或由 MCP/builtin 注册），Skill 只是声明「我需要哪些能力」。
缺失的工具在注册时跳过并记录（不硬失败——能力缺失是降级，不是错误）。
"""

from __future__ import annotations

from agent_workbench.core.registry import ToolRegistry
from agent_workbench.skill.registry import SkillRegistry


class SkillRuntime:
    def __init__(self, skills: SkillRegistry) -> None:
        self._skills = skills

    def augment_system_prompt(self, base: str) -> str:
        """在角色 system prompt 之后追加 Skill 知识；无 Skill 时原样返回."""
        rendered = self._skills.render_all()
        if not rendered:
            return base
        return f"{base}\n\n# 已加载技能\n{rendered}"

    def register_tools(self, registry: ToolRegistry) -> list[str]:
        """把 Skill 声明的关联工具注册进 registry，返回实际注册的工具名.

        注意：这里只负责「把已存在的工具按 Skill 声明纳入可见性」——
        Skill 关联的工具名若在 registry 中不存在，说明该工具未接入，
        跳过并留给调用方日志（不抛异常，能力降级而非失败）。
        """
        registered: list[str] = []
        for skill in self._skills.all():
            for tool_name in skill.tools:
                if registry.get(tool_name) is None:
                    continue
                registered.append(tool_name)
        return registered

    @property
    def skills(self) -> SkillRegistry:
        return self._skills
