"""Prompt 工程（P3 §3）：版本化 + 可评测的提示词体系.

把硬编码的 prompt 字符串升级为「版本化模板」：
- 每个角色（supervisor/researcher/coder/reviewer + 通用 generic）有多个版本。
- 模板变量用 `{var}` 占位，装配时注入，而非运行时拼接字符串。
- 版本可回放、可回归：同一 golden set 在两个版本下跑分对比（见 eval.py）。

设计原则：不引第三方 prompt 框架；模板是「数据」不是「代码」，评测闭环才有意义。
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

# 合法的模板占位：{identifier}，identifier 仅含字母/数字/下划线。
# 用严格正则而非 string.Formatter：prompt 里常嵌 JSON 示例（如 {"subtasks": [...]}），
# Formatter 会把 {"subtasks" 误判为变量，正则可精确排除带引号/冒号的 JSON 字面量。
_VARIABLE_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class UndefinedVariableError(Exception):
    """模板引用了未提供的变量（fail-closed：不允许静默漏填）."""


class PromptTemplate(BaseModel):
    """带变量占位的 prompt 模板；render 时缺变量即抛（fail-closed）."""

    role: str
    version: str = "1.0"
    template: str = Field(description="含 {var} 占位的模板文本")

    def variables(self) -> frozenset[str]:
        """模板引用的所有变量名（严格 {identifier} 形式，排除 JSON 字面量）."""
        return frozenset(_VARIABLE_RE.findall(self.template))

    def render(self, **variables: Any) -> str:
        """渲染模板；缺失变量抛 UndefinedVariableError（不静默留空占位）.

        用正则手动替换 {var}，而非 str.format：模板里可能内嵌 JSON 示例
        （如 {"subtasks": [...]}），str.format 会把其中的 { 当格式化符而报错，
        手动替换只动真正的占位符，JSON 字面量原样保留。
        """
        missing = sorted(self.variables() - set(variables))
        if missing:
            raise UndefinedVariableError(
                f"prompt '{self.role}@{self.version}' missing variables: {', '.join(missing)}"
            )
        return _VARIABLE_RE.sub(lambda m: str(variables[m.group(1)]), self.template)
