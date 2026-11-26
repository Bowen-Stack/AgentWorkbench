"""环境变量治理（pydantic-settings，AW_ 前缀，见计划书附录 A）.

env 文件加载顺序：ops/env/local.env → .env（后者覆盖前者）；空值一律视为未设置。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AW_", env_file=("ops/env/local.env", ".env"), extra="forbid"
    )

    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    tool_protocol: Literal["native", "json"] = "native"

    max_steps: int = Field(default=20, ge=1)
    budget_tokens: int = Field(default=200_000, gt=0)
    concurrency: int = Field(default=2, ge=1)
    approval_timeout_s: int = Field(default=300, ge=0)
    review_max_rounds: int = Field(default=2, ge=1)
    browser_max_content_chars: int = Field(default=20_000, gt=0)
    browser_mode: Literal["fake", "playwright"] = "fake"
    browser_headless: bool = True
    browser_domain_allowlist: str = ""
    sandbox_mode: Literal["docker", "local"] = "docker"
    sandbox_mem_limit: str = "512m"
    sandbox_timeout_s: int = Field(default=120, ge=1)
    sandbox_image: str = "python:3.12-slim"
    allow_insecure_sandbox: bool = False

    artifacts_dir: Path = Path("artifacts")
    checkpoint_db: Path = Path("artifacts/checkpoints.db")
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    otel_enabled: bool = False

    @model_validator(mode="before")
    @classmethod
    def _empty_string_means_unset(cls, data: Any) -> Any:
        # env 文件里的空值（如 AW_LLM_MODEL=）会被读成空字符串，必须当作未设置
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(v, str) and v == "")}
        return data

    @model_validator(mode="after")
    def _check_coherent(self) -> Settings:
        if self.llm_api_key is not None:
            if not self.llm_base_url:
                raise ValueError("AW_LLM_BASE_URL must be non-empty when AW_LLM_API_KEY is set")
            if self.sandbox_mode == "local" and not self.allow_insecure_sandbox:
                raise ValueError(
                    "AW_SANDBOX_MODE=local is refused with a real LLM key "
                    "(model-generated code would run unsandboxed on this machine); "
                    "use docker, or explicitly set AW_ALLOW_INSECURE_SANDBOX=true"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    override = os.environ.get("AW_ENV_FILE")
    return Settings(_env_file=override) if override else Settings()


def build_provider(settings: Settings, mode: str = "run"):
    """未配置 LLM 时走 MockProvider（离线跑通全部链路）."""
    from app.llm.mock import MockProvider, demo_script, research_script
    from app.llm.openai_compat import OpenAICompatibleProvider

    if settings.llm_api_key is not None:
        return OpenAICompatibleProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
            model=settings.llm_model,
            protocol=settings.tool_protocol,
        )
    if mode == "research":
        return MockProvider(by_role=research_script())
    return MockProvider(script=demo_script())
