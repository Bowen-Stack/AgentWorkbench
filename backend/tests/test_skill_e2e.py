"""Skill 端到端集成测试（P3 §2.2）：注入编排循环后全链路可跑.

用 MockProvider 离线确定性验证：
1. Skill 知识注入 system prompt，AgentRunner 仍完整跑通（正交无侵入）。
2. Skill 关联的已存在工具在循环中可见、可调用。
"""

from __future__ import annotations

from pathlib import Path

from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.loop import AgentRunner
from agent_workbench.core.models import EventType, LLMResponse, Message, Task, ToolCall
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider
from agent_workbench.skill.model import Skill
from agent_workbench.skill.registry import SkillRegistry
from agent_workbench.skill.runtime import SkillRuntime
from agent_workbench.tools import default_registry


def _settings(tmp_path: Path) -> Settings:
    return Settings(artifacts_dir=tmp_path, llm_api_key=None)


async def test_skill_augmented_prompt_flows_through_runner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()

    skills = SkillRegistry()
    skills.register(
        Skill(name="finance", description="d", prompt="财报分析方法：先看营收再看现金流")
    )
    runtime = SkillRuntime(skills)

    provider = MockProvider(script=[LLMResponse(content="最终回答", tokens=50)])
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    registry = default_registry(tmp_path)
    runner = AgentRunner(provider, registry, bus, settings, gate, role="researcher")

    # 关键：system prompt 经过 Skill 增强后进入 messages
    base = "[role:researcher] 你是研究员。"
    augmented = runtime.augment_system_prompt(base)
    messages = [Message(role="system", content=augmented), Message(role="user", content="分析一下")]
    state = State(task=Task(title="t", goal="g"))

    try:
        final = await runner.run(state, messages, "researcher")
    finally:
        await bus.stop()

    assert final == "最终回答"
    # system prompt 里确实带了 Skill 知识
    assert "财报分析方法" in messages[0].content
    assert "已加载技能" in messages[0].content


async def test_skill_tool_visible_in_loop(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    bus = MessageBus(tmp_path)
    await bus.start()

    skills = SkillRegistry()
    skills.register(Skill(name="artifacts", description="d", tools=["builtin.list_artifacts"]))
    runtime = SkillRuntime(skills)

    registry = default_registry(tmp_path)
    registered = runtime.register_tools(registry)
    assert registered == ["builtin.list_artifacts"]

    provider = MockProvider(
        script=[
            LLMResponse(
                tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})], tokens=10
            ),
            LLMResponse(content="完成", tokens=10),
        ]
    )
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    runner = AgentRunner(provider, registry, bus, settings, gate, role="coder")
    messages = [
        Message(role="system", content="[role:coder] coder"),
        Message(role="user", content="列出产物"),
    ]
    state = State(task=Task(title="t", goal="g"))

    try:
        final = await runner.run(state, messages, "coder")
    finally:
        await bus.stop()

    assert final == "完成"
    types = [e.type for e in bus.history(state.task.id)]
    assert EventType.TOOL_RESULT in types
