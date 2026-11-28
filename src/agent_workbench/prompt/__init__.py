"""Prompt 工程（P3 §3）：版本化模板 + 变量注入 + 评测闭环.

把硬编码在 agents/prompts.py 与 loop.py 的角色提示词升级为版本化模板。
保持向后兼容：默认版本号即当前文案，现有调用方无需改动语义。
"""

from __future__ import annotations
