"""Skill 协议模型（P3 §2.1）：一次定形，不依赖任何外部 skill 框架.

一个 Skill 的磁盘形态是一个目录，内含 `SKILL.md`（YAML frontmatter + Markdown 正文）。
frontmatter 字段即本模型字段；正文是注入 Agent 的知识/方法论。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class Skill(BaseModel):
    """领域能力包：知识（prompt）+ 关联工具名 + 触发描述."""

    name: str = Field(description="唯一标识，如 'finance-analysis'")
    description: str = Field(description="一句话说明这个技能做什么、何时该用它")
    prompt: str = Field(default="", description="注入 system prompt 的知识/方法论正文")
    tools: list[str] = Field(default_factory=list, description="关联工具名（注册进 ToolRegistry）")
    trigger: list[str] = Field(default_factory=list, description="触发关键词，供路由匹配")
    version: str = Field(default="1.0", description="技能版本，便于回放与回归")
    source: Path | None = Field(default=None, description="加载来源目录（调试/审计用）")

    def render(self) -> str:
        """渲染为一段可注入 system prompt 的文本块."""
        lines = [f"## 技能：{self.name}", self.prompt.strip()]
        if self.tools:
            lines.append("可用工具：" + "、".join(self.tools))
        return "\n\n".join(lines).strip()
