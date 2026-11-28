"""Provider 工厂路由测试（P3 §5）：llm_provider → 正确 Provider 类型，未配 key 走 Mock."""

from __future__ import annotations

from agent_workbench.config import Settings
from agent_workbench.llm.anthropic import AnthropicProvider
from agent_workbench.llm.factory import build_provider
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider


def test_anthropic_routes_to_anthropic_provider() -> None:
    settings = Settings(llm_api_key="k", llm_provider="anthropic")
    provider = build_provider(settings)
    assert isinstance(provider, AnthropicProvider)


def test_openai_routes_to_openai_provider() -> None:
    settings = Settings(llm_api_key="k", llm_base_url="https://x/v1", llm_provider="openai")
    provider = build_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)


def test_ollama_reuses_openai_provider() -> None:
    settings = Settings(
        llm_api_key="k", llm_base_url="http://localhost:11434/v1", llm_provider="ollama"
    )
    provider = build_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)


def test_no_key_falls_back_to_mock() -> None:
    provider = build_provider(Settings(llm_api_key=None))
    assert isinstance(provider, MockProvider)
