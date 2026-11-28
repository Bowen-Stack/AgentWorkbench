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
    # P3 §5：多模型 provider 路由。anthropic 走 Messages API（自研 httpx 适配器），
    # ollama 复用 OpenAI 兼容协议（本地 base_url，通常无需 key）。
    llm_provider: Literal["openai", "anthropic", "ollama"] = "openai"
    tool_protocol: Literal["native", "json"] = "native"
    # H2：流式是否请求 usage。auto = 默认请求，遇兼容端点 400 时去掉重试一次；
    # on = 强制请求；off = 不请求（老端点 token 恒 0，预算门禁失效）。
    llm_stream_usage: Literal["auto", "on", "off"] = "auto"

    max_steps: int = Field(default=20, ge=1)
    budget_tokens: int = Field(default=200_000, gt=0)
    concurrency: int = Field(default=2, ge=1)
    approval_timeout_s: int = Field(default=300, ge=0)
    approval_timeout_action: Literal["fail", "reject"] = "fail"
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

    # P3 §1 MCP：要连接的 MCP server 列表（JSON 字符串，默认空 = 不连，保持离线可跑）。
    # 每项：{"command": [...], "args": [...]} 走 stdio，或 {"url": "..."} 走 streamable-http。
    mcp_servers: str = ""

    # P3 §2 Skill：领域能力包目录（每个子目录含 SKILL.md）。默认空 = 不加载，保持离线可跑。
    skills_dir: str = ""

    artifacts_dir: Path = Path("artifacts")
    checkpoint_db: Path = Path("artifacts/checkpoints.db")
    # FUNC-04：任务仓库 + 事件存储共用库；缺省跟随 artifacts_dir（测试隔离友好）
    state_db: Path | None = None
    # REL-03：总线每任务内存历史上限（EventStore 仍是全量来源）
    history_limit: int = Field(default=500, ge=1)
    # REL-07：SSE 订阅队列上限，溢出丢弃最旧事件
    sse_queue_size: int = Field(default=256, ge=1)
    # HYG-05：终态任务保留天数；service.gc() 清理超期的 DB 行与产物目录
    retention_days: int = Field(default=30, ge=1)
    # OBS-04：成本估算单价（每 1k tokens 的金额，0 = 不估算）
    cost_per_1k_tokens: float = Field(default=0.0, ge=0)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_key: SecretStr | None = None
    log_level: str = "INFO"
    otel_enabled: bool = False
    otel_endpoint: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _empty_string_means_unset(cls, data: Any) -> Any:
        # env 文件里的空值（如 AW_LLM_MODEL=）会被读成空字符串，必须当作未设置
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(v, str) and v == "")}
        return data

    @model_validator(mode="after")
    def _check_coherent(self) -> Settings:
        # REL-10：相对数据路径一律相对**仓库根目录**解析为绝对路径（不是进程 cwd），
        # 避免从 frontend/ 等目录启动时数据漂移；启动日志会打印生效路径。
        repo_root = Path(__file__).resolve().parents[2]
        if not self.artifacts_dir.is_absolute():
            self.artifacts_dir = (repo_root / self.artifacts_dir).resolve()
        if "checkpoint_db" not in self.model_fields_set:
            self.checkpoint_db = self.artifacts_dir / "checkpoints.db"
        elif not self.checkpoint_db.is_absolute():
            self.checkpoint_db = (repo_root / self.checkpoint_db).resolve()
        if self.state_db is None:
            self.state_db = self.artifacts_dir / "workbench.db"
        elif not self.state_db.is_absolute():
            self.state_db = (repo_root / self.state_db).resolve()
        if self.llm_api_key is not None:
            if not self.llm_base_url:
                # anthropic 有官方默认端点，允许省略 base_url；openai/ollama 必须显式给出
                if self.llm_provider == "anthropic":
                    self.llm_base_url = "https://api.anthropic.com"
                else:
                    raise ValueError("AW_LLM_BASE_URL must be non-empty when AW_LLM_API_KEY is set")
            if self.sandbox_mode == "local" and not self.allow_insecure_sandbox:
                raise ValueError(
                    "AW_SANDBOX_MODE=local is refused with a real LLM key "
                    "(model-generated code would run unsandboxed on this machine); "
                    "use docker, or explicitly set AW_ALLOW_INSECURE_SANDBOX=true"
                )
        # SEC-07 加固：真实模型判据与 factory 的「有 key = 真实、无 key = mock」约定耦合。
        # 若未来新增无需 key 的本地 provider（如免密 vLLM），必须在 factory 与本处同步
        # 更新该判据，否则 local 沙箱防线会被静默绕过。当前无 key 一律退回 MockProvider，
        # 不产生模型生成代码，故 local 沙箱此时是安全的离线开发降级。
        if self.api_host not in {"127.0.0.1", "localhost", "::1"} and self.api_key is None:
            raise ValueError(
                "AW_API_KEY must be set when AW_API_HOST is not a loopback address "
                "(the API would otherwise be exposed without authentication)"
            )
        # M7：anthropic 配 json 工具协议尚未实现（工具不下发给模型，静默不可用），先拒绝
        if self.llm_provider == "anthropic" and self.tool_protocol == "json":
            raise ValueError(
                "AW_TOOL_PROTOCOL=json is not supported with AW_LLM_PROVIDER=anthropic "
                "(tools are not sent to the model in json mode); use native"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    override = os.environ.get("AW_ENV_FILE")
    # pydantic-settings 的 `_env_file` 是合法运行时参数，但 stub 未暴露；见 test_config.py
    return Settings(_env_file=override) if override else Settings()  # type: ignore[call-arg]
