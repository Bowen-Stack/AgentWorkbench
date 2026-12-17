"""Skill 体系：可动态加载的领域能力包.

Skill ≠ Tool：
- Tool 是「原子副作用动作」，由 LLM 在循环中主动调用（有 schema / 治理 / 审批）。
- Skill 是「领域能力包」，= 知识（注入 system prompt）+ 关联工具 + 使用说明，
  它改变的是 Agent 的能力边界与知识，而不是「多一个可调函数」。

本包只做模型 + 加载 + 注册，不碰 LLM SDK。
"""
