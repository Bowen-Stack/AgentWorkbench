"""配置治理回归（校验 / local 护栏 / env 链路）."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_workbench.config import Settings


@pytest.mark.parametrize(
    "overrides",
    [
        {"concurrency": 0},
        {"max_concurrent_tasks": 0},
        {"rate_limit_per_minute": 0},
        {"memory_max_items": 0},
        {"memory_ttl_days": 0},
        {"max_steps": -5},
        {"budget_tokens": -1},
        {"budget_tokens": 0},
        {"api_port": 0},
        {"api_port": 70000},
        {"sandbox_timeout_s": 0},
    ],
)
def test_settings_reject_invalid_values(overrides: dict) -> None:
    with pytest.raises(ValidationError):
        Settings(llm_api_key=None, **overrides)


def test_api_key_requires_base_url() -> None:
    with pytest.raises(ValidationError, match="AW_LLM_BASE_URL"):
        Settings(llm_api_key="k", llm_base_url=None)
    with pytest.raises(ValidationError, match="AW_LLM_BASE_URL"):
        Settings(llm_api_key="k", llm_base_url="")


def test_anthropic_provider_defaults_base_url() -> None:
    settings = Settings(llm_api_key="k", llm_provider="anthropic", llm_base_url=None)
    assert settings.llm_base_url == "https://api.anthropic.com"


def test_llm_provider_rejects_unknown_value() -> None:
    with pytest.raises(ValidationError):
        Settings(llm_provider="gemini")


def test_local_sandbox_refused_with_real_llm() -> None:
    with pytest.raises(ValidationError, match="AW_ALLOW_INSECURE_SANDBOX"):
        Settings(llm_api_key="k", llm_base_url="https://api.example.com/v1", sandbox_mode="local")
    settings = Settings(
        llm_api_key="k",
        llm_base_url="https://api.example.com/v1",
        sandbox_mode="local",
        allow_insecure_sandbox=True,
    )
    assert settings.sandbox_mode == "local"


def test_local_sandbox_allowed_with_mock() -> None:
    settings = Settings(llm_api_key=None, sandbox_mode="local")
    assert settings.sandbox_mode == "local"


def test_api_key_is_secret() -> None:
    settings = Settings(llm_api_key="super-secret-value", llm_base_url="https://x")
    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in settings.model_dump_json()
    assert settings.llm_api_key.get_secret_value() == "super-secret-value"


def test_env_file_loaded_and_empty_means_unset(tmp_path: Path) -> None:
    env_file = tmp_path / "local.env"
    env_file.write_text(
        "AW_LLM_API_KEY=from-file\n"
        "AW_LLM_BASE_URL=https://api.example.com/v1\n"
        "AW_LLM_MODEL=\n"
        "AW_CONCURRENCY=3\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "from-file"
    assert settings.llm_model == "gpt-4o-mini"
    assert settings.concurrency == 3


def test_unknown_env_var_rejected(tmp_path: Path) -> None:
    env_file = tmp_path / "local.env"
    env_file.write_text("AW_LLMFUSE_ENABLED=false\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Settings(_env_file=env_file)


def test_shipped_example_file_is_valid(tmp_path: Path) -> None:
    example = Path(__file__).resolve().parents[2] / "ops" / "env" / "local.env.example"
    settings = Settings(_env_file=example)
    assert settings.llm_api_key is None
    assert settings.sandbox_mode == "docker"


def test_invalid_mcp_servers_json_rejected() -> None:
    """H1：非法 AW_MCP_SERVERS JSON 在加载即报错，而非静默忽略."""
    with pytest.raises(ValidationError, match="AW_MCP_SERVERS"):
        Settings(llm_api_key=None, mcp_servers="not-json")


def test_mcp_servers_non_array_rejected() -> None:
    """H1：AW_MCP_SERVERS 非数组时立即报错."""
    with pytest.raises(ValidationError, match="AW_MCP_SERVERS"):
        Settings(llm_api_key=None, mcp_servers='{"command": "x"}')


def test_valid_mcp_servers_accepted() -> None:
    """H1：合法 MCP server 配置通过校验."""
    settings = Settings(
        llm_api_key=None,
        mcp_servers='[{"command": "node", "args": ["server.js"]}, {"url": "http://x"}]',
    )
    assert settings.mcp_servers.startswith("[")


def test_skills_dir_resolved_relative_to_repo_root() -> None:
    """H1：skills_dir 相对路径解析为仓库根绝对路径."""
    settings = Settings(llm_api_key=None, skills_dir="skills")
    assert Path(settings.skills_dir).is_absolute()
