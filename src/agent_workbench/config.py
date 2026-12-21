"""环境变量治理（pydantic-settings，AW_ 前缀，见计划书附录 A）.

env 文件加载顺序：ops/env/local.env → .env（后者覆盖前者）；空值一律视为未设置。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AW_", env_file=("ops/env/local.env", ".env"), extra="forbid"
    )

    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    # 多模型 provider 路由。anthropic 走 Messages API（自研 httpx 适配器），
    # ollama 复用 OpenAI 兼容协议（本地 base_url，通常无需 key）。
    llm_provider: Literal["openai", "anthropic", "ollama"] = "openai"
    # 无 key 时的离线 MockProvider 回退开关。None=自动（仅回环绑定允许离线演示），
    # True=显式允许 mock，False=必须配置真实 key。非回环部署未设该开关且无 key 时
    # 启动即拒绝：避免对外服务在「以为接了真实模型」的情况下静默返回脚本化假回答。
    allow_mock: bool | None = None
    tool_protocol: Literal["native", "json"] = "native"
    # H2：流式是否请求 usage。auto = 默认请求，遇兼容端点 400 时去掉重试一次；
    # on = 强制请求；off = 不请求（老端点 token 恒 0，预算门禁失效）。
    llm_stream_usage: Literal["auto", "on", "off"] = "auto"
    # 单次模型调用（含重试、流式读取全部增量）的总超时（秒）。默认 120s：
    # 足够长回答/工具调用完成，又能防止流挂起或重试叠加无限等待；超时按模型不可用处理。
    llm_timeout_s: float = Field(default=120.0, gt=0)
    # 自定义 Agent 覆盖的生成参数；None = 不显式下发（保持内置角色既有请求契约）
    llm_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    llm_max_tokens: int | None = Field(default=None, ge=16, le=32_768)

    max_steps: int = Field(default=20, ge=1)
    # M11：研究模式的步数上限。研究模式规划 + 全部子任务 + 汇总 + 评审 + 修订
    # 共享同一任务级步数计数，20 步对多 Agent 协作过于紧张（评测代码曾单独放宽到 40）。
    research_max_steps: int = Field(default=40, ge=1)
    budget_tokens: int = Field(default=200_000, gt=0)
    # 每次在途模型调用的 token 预占估计：并发调用在响应前按此值占额度，
    # 结算时按真实 usage 多退少补；可配置以匹配不同模型的典型上下文规模。
    budget_reservation_tokens: int = Field(default=1000, ge=1)
    concurrency: int = Field(default=2, ge=1)
    # 全局同时运行的任务上限：超出的任务在信号量上排队，防止慢模型下无限创建 runner 拖垮进程。
    max_concurrent_tasks: int = Field(default=4, ge=1)
    # 排队任务上限，防止无限创建任务堆积（此前 _queued 无界增长）
    max_pending_tasks: int = Field(default=50, ge=1)
    # 任务创建/启动/恢复接口的单 IP 每分钟请求上限（固定窗口），超出返回 429。
    rate_limit_per_minute: int = Field(default=120, ge=1)
    # 可信反向代理的 IP/CIDR 列表（逗号分隔）。默认空 = 不信任任何代理头，
    # 始终按 TCP 对端地址计数；配置后仅当对端来自可信代理时解析 X-Forwarded-For。
    trusted_proxies: str = ""
    approval_timeout_s: int = Field(default=300, ge=0)
    approval_timeout_action: Literal["fail", "reject"] = "fail"
    review_max_rounds: int = Field(default=2, ge=1)
    # 规划失败 → 受限重规划：评审未通过时允许按评审意见重规划的次数上限。
    # 默认 0 关闭（保持既有行为与对照实验基线不变）；启用后次数写 State.replan_count
    # 进 checkpoint，resume 不会突破上限；已完成子任务 id 语义锁定，重规划只补未完成部分。
    replan_max_rounds: int = Field(default=0, ge=0, le=3)
    browser_max_content_chars: int = Field(default=20_000, gt=0)
    # M11：单条工具结果进入上下文的字符预算。超出部分保留头尾、中间替换为截断说明，
    # 防止大工具结果（沙箱输出/artifact）在低上下文窗口模型（如 8k）上几步就触发 400。
    tool_result_max_chars: int = Field(default=8_000, gt=0)
    # 滚动上下文压缩阈值：超过字符预算时把早期交换压成确定性 system 摘要。
    context_max_chars: int = Field(default=60_000, gt=1_000)
    browser_mode: Literal["fake", "playwright"] = "fake"
    browser_headless: bool = True
    browser_domain_allowlist: str = ""
    # 浏览器出网端口白名单（逗号分隔，默认只放行 80/443）。
    # 端口校验在 DNS 解析之前执行，非白名单端口直接拒绝，避免任意公网端口成为外联/探测通道。
    browser_allowed_ports: str = "80,443"
    sandbox_mode: Literal["docker", "local"] = "docker"
    sandbox_mem_limit: str = "512m"
    sandbox_timeout_s: int = Field(default=120, ge=1)
    # L22：沙箱镜像。开发默认用可变 tag；生产建议固定为 @sha256: 形式 digest，
    # 避免可变 tag 在镜像仓库更新后引入不可控的沙箱环境变化。
    sandbox_image: str = "python:3.12-slim"
    allow_insecure_sandbox: bool = False

    # MCP：要连接的 MCP server 列表（JSON 字符串，默认空 = 不连，保持离线可跑）。
    # 每项：{"command": [...], "args": [...]} 走 stdio，或 {"url": "..."} 走 streamable-http。
    mcp_servers: str = ""

    # Skill：领域能力包目录（每个子目录含 SKILL.md）。默认空 = 不加载，保持离线可跑。
    skills_dir: str = ""

    # H1：LLM 轨迹录制/回放开关。live = 直连真实 provider；
    # record = 直连并追加录制到 llm_replay_file；replay = 离线回放（不调真实模型）。
    llm_mode: Literal["live", "record", "replay"] = "live"
    llm_replay_file: Path = Path("artifacts/llm_replay.jsonl")

    artifacts_dir: Path = Path("artifacts")
    checkpoint_db: Path = Path("artifacts/checkpoints.db")
    # 任务仓库 + 事件存储共用库；缺省跟随 artifacts_dir（测试隔离友好）
    state_db: Path | None = None
    # 总线每任务内存历史上限（EventStore 仍是全量来源）
    history_limit: int = Field(default=500, ge=1)
    # 总线在内存中保留事件窗口的任务数上限（超出按 LRU 驱逐旧任务窗口）
    history_max_tasks: int = Field(default=512, ge=1)
    # SSE 订阅队列上限，溢出丢弃最旧事件
    sse_queue_size: int = Field(default=256, ge=1)
    # SSE 连接全局上限，防止开放注册下大量连接各持一个 Queue(256) 耗尽内存/FD
    max_sse_connections: int = Field(default=500, ge=1)
    # 单用户 SSE 连接上限，防止单个账号占满全局连接额度
    max_sse_connections_per_user: int = Field(default=20, ge=1)
    # 终态任务保留天数；service.gc 清理超期的 DB 行与产物目录
    retention_days: int = Field(default=30, ge=1)
    # 单个 trace.jsonl 的最大字节数（超过后轮转为 trace.jsonl.1，只保留 1 个备份）
    trace_max_bytes: int = Field(default=10 * 1024 * 1024, ge=0)
    # 录制的 LLM 回放文件保留天数；service.gc 按记录中的 ts 清理超期行
    replay_retention_days: int = Field(default=30, ge=1)
    # 长期记忆治理：单命名空间最大条数与条目存活天数（超限淘汰最旧、过期不参与检索）
    memory_max_items: int = Field(default=500, ge=1)
    memory_ttl_days: int = Field(default=90, ge=1)
    # 成本估算单价（每 1k tokens 的金额，0 = 不估算）。旧配置项继续作为
    # 统一单价（输入/输出未分别配置时）；新配置可分别设置输入、输出单价。
    cost_per_1k_tokens: float = Field(default=0.0, ge=0)
    cost_input_per_1k_tokens: float = Field(default=0.0, ge=0)
    cost_output_per_1k_tokens: float = Field(default=0.0, ge=0)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_key: SecretStr | None = None
    # ---- 用户体系 / 数据隔离（默认关闭：单用户模式，行为与旧版一致） ----
    # 开启后所有 /api/* 与 /metrics 需要登录会话或（配置了 AW_API_KEY 时）API key；
    # 每个用户只能访问自己的任务/Agent/记忆，内置预设对所有用户只读可见。
    auth_enabled: bool = False
    # 是否开放自助注册；关闭后仅管理员可通过 /api/v1/admin/users 创建用户
    # 默认关闭自助注册。公网开启用户体系时若放任注册，任何匿名者都能建号并
    # 消耗模型额度；默认由管理员建号（AW_AUTH_ALLOW_REGISTRATION=true 才开放自助注册）。
    auth_allow_registration: bool = False
    # 会话令牌有效期（秒）；过期后需重新登录
    auth_session_ttl_s: int = Field(default=7 * 24 * 3600, ge=60)
    # 注册/登录接口的单 IP 每分钟请求上限（防暴力尝试）
    # 认证路径的 IP 高水位 DoS 防护（登录/注册各独立桶）；暴力破解由
    # auth.py 的账号维度失败计数承担。此前默认 10 次/分钟导致同 IP 正常用户被误锁。
    auth_rate_limit_per_minute: int = Field(default=100, ge=1)
    # 密码最小长度
    auth_password_min_length: int = Field(default=8, ge=6, le=128)
    # 初始管理员（可选）：启动时若该用户名不存在则创建；已存在则确保管理员身份。
    # 用户名与密码必须同时配置。
    auth_admin_username: str | None = None
    auth_admin_password: SecretStr | None = None
    # 开启用户体系时 AW_API_KEY 绑定的用户（用户名；默认绑定迁移生成的 default 用户）
    auth_api_key_user: str = "default"
    # 额外 TrustedHost 白名单（逗号分隔）；测试环境由 fixture 显式注入 test/testserver。
    extra_trusted_hosts: str = ""
    log_level: str = "INFO"
    otel_enabled: bool = False
    otel_endpoint: str | None = None
    # 追踪采样率（0~1，默认全部采样）
    otel_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)

    @model_validator(mode="before")
    @classmethod
    def _empty_string_means_unset(cls, data: Any) -> Any:
        # env 文件里的空值（如 AW_LLM_MODEL=）会被读成空字符串，必须当作未设置
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(v, str) and v == "")}
        return data

    @model_validator(mode="after")
    def _check_coherent(self) -> Settings:
        # 相对数据路径解析为绝对路径，避免从 frontend/ 等目录启动时数据漂移。
        # 可编辑安装时 __file__ 位于 src/agent_workbench/config.py，parents[2] 即仓库根；
        # wheel 安装（如 Docker 镜像）时 __file__ 位于 site-packages，不能再用 parents[2]
        # 定位仓库根，否则会把 artifacts 写到 Python 安装目录下导致 PermissionError。
        _here = Path(__file__).resolve()
        repo_root = Path.cwd() if "site-packages" in _here.parts else _here.parents[2]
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
        # 加固：真实模型判据与 factory 的「有 key = 真实、无 key = mock」约定耦合。
        # 若未来新增无需 key 的本地 provider（如免密 vLLM），必须在 factory 与本处同步
        # 更新该判据，否则 local 沙箱防线会被静默绕过。当前无 key 一律退回 MockProvider，
        # 不产生模型生成代码，故 local 沙箱此时是安全的离线开发降级。
        # Docker sets AW_API_HOST=0.0.0.0 to match its actual uvicorn bind address.
        # 开启用户体系后对外绑定由登录会话保护，不再强制要求单一 AW_API_KEY。
        if self.api_host not in _LOOPBACK_HOSTS and self.api_key is None and not self.auth_enabled:
            raise ValueError(
                "AW_API_KEY must be set when AW_API_HOST is not a loopback address "
                "(the API would otherwise be exposed without authentication)"
            )
        self._check_auth()
        # 无 key 的 MockProvider 回退门禁：回放模式（replay）不需要 key，其余场景下
        # 显式关闭 mock、或对外绑定却未显式允许 mock 时，启动即失败而不是静默跑假模型。
        if self.llm_api_key is None and self.llm_mode != "replay":
            self._check_mock_fallback()
        self._check_subsystems(repo_root)
        return self

    def _check_auth(self) -> None:
        """校验用户体系相关配置（管理员凭据成对出现、用户名格式等）."""
        admin_user = self.auth_admin_username
        admin_password = self.auth_admin_password
        if (admin_user is None) != (admin_password is None):
            raise ValueError(
                "AW_AUTH_ADMIN_USERNAME and AW_AUTH_ADMIN_PASSWORD must be set together"
            )
        if admin_user is not None and admin_password is not None:
            if not admin_user.strip():
                raise ValueError("AW_AUTH_ADMIN_USERNAME must be non-empty")
            if len(admin_password.get_secret_value()) < self.auth_password_min_length:
                raise ValueError(
                    "AW_AUTH_ADMIN_PASSWORD must be at least "
                    f"{self.auth_password_min_length} characters"
                )
        if not self.auth_api_key_user.strip():
            raise ValueError("AW_AUTH_API_KEY_USER must be non-empty")

    def _check_mock_fallback(self) -> None:
        if self.allow_mock is False:
            raise ValueError("AW_LLM_API_KEY must be set when AW_ALLOW_MOCK=false")
        if self.allow_mock is None and self.api_host not in _LOOPBACK_HOSTS:
            raise ValueError(
                "AW_LLM_API_KEY must be set when AW_API_HOST is not a loopback address "
                "(offline MockProvider fallback is disabled for network-exposed deployments); "
                "set AW_ALLOW_MOCK=true to explicitly opt in to mock mode"
            )

    def mock_provider_allowed(self) -> bool:
        """无 LLM key 时是否允许回退 MockProvider：显式开关优先，未设时仅回环绑定允许."""
        if self.allow_mock is not None:
            return self.allow_mock
        return self.api_host in _LOOPBACK_HOSTS

    def _check_subsystems(self, repo_root: Path) -> None:
        """H1：校验并规范化 MCP / Skill 配置（独立方法，避免 _check_coherent 分支过多）.

        注：MCP 校验在 config 层内联（不 import mcp 包），因 config 是分层最底层，
        反向依赖 mcp 会破坏 import-linter 分层契约；校验逻辑与 mcp.parse_mcp_servers 等价。
        """
        # MCP 配置在加载即校验（非法 JSON 或非数组立即报错，而非静默忽略）
        if self.mcp_servers.strip():
            try:
                data = json.loads(self.mcp_servers)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid AW_MCP_SERVERS JSON: {exc}") from exc
            if not isinstance(data, list):
                raise ValueError("AW_MCP_SERVERS must be a JSON array")
            for item in data:
                if not isinstance(item, dict) or ("url" not in item and "command" not in item):
                    raise ValueError("each MCP server entry needs 'url' or 'command'")
        # skills_dir 相对仓库根解析为绝对路径（与数据目录口径一致）
        if self.skills_dir and not Path(self.skills_dir).is_absolute():
            self.skills_dir = str((repo_root / self.skills_dir).resolve())


@lru_cache
def get_settings() -> Settings:
    override = os.environ.get("AW_ENV_FILE")
    # pydantic-settings 的 `_env_file` 是合法运行时参数，但 stub 未暴露；见 test_config.py
    return Settings(_env_file=override) if override else Settings()  # type: ignore[call-arg]
