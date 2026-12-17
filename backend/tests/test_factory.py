"""Provider 工厂路由测试：llm_provider → 正确 Provider 类型，未配 key 走 Mock."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_workbench.config import Settings
from agent_workbench.llm.anthropic import AnthropicProvider
from agent_workbench.llm.factory import build_provider
from agent_workbench.llm.mock import MockProvider
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider
from agent_workbench.llm.replay import RecordingProvider, ReplayProvider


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


def test_exposed_binding_without_key_refuses_mock_unless_opted_in() -> None:
    """对外绑定（非回环）无 key 时不得静默走 mock，除非显式 AW_ALLOW_MOCK=true."""
    with pytest.raises(ValidationError, match="AW_ALLOW_MOCK"):
        Settings(llm_api_key=None, api_host="0.0.0.0", api_key="inbound-secret")
    settings = Settings(
        llm_api_key=None,
        api_host="0.0.0.0",
        api_key="inbound-secret",
        allow_mock=True,
    )
    assert settings.mock_provider_allowed() is True
    assert isinstance(build_provider(settings), MockProvider)


def test_allow_mock_false_requires_real_key() -> None:
    with pytest.raises(ValidationError, match="AW_ALLOW_MOCK=false"):
        Settings(llm_api_key=None, allow_mock=False)


def test_factory_refuses_silent_mock_fallback_when_disallowed() -> None:
    settings = Settings(llm_api_key=None).model_copy(update={"allow_mock": False})
    with pytest.raises(RuntimeError, match="offline mock mode is not allowed"):
        build_provider(settings)


def test_replay_mode_returns_replay_provider(tmp_path) -> None:
    """H1：AW_LLM_MODE=replay 时返回 ReplayProvider（不调真实模型）."""
    replay_file = tmp_path / "replay.jsonl"
    replay_file.write_text("", encoding="utf-8")
    settings = Settings(
        llm_api_key="k", llm_base_url="https://x/v1", llm_mode="replay", llm_replay_file=replay_file
    )
    provider = build_provider(settings)
    assert isinstance(provider, ReplayProvider)


def test_record_mode_wraps_real_provider() -> None:
    """H1：AW_LLM_MODE=record 时直连真实 provider 并套 RecordingProvider."""
    settings = Settings(llm_api_key="k", llm_base_url="https://x/v1", llm_mode="record")
    provider = build_provider(settings)
    assert isinstance(provider, RecordingProvider)
    assert isinstance(provider._inner, OpenAICompatibleProvider)


def test_live_mode_returns_bare_provider() -> None:
    """H1：AW_LLM_MODE=live（默认）时不套录制/回放."""
    settings = Settings(llm_api_key="k", llm_base_url="https://x/v1")
    provider = build_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)
