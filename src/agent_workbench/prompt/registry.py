"""PromptRegistry（P3 §3.1）：角色提示词的版本化注册与查询.

注册表把「角色 → 版本 → 模板」组织起来：
- 默认注册 v1（即当前 agents/prompts.py 的既有文案），保证向后兼容、语义零漂移。
- 新增版本用 register() 追加，旧版本不删除（可回放、可回归对比）。
- get_role(role, version) 缺版本时 fail-closed 抛 KeyError，绝不静默回退到其他版本
  （评测时「拿错版本」是最危险的隐性错误）。

这里的模板变量目前极少（角色 prompt 基本是静态文案），版本化价值主要在
「可追踪 + 可评测」而非「运行时动态拼装」——后者留给 Skill/上下文注入承担。
"""

from __future__ import annotations

from typing import Any

from agent_workbench.agents import prompts as _legacy
from agent_workbench.prompt.template import PromptTemplate

_V1 = "1.0"

# 当前既有的角色 prompt 文案（v1）—— 从 agents/prompts.py 引用，不复制
_DEFAULT_ROLES: dict[str, str] = {
    "supervisor": _legacy.SUPERVISOR_SYSTEM,
    "researcher": _legacy.RESEARCHER_SYSTEM,
    "coder": _legacy.CODER_SYSTEM,
    "reviewer": _legacy.REVIEWER_SYSTEM,
}


class PromptRegistry:
    def __init__(self) -> None:
        self._templates: dict[str, dict[str, PromptTemplate]] = {}
        for role, text in _DEFAULT_ROLES.items():
            self._templates[role] = {_V1: PromptTemplate(role=role, version=_V1, template=text)}

    def register(self, template: PromptTemplate) -> None:
        """注册一个新版本模板；对已存在的版本抛错（fail-closed，杜绝静默覆盖）."""
        if template.version in self._templates.get(template.role, {}):
            raise ValueError(
                f"prompt version '{template.version}' for role '{template.role}' already registered"
            )
        self._templates.setdefault(template.role, {})[template.version] = template

    def get(self, role: str, version: str = _V1) -> PromptTemplate:
        """按角色 + 版本取模板；缺角色/缺版本 fail-closed 抛 KeyError."""
        try:
            return self._templates[role][version]
        except KeyError as exc:
            raise KeyError(f"no prompt for role '{role}' version '{version}'") from exc

    def versions(self, role: str) -> list[str]:
        """某角色已注册的全部版本（升序）."""
        return sorted(self._templates.get(role, {}))

    def render(self, role: str, version: str = _V1, **variables: Any) -> str:
        """取模板并渲染；变量缺失/版本缺失都 fail-closed."""
        return self.get(role, version).render(**variables)

    def roles(self) -> list[str]:
        return sorted(self._templates)


__all__ = ["PromptRegistry", "PromptTemplate"]
