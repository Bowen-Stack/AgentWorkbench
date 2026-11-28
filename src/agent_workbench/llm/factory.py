"""Provider 工厂（ARCH-01）：配置 → Provider 的装配属于 llm 层，config 保持无应用依赖."""

from __future__ import annotations

from agent_workbench.config import Settings
from agent_workbench.llm.anthropic import AnthropicProvider
from agent_workbench.llm.mock import MockProvider, demo_script, research_script
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider
from agent_workbench.llm.provider import LLMProvider


def build_provider(settings: Settings, mode: str = "run") -> LLMProvider:
    """按 ``llm_provider`` 装配真实 Provider；未配置 LLM 时走 MockProvider（离线可跑）."""
    if settings.llm_api_key is not None:
        if settings.llm_provider == "anthropic":
            return AnthropicProvider(
                base_url=settings.llm_base_url or "https://api.anthropic.com",
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
                protocol=settings.tool_protocol,
            )
        # openai / ollama 均走 OpenAI 兼容协议，仅 base_url 差异
        return OpenAICompatibleProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
            model=settings.llm_model,
            protocol=settings.tool_protocol,
            stream_usage=settings.llm_stream_usage,
        )
    if mode == "research":
        return MockProvider(by_role=research_script())
    return MockProvider(script=demo_script())
