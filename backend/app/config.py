"""环境变量治理（pydantic-settings，AW_ 前缀，见计划书附录 A）."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AW_", extra="ignore")

    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    tool_protocol: Literal["native", "json"] = "native"

    max_steps: int = 20
    budget_tokens: int = 200_000
    concurrency: int = 2
    approval_timeout_s: int = 300
    review_max_rounds: int = 2
    browser_max_content_chars: int = 20_000
    browser_mode: Literal["fake", "playwright"] = "fake"
    browser_headless: bool = True
    browser_domain_allowlist: str = ""
    browser_allow_click: bool = False
    sandbox_mode: Literal["docker", "local"] = "docker"
    sandbox_mem_limit: str = "512m"
    sandbox_timeout_s: int = 120
    sandbox_image: str = "python:3.12-slim"

    artifacts_dir: Path = Path("artifacts")
    checkpoint_db: Path = Path("artifacts/checkpoints.db")
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    log_level: str = "INFO"
    otel_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()


def build_provider(settings: Settings, mode: str = "run"):
    """未配置 LLM 时走 MockProvider（离线跑通全部链路）."""
    from app.llm.mock import MockProvider, demo_script, research_script
    from app.llm.openai_compat import OpenAICompatibleProvider

    if settings.llm_api_key:
        return OpenAICompatibleProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            protocol=settings.tool_protocol,
        )
    if mode == "research":
        return MockProvider(by_role=research_script())
    return MockProvider(script=demo_script())
