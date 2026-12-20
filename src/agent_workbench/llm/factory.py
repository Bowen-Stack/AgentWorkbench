"""Provider 工厂：配置 → Provider 的装配属于 llm 层，config 保持无应用依赖."""

from __future__ import annotations

from agent_workbench.config import Settings
from agent_workbench.llm.anthropic import AnthropicProvider
from agent_workbench.llm.mock import MockProvider, demo_script, research_script
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.llm.replay import RecordingProvider, ReplayProvider


def build_provider(settings: Settings, mode: str = "run") -> LLMProvider:
    """按 ``llm_provider`` 装配真实 Provider；未配置 LLM 时走 MockProvider（离线可跑）.

    H1：``AW_LLM_MODE`` 决定是否套一层录制/回放：
    - record：直连真实 provider 并追加录制到 ``AW_LLM_REPLAY_FILE``；
    - replay：离线回放（不调真实模型，未命中即 ReplayMissError）；
    - live：默认，直连。
    """
    if settings.llm_mode == "replay":
        return ReplayProvider(settings.llm_replay_file)

    provider: LLMProvider
    if settings.llm_api_key is not None:
        if settings.llm_provider == "anthropic":
            provider = AnthropicProvider(
                base_url=settings.llm_base_url or "https://api.anthropic.com",
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
                protocol=settings.tool_protocol,
                timeout_s=settings.llm_timeout_s,
                temperature=settings.llm_temperature,
                max_tokens=settings.llm_max_tokens,
            )
        else:
            # openai / ollama 均走 OpenAI 兼容协议，仅 base_url 差异
            provider = OpenAICompatibleProvider(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
                protocol=settings.tool_protocol,
                stream_usage=settings.llm_stream_usage,
                timeout_s=settings.llm_timeout_s,
                temperature=settings.llm_temperature,
                max_tokens=settings.llm_max_tokens,
            )
    elif not settings.mock_provider_allowed():
        # 无 key 且部署形态不允许离线 mock（对外绑定或显式关闭）：直接失败，
        # 不静默返回脚本化响应冒充真实模型。
        raise RuntimeError(
            "no LLM API key configured (AW_LLM_API_KEY is empty) and offline mock mode is "
            "not allowed for this deployment; set AW_LLM_API_KEY + AW_LLM_BASE_URL, or set "
            "AW_ALLOW_MOCK=true to explicitly run with the scripted MockProvider"
        )
    elif mode == "research":
        provider = MockProvider(by_role=research_script())
    else:
        provider = MockProvider(script=demo_script())

    if settings.llm_mode == "record":
        return RecordingProvider(provider, settings.llm_replay_file)
    return provider
