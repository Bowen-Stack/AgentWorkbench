# 运行与配置

> 逐项对照 `src/agent_workbench/config.py`（P0 修复后）。新增/修改环境变量必须同步本文第 4 节、
> PLAN.md 附录 A 与 `ops/env/local.env.example`。
> AgentWorkbench 定位为**多 Agent 研究与评测平台**：单实例部署；默认单用户模式（行为与旧版一致），可显式开启用户体系与数据隔离（`AW_AUTH_ENABLED=true`，见 4.2 节）。仍是单实例 + SQLite 部署，不提供水平扩展或租户级配额。

## 1. 环境要求

- Python ≥3.12（本机验证 3.14；CI 矩阵 ubuntu/windows × Python 3.12/3.13）；Node ≥22.22.2（与锁定 jsdom/ESLint 的 engine 要求一致；本机验证 24）。
- 可选：Docker daemon（禁网沙箱）、Playwright Chromium（`playwright install chromium`，真实浏览器模式）。
- 缺少可选项时自动降级：无 daemon → docker 用例 skip（CI 有 daemon、预拉镜像且固定 digest）；
  本机无 chromium → 浏览器用例 skip（CI 安装 chromium，安全用例实际执行）。
- 生产容器镜像（`Dockerfile`）已内置 Chromium 运行所需的系统依赖和浏览器；本地直接跑源码默认 `AW_BROWSER_MODE=fake`。

## 2. 本地跑通

```bash
pip install -e ".[dev]"          # 含 browser/sandbox/otel extras；最小安装见下
playwright install chromium        # 仅 playwright 模式需要
# 最小安装：pip install -e . ；按需 pip install -e ".[browser]" / ".[sandbox]" / ".[otel]"
cp ops/env/local.env.example ops/env/local.env   # 填 key 后走真实模型；不填走 mock
agent-workbench serve              # 或 python -m uvicorn agent_workbench.api.main:create_app
cd frontend && npm ci && npm run dev
agent-workbench research "调研目标"  # thin client，自动探活/拉起 API
agent-workbench login --username alice --password '...'  # 开启用户体系后登录并保存令牌（~/.agent-workbench/credentials.json，0600）
agent-workbench whoami / logout                           # 查看当前用户 / 登出并清除本机令牌（也可用 --token 或 AW_TOKEN）
agent-workbench list               # 任务列表（含 interrupted，可 resume）
agent-workbench cancel <task_id>   # 取消运行中任务
agent-workbench approve <task_id> [--reject] [--approval-id ID]  # 人工签字（FUNC-13）
agent-workbench gc [--retention-days N]  # 清理超期终态任务与产物目录
python -m agent_workbench.eval                 # 离线评测；--nightly 需真实 key
python docs/audit/probes.py        # 体检探针复跑
python ops/stress_check.py         # 内存压力检查（只在专用实例上运行）
```

启动日志会声明运行模式：`llm mode: real model`（带模型名与 base_url，**绝不打印 key**）
或 `llm mode: mock (offline…)`；local 沙箱模式另有醒目降级警告。前端在 `/api/v1/stats` 返回 `mock_llm=true`
（或等价运行模式字段）时，会在页面顶部与报告页显示模拟模式提示条；字段缺失时不显示。

## 3. 配置链路（P0 FUNC-06/REL-05）

- 加载顺序：**OS 环境变量 > `.env` > `ops/env/local.env`**（pydantic-settings，`AW_` 前缀；`model_config.env_file=("ops/env/local.env", ".env")`，后列文件覆盖前列文件，进程环境变量覆盖全部文件）。设置 `AW_ENV_FILE` 时改为只读取该文件。
- **空值视为未设置**（示例文件里的 `AW_LLM_MODEL=` 不会把模型名变成空串）。
- **未知 `AW_*` 变量拒绝启动**（extra=forbid）；拼错变量名会立刻报错而不是静默忽略。
- 字段约束启动即校验：concurrency≥1、max_steps≥1、budget_tokens>0、端口 1–65535 等。
- **token 预算**：每次模型调用前用消息内容估算输入 token 加上最大输出 token（`llm_max_tokens`，未配置时为 `AW_BUDGET_RESERVATION_TOKENS`），若预计会超出剩余预算则不发起调用并直接按预算耗尽处理（`budget.exceeded`）；调用返回后按实际 usage 结算，超限响应不落账，避免明显超支。自定义 Agent 单 Agent 与研究模式角色 worker 的实际上限均为 `min(AW_BUDGET_TOKENS, token_budget)`（角色上限按该角色累计用量计）。
- 配置了 `AW_LLM_API_KEY` 则 `AW_LLM_BASE_URL` 必须非空（anthropic provider 可用官方默认端点）；key 以 SecretStr 存储，日志/repr 不泄露。
- 真实 key + `AW_SANDBOX_MODE=local` → 启动拒绝，除非 `AW_ALLOW_INSECURE_SANDBOX=true`。
- 非回环绑定（`AW_API_HOST` 不是 `127.0.0.1`/`localhost`/`::1`）必须配 `AW_API_KEY` 或开启 `AW_AUTH_ENABLED=true`（由登录会话保护），否则启动拒绝；无 key 且未显式 `AW_ALLOW_MOCK=true` 时同样拒绝。
- 用户体系：开启后除 `/api/v1/auth/config|register|login` 外，`/api/*` 与 `/metrics` 均需有效会话令牌或绑定了用户的 `AW_API_KEY`；管理员用户名与密码必须成对配置，密码长度不小于 `AW_AUTH_PASSWORD_MIN_LENGTH`。
- CLI `--env-file <path>` 覆盖 env 文件（经 `AW_ENV_FILE` 传递给自动拉起的 uvicorn 子进程）。

## 4. 环境变量全表（与 `src/agent_workbench/config.py` 的 `Settings` 一一对应）

`ops/env/local.env.example` 覆盖下表除 `AW_ENV_FILE` 外的全部变量（示例中注释掉的条目为可选，取消注释即可生效）。

| 变量 | 默认 | 约束/取值 | 说明 |
|---|---|---|---|
| AW_LLM_BASE_URL | None | 配 key 时必填非空 | OpenAI 兼容端点 |
| AW_LLM_API_KEY | None | SecretStr | 配置后走真实模型 |
| AW_LLM_MODEL | gpt-4o-mini | | 模型名 |
| AW_LLM_PROVIDER | openai | openai\|anthropic\|ollama | provider 路由（anthropic 默认官方端点） |
| AW_ALLOW_MOCK | None | true\|false | 无 key 时的 MockProvider 回退开关；未设=仅回环绑定允许，对外绑定无 key 必须显式 true 否则拒绝启动 |
| AW_LLM_MODE | live | live\|record\|replay | 轨迹录制/离线回放 |
| AW_LLM_REPLAY_FILE | artifacts/llm_replay.jsonl | 路径 | record/replay 轨迹文件 |
| AW_LLM_STREAM_USAGE | auto | auto\|on\|off | 流式 usage 请求策略 |
| AW_LLM_TIMEOUT_S | 120 | >0 | 单次模型调用总超时（含重试与流式读取），超时按模型不可用处理 |
| AW_LLM_TEMPERATURE | None | 0~2 | 自定义 Agent 覆盖的温度；None=不显式下发请求参数（保持内置角色既有行为） |
| AW_LLM_MAX_TOKENS | None | 16–32768 | 自定义 Agent 覆盖的最大输出 token；None=不显式下发 |
| AW_TOOL_PROTOCOL | native | native\|json | 工具调用双通道 |
| AW_MAX_STEPS | 20 | ≥1 | 单 runner 步数上限 |
| AW_RESEARCH_MAX_STEPS | 40 | ≥1 | 研究模式共享步数上限 |
| AW_BUDGET_TOKENS | 200000 | >0 | token 预算 |
| AW_BUDGET_RESERVATION_TOKENS | 1000 | ≥1 | 在途模型调用 token 预占估计（不超过剩余预算，结算多退少补）；未配置模型最大输出 token 时也作为调用前「最大输出」估算值 |
| AW_CONCURRENCY | 2 | ≥1 | 子任务并发上限 |
| AW_MAX_CONCURRENT_TASKS | 4 | ≥1 | 全局同时运行的任务上限，超出在信号量上排队 |
| AW_MAX_PENDING_TASKS | 50 | ≥1 | 排队等待执行的任务上限，防止无限创建导致队列无界堆积 |
| AW_MAX_SSE_CONNECTIONS | 500 | ≥1 | SSE 事件流全局并发连接上限，超出拒绝新连接（防 Queue/FD 耗尽） |
| AW_MAX_SSE_CONNECTIONS_PER_USER | 20 | ≥1 | 单个用户的 SSE 并发连接上限，防止单账号占满全局额度 |
| AW_RATE_LIMIT_PER_MINUTE | 120 | ≥1 | 任务创建/启动/恢复与自定义 Agent 试运行（dry-run）的单 IP 每分钟上限，超出 429 + Retry-After（先鉴权再限流） |
| AW_TRUSTED_PROXIES | "" | 逗号分隔 IP/CIDR | 可信反向代理列表；默认空=始终按 TCP 对端地址计数，不信任 X-Forwarded-For；仅当对端属于列表时取 XFF 右侧首个非可信地址 |
| AW_APPROVAL_TIMEOUT_S | 300 | ≥0 | 0=立即超时（fail-closed） |
| AW_APPROVAL_TIMEOUT_ACTION | fail | fail\|reject | reject=超时跳过该次调用继续任务 |
| AW_REVIEW_MAX_ROUNDS | 2 | ≥1 | 评审轮数 |
| AW_REPLAN_MAX_ROUNDS | 0 | 0–3 | 规划失败→受限重规划次数上限；0=关闭。评审未通过时带评审意见重规划，已完成子任务 id 语义锁定，轮次进 checkpoint |
| AW_TOOL_RESULT_MAX_CHARS | 8000 | >0 | 单条工具结果进入上下文的字符预算 |
| AW_CONTEXT_MAX_CHARS | 60000 | >1000 | 滚动上下文压缩阈值：历史总字符超限时保首尾、摘要中间 |
| AW_BROWSER_MODE | fake | fake\|playwright | 浏览器实现；本地默认 fake，compose 生产默认 playwright |
| AW_BROWSER_HEADLESS | true | bool | 无头 |
| AW_BROWSER_MAX_CONTENT_CHARS | 20000 | >0 | 抓取正文截断 |
| AW_BROWSER_DOMAIN_ALLOWLIST | "" | 逗号分隔域 | 空=不限；子域后缀匹配 |
| AW_BROWSER_ALLOWED_PORTS | 80,443 | 逗号分隔端口 | 浏览器出网端口白名单；默认只放行标准 Web 端口，端口校验先于 DNS |
| AW_SANDBOX_MODE | docker | docker\|local | local 无隔离（见 SECURITY） |
| AW_SANDBOX_IMAGE | python:3.12-slim | | 沙箱镜像；生产建议 @sha256 digest；compose 启动前默认预下载 |
| AW_SANDBOX_MEM_LIMIT | 512m | | docker 内存上限 |
| AW_SANDBOX_TIMEOUT_S | 120 | ≥1 | 沙箱超时 |
| AW_ALLOW_INSECURE_SANDBOX | false | bool | 显式豁免真实 key+local 拒绝 |
| AW_MCP_SERVERS | "" | JSON 数组 | MCP server 列表（stdio `command` 或 http `url`） |
| AW_SKILLS_DIR | "" | 路径 | Skill 目录（空=不加载） |
| AW_ARTIFACTS_DIR | artifacts | 路径 | 产物根；相对路径相对仓库根解析为绝对路径 |
| AW_CHECKPOINT_DB | artifacts/checkpoints.db | 路径 | checkpoint 数据库 |
| AW_STATE_DB | artifacts/workbench.db | 路径 | 任务/事件/长期记忆持久化库（WAL + schema 版本） |
| AW_HISTORY_LIMIT | 500 | ≥1 | 总线每任务内存历史窗口 |
| AW_HISTORY_MAX_TASKS | 512 | ≥1 | 总线保留事件窗口的任务数上限（超出按 LRU 驱逐，回放走 EventStore） |
| AW_SSE_QUEUE_SIZE | 256 | ≥1 | SSE 订阅队列上限，溢出丢最旧 |
| AW_RETENTION_DAYS | 30 | ≥1 | 终态任务与产物保留天数（周期 gc 清理，应用启动后延迟 1 分钟首跑，之后每小时） |
| AW_TRACE_MAX_BYTES | 10485760 | ≥0 | 单个 `trace.jsonl` 字节上限；超过后轮转为 `trace.jsonl.1`（只保留 1 个备份），0=不轮转 |
| AW_REPLAY_RETENTION_DAYS | 30 | ≥1 | LLM 录制回放文件保留天数；周期 gc 按记录 `ts` 清理超期行（无 `ts` 的旧记录保留） |
| AW_MEMORY_MAX_ITEMS | 500 | ≥1 | 长期记忆单命名空间条数上限，超出淘汰最旧（开启用户体系后按用户命名空间分别计数） |
| AW_MEMORY_TTL_DAYS | 90 | ≥1 | 长期记忆条目存活天数，过期不参与检索 |
| AW_COST_PER_1K_TOKENS | 0.0 | ≥0 | 旧版统一成本估算单价（未配置输入/输出分项单价时使用，0=不估算） |
| AW_COST_INPUT_PER_1K_TOKENS | 0.0 | ≥0 | 输入 token 每 1k 单价；与输出单价任一 >0 时启用分项计费 |
| AW_COST_OUTPUT_PER_1K_TOKENS | 0.0 | ≥0 | 输出 token 每 1k 单价；与输入单价任一 >0 时启用分项计费 |
| AW_API_HOST | 127.0.0.1 | | 绑定地址；非回环必须配 AW_API_KEY 或开启 AW_AUTH_ENABLED |
| AW_API_PORT | 8000 | 1–65535 | |
| AW_API_KEY | None | SecretStr | 配置后 /api/* 需 X-API-Key 或 Bearer；未开启用户体系时非回环绑定必填；开启用户体系后绑定到 AW_AUTH_API_KEY_USER 对应用户（不能匿名） |
| AW_AUTH_ENABLED | false | bool | 用户体系与数据隔离总开关；关闭时保持单用户模式，行为与旧版一致 |
| AW_AUTH_ALLOW_REGISTRATION | true | bool | 是否开放 POST /api/v1/auth/register；关闭后仅管理员可经 /api/v1/admin/users 创建用户 |
| AW_AUTH_SESSION_TTL_S | 604800 | ≥60 | 会话令牌有效期（秒），过期后需重新登录 |
| AW_AUTH_RATE_LIMIT_PER_MINUTE | 10 | ≥1 | 注册/登录接口单 IP 每分钟频率上限（防暴力尝试，429 + Retry-After） |
| AW_AUTH_PASSWORD_MIN_LENGTH | 8 | 6–128 | 注册/创建用户/改密时的密码最小长度 |
| AW_AUTH_ADMIN_USERNAME | None | 字符串 | 初始管理员用户名（须与 AW_AUTH_ADMIN_PASSWORD 成对配置）；启动时不存在则创建，已存在则确保管理员身份（不改写密码） |
| AW_AUTH_ADMIN_PASSWORD | None | SecretStr | 初始管理员密码（≥最小长度）；仅在建号时哈希入库，不写日志 |
| AW_AUTH_API_KEY_USER | default | 字符串 | 开启用户体系时 AW_API_KEY 绑定的用户名（默认 default 用户；该用户默认非管理员） |
| AW_EXTRA_TRUSTED_HOSTS | "" | 逗号分隔 Host | 额外 TrustedHost 白名单；测试基建注入 test/testserver，生产默认不含 |
| AW_LOG_LEVEL | INFO | | 日志级别 |
| AW_OTEL_ENABLED | false | bool | OTel 追踪开关 |
| AW_OTEL_ENDPOINT | None | URL | OTLP HTTP 导出端点 |
| AW_OTEL_SAMPLE_RATIO | 1.0 | 0~1 | 追踪采样率（TraceIdRatioBased，父级采样优先） |
| AW_ENV_FILE | — | 路径（meta） | CLI --env-file 内部使用，非 Settings 字段 |

已删除的死配置：`AW_BROWSER_ALLOW_CLICK`、`AW_LLMFUSE_ENABLED`（P0 FUNC-06）；`AW_TRACE_RETENTION_DAYS`（C-H-004：从未接入生产清理，误设会在 extra=forbid 下报错提醒清理）。
### 4.1 自定义 Agent 运维

- **页面入口**：`/agents`（「Agent 管理」）。内置四个只读预设（`preset-supervisor` / `preset-researcher` / `preset-coder` / `preset-reviewer`）与自定义 Agent 分组展示；支持新建、基于预设新建、保存草稿、发布、发布指定草稿、版本历史、回滚、复制、导入/导出 JSON、删除与对话式试运行。
- **存储**：`workbench.db` 迁移 v6 新增 `agent_definitions`、`agent_versions` 两张表，并在 `tasks` 表新增 `agent_json` / `role_agents_json` 快照列。任务创建时把所选定义版本冻结进任务行；之后定义被修改、回滚或删除都不影响历史任务查看与回放，`POST /tasks/{id}/resume` 仍按快照执行。
- **版本规则**：每次保存草稿生成新草稿版本，旧的活动草稿标记 `superseded`；发布把草稿固化为 `published`（已发布版本不可修改/重复发布）；回滚以历史版本内容创建一个新的 `published` 版本，不改写历史。
- **删除保护**：被运行中任务引用的定义删除返回 409；内置预设不可修改/发布/回滚/删除（409）。完成任务后定义可删，任务快照保留。
- **模型配置**：`model.provider` 取 `deployment`（沿用部署 provider）或与部署一致的 `openai` / `anthropic` / `ollama`，不一致时保存/发布返回 422；模型名留空沿用 `AW_LLM_MODEL`；温度与最大输出 token 由 `AW_LLM_TEMPERATURE` / `AW_LLM_MAX_TOKENS` 作为默认覆盖值（定义内可逐 Agent 指定）。**密钥只来自部署配置（`AW_LLM_API_KEY`）**，定义/导出 JSON 均不保存密钥，后端对请求体 `extra=forbid` 拒绝未知字段。
- **工具与记忆**：自定义 Agent 可显式选择任意 `custom_accessible=true` 的已注册工具（内置、浏览器、沙箱、启动时连接的 MCP 工具）；高风险工具仍需人工审批，浏览器 URL 策略与出网检测照常生效。`memory.enabled=true` 时：`namespace=default` 使用部署默认长期记忆命名空间，其他命名空间映射到 `agent:<namespace>` 独立存储；`GET /api/v1/memories` 默认展示默认命名空间，可用 `?namespace=<标签>` 查看/删除/清空某个自定义 Agent 已启用的命名空间（`GET /api/v1/memories/namespaces` 列出可用命名空间及所属 Agent；未在任何定义中启用或带 `agent:` 前缀的命名空间返回 422），前端「长期记忆」页面提供按 Agent 切换入口。开启用户体系后，可用命名空间只来自当前用户自己的 Agent 定义，记忆同时按用户隔离（见 4.2 节「数据归属与隔离」）。
- **试运行**：`POST /api/v1/agents/{id}/dry-run` 为 SSE，使用独立内存事件总线与临时任务 id，不写任务表/事件表/长期记忆（审批状态仅存内存会话）；状态码 `404`（定义或版本不存在）、`422`（选择器/字段非法）；计入任务限流配额。试运行中高风险工具会发出 `approval.required` 并在 `AW_APPROVAL_TIMEOUT_S` 内等待：客户端调用 `POST /api/v1/agents/{id}/dry-run/{run_id}/approve`（`run_id` 为 SSE 的 `dryrun-*` task_id）批准后工具真实执行，拒绝或超时按 `reject` 跳过（`tool.failed`），随后流继续；开启用户体系后只有发起该试运行的用户可以批准或拒绝。
- **可观测**：事件载荷 `agent_definition`（单 Agent 在 `agent.step` / `model.called` / `tool.*` / `task.completed`，研究模式替换角色在 `agent.started` / `agent.step` / `model.called` / `tool.*` / `agent.completed`）标记 `id/version_id/version/name/role`；`GET /api/v1/tasks/{id}/replay` 的步骤与 `summary.agent_definitions` 保留这些引用；`/api/v1/stats` 返回 `agent_definitions` 聚合；`/metrics` 新增 `aw_agent_definition_tasks` 与 `aw_agent_definition_tokens`（标签 `id/name/version`）。
- **备份**：自定义 Agent 表与任务快照都在 `workbench.db` 内，按第 6 节冷备 `workbench.db`（含 WAL/SHM）即一并备份；无需额外目录。

### 4.2 用户体系与数据隔离

- **开关**：`AW_AUTH_ENABLED=true` 开启；默认 `false` 时保持单用户模式（所有数据归属内置 `default` 用户，接口/CLI/测试行为不变）。
- **初始化管理员**（二选一：本项目采用环境变量方式）：设置 `AW_AUTH_ADMIN_USERNAME` 与 `AW_AUTH_ADMIN_PASSWORD`。启动时若该用户名不存在则创建为管理员；若已存在则确保其为管理员但不改写密码。未配置管理员且开放注册时，首个注册用户**不会**自动成为管理员；应在首次启动前配置，或由已有管理员经 `POST /api/v1/admin/users` 建号。
- **注册与登录**：`POST /api/v1/auth/register`（开放注册时可关 `AW_AUTH_ALLOW_REGISTRATION=false`，改为仅管理员建号）、`POST /api/v1/auth/login`（用户名或邮箱 + 密码）、`POST /api/v1/auth/logout`、`GET /api/v1/auth/me`、`GET /api/v1/auth/config`（前端判断是否开启用户体系与是否开放注册）。密码用标准库 `hashlib.scrypt` 加盐慢哈希，明文不落库、不进日志；会话令牌为 `secrets` 生成的不透明随机串，数据库只存 SHA-256 摘要，有效期 `AW_AUTH_SESSION_TTL_S`，登出或管理员停用后立即失效。注册/登录按客户端地址限流（`AW_AUTH_RATE_LIMIT_PER_MINUTE`）；任务写入限流按用户计数。
- **管理员能力**：`GET/POST /api/v1/admin/users`、`PATCH /api/v1/admin/users/{id}` 可列出、创建、停用/启用、调整管理员与重置密码；不能停用/降级自己。管理员在 `/api/v1/stats`、`/metrics` 看到全局汇总，普通用户只看到自己的数据。`POST /api/v1/admin/gc` 仅管理员可调用。
- **API key 兼容**：开启用户体系后 `AW_API_KEY` 仍可作为自动化/CLI 的备用凭据，但请求绑定到 `AW_AUTH_API_KEY_USER`（默认 `default` 用户）而不是匿名；该用户被停用或不存在时 key 返回 401。`default` 用户不可用密码登录（迁移生成的密码占位符）。
- **数据归属与隔离**：任务（含事件、审批、产物目录、报告与执行步骤导出）与自定义 Agent 定义/版本记录所属用户（`tasks.owner_id`、`agent_definitions.owner_id`，迁移前数据归属 `default`）；长期记忆按用户命名空间隔离（非 default 用户使用 `user:<id>` 前缀，并与自定义 Agent `agent:<namespace>` 组合为 `user:<id>:agent:<ns>`；`default` 用户沿用旧命名空间以兼容历史记忆）。内置四个 Agent 预设对所有用户只读可见，自定义 Agent 默认私有。越权访问统一返回 404。审批 `operator` 在开启用户体系后记录真实用户名。
- **迁移**：`workbench.db` schema v7 新增 `users`、`sessions` 表与上述 `owner_id` 列；启动时自动迁移，可重复执行；旧库历史任务/Agent 自动归属 `default`。
- **回退**：迁移只在启动时向前执行，没有向下迁移。库升级到 v7 后换回旧版本（只支持到 v6），服务启动即报错 `database schema version 7 is newer than supported version 6` 并拒绝启动；回退旧版本需同时恢复升级前备份的 `workbench.db`（含 WAL/SHM）。升级前先按第 6 节冷备。
- **当前边界**：仍是单实例 + SQLite（内存态任务表 + 单写者，不支持多副本）；没有找回密码、邮箱验证或自助改密（管理员可重置密码）；没有租户级配额/计费；前端会话令牌存于浏览器 localStorage；SSE 通过 fetch 携带 `Authorization: Bearer`。关闭用户体系后回到单用户共享模式。


## 5. 部署

- 开发机双进程：uvicorn + vite dev（代理 /api）。
- 单镜像（HYG-03）：`docker build -t agent-workbench .`。镜像构建包含前端构建、Python 依赖安装、
  Chromium 及其系统依赖安装（构建期需要联网下载约 300MB 浏览器文件；若基础镜像缺少 `libatomic1` 会先安装）。
  构建期安装的工具固定版本（`pip==26.3.1`、`setuptools==84.2.1`、`uv==0.13.17`）；`uv export` 从 `uv.lock`
  导出带哈希的依赖清单，`pip install --require-hashes` 在安装时校验每个包的哈希（前端 `npm ci` 同样校验
  `package-lock.json` 的完整性哈希）。基础镜像按 digest 固定，依赖更新由 Dependabot 覆盖 pip / npm /
  GitHub Actions / Dockerfile / Compose。
  镜像内 `AW_API_HOST=0.0.0.0` 与 uvicorn CMD 一致，因此**必须提供 `AW_API_KEY` 或开启 `AW_AUTH_ENABLED=true`**（见 C-G-001）；两者都没有会拒绝启动。开启用户体系时请同时配置 `AW_AUTH_ADMIN_USERNAME/AW_AUTH_ADMIN_PASSWORD` 以便首次登录管理。
  uvicorn 统一以 `--no-proxy-headers` 启动（镜像 CMD、`agent-workbench serve` 与 `scripts/start-dev.ps1` 均已内置）：
  uvicorn 默认会信任来自 127.0.0.1 的 `X-Forwarded-For` 并改写客户端地址，从而绕过应用自身的 `AW_TRUSTED_PROXIES` 策略；
  关闭后代理头只由鉴权后的限流中间件按配置解析。
  同时对外绑定默认拒绝「无 LLM key 启动」：必须提供 `AW_LLM_API_KEY` + `AW_LLM_BASE_URL`，
  或在明确接受离线脚本响应时显式设置 `AW_ALLOW_MOCK=true`。
- Compose（推荐，完整启动步骤）：
  1. 如需通过镜像站拉取沙箱镜像（无法直连 Docker Hub 时），在仓库根目录执行 `cp ops/.env.example ops/.env`，
     在 `ops/.env` 中设置 `AW_SANDBOX_REGISTRY_MIRROR=https://…`。`ops/.env` 是 Compose 的项目级环境文件
     （项目目录为 `ops`，Compose 会自动加载，无需导出到 shell），已被 `.gitignore` 忽略、不会提交；
     该变量只注入 `sandbox-daemon`，**不会传给 `app` 应用进程**。不要把它写进 `ops/env/local.env`
     ——那是应用配置，本地 `agent-workbench serve` 会因未知 `AW_*` 配置项拒绝启动。
  2. 执行 `AW_API_KEY=<密钥> docker compose -f ops/docker-compose.yml up -d`（如果从其他目录调用或使用自定义
     环境文件，可显式加 `--env-file ops/.env`）。
  3. 等待 `sandbox-image` 预下载成功、`app` 启动并就绪：`docker compose -f ops/docker-compose.yml ps`，
     访问 `/readyz` 返回 200 后使用。若镜像拉取失败，`sandbox-image` 以非零退出，`app` 不会启动；
     检查 `docker compose -f ops/docker-compose.yml logs sandbox-image`，补好 `ops/.env` 中的镜像源后重试。
  4. 停止：`docker compose -f ops/docker-compose.yml down`（保留数据卷；不要加 `-v`，除非确认要清空数据）。
- **沙箱镜像默认预下载**：`sandbox-image` 服务不再使用可选 profile，`docker compose up` 默认会先启动它，
  通过内部 `tcp://sandbox-daemon:2375` 拉取 `${AW_SANDBOX_IMAGE:-python:3.12-slim}`；`app` 通过
  `depends_on: sandbox-image: condition: service_completed_successfully` 等待拉取成功后再启动。
  拉取失败时该容器以非零退出，`app` 不会在缺失镜像的 daemon 上启动。启动前可用
  `AW_API_KEY=dummy docker compose -f ops/docker-compose.yml config -q` 校验编排与环境文件。
- **真实浏览器默认开启**：compose 中 `AW_BROWSER_MODE` 默认为 `playwright`、`AW_BROWSER_HEADLESS` 默认为 `true`，
  使用镜像内置 Chromium；本地直接运行（不经 compose）默认仍为 `fake`，可用 `AW_BROWSER_MODE=playwright` 切换。
- **编排与网络**：`sandbox-daemon`（rootless dind，仅内部 `aw-sandbox` 网络可达，不发布端口），
  app 保持非 root 且不挂载宿主机 Docker socket；沙箱代码/产物经 put_archive/get_archive 传输。
  `AW_SANDBOX_IMAGE` 同时约束 app 与预热/预下载服务；生产建议固定 digest。
  rootless daemon 不继承宿主机 Docker 的 registry mirror；如部署网络需要镜像站，请写入 `ops/.env`
  （见上方步骤与 `ops/.env.example`）或通过 shell/`--env-file` 提供 Compose 专用
  `AW_SANDBOX_REGISTRY_MIRROR=https://…/`。它不是应用 `Settings` 字段，只传给 `sandbox-daemon`，
  不应写入 `ops/env/local.env` 等应用 env 文件；默认不配置任何第三方镜像站。
- **应用镜像标签**：`image: ghcr.io/bowen-stack/agentworkbench:${AW_IMAGE_TAG:-0.1.2}` 与 `pyproject.toml` 版本保持一致。
- **资源与日志上限**：

  | 服务 | mem_limit | cpus | pids_limit | 日志轮转 |
  |---|---|---|---|---|
  | `app` | 1g | 1.0 | 512 | json-file，10m × 3 |
  | `sandbox-daemon` | 3g | 2.0 | 2048 | json-file，10m × 3 |
  | `sandbox-image` | 512m | 1.0 | 256 | json-file，5m × 2 |

  单个代码沙箱容器另有 `AW_SANDBOX_MEM_LIMIT=512m`、0.5 CPU、pids 128 的硬上限。
  调整并发（`AW_MAX_CONCURRENT_TASKS`）或沙箱内存时，需保证 `daemon` 限额大于并发沙箱内存之和加 daemon 自身开销。
- 常用命令收纳于 Makefile（install/dev/test/lint/format/typecheck/coverage/e2e/size/build/image/eval/probes）；
  Node 版本见 `.nvmrc`。
- 校验编排文件（不启动服务）：`AW_API_KEY=dummy docker compose -f ops/docker-compose.yml config -q`
  （会同时加载可选的 `ops/.env`，但不会启动容器）。

## 6. 备份与恢复

当前是单实例 + SQLite 架构，数据都在 `artifacts/`（compose 中挂载到命名卷 `aw-artifacts`，默认卷名形如
`ops_aw-artifacts`，以 `docker volume ls` 为准）与磁盘产物目录中，包含：

- `workbench.db`（任务、事件、审批；WAL 模式，运行时伴随 `-wal` / `-shm`。长期记忆在独立的 `longterm_memory.db`，同样使用 WAL）；
- `checkpoints.db`（任务 checkpoint）；
- `longterm_memory.db`（长期记忆条目，与 `workbench.db` 同目录）；
- `llm_replay.jsonl`（若启用 `AW_LLM_MODE=record` 的录制回放文件）；
- `{task_id}/trace.jsonl`（及轮转备份 `trace.jsonl.1`）、`{task_id}/research/`、`{task_id}/report/` 等任务产物与报告版本。

**SQLite 一致性**：`workbench.db`、`checkpoints.db`、`longterm_memory.db` 均为 WAL 模式，冷备时必须把
`.db`、`.db-wal`、`.db-shm` 作为一组一起备份；不要在数据库写入过程中只复制 `.db` 主文件。
**产物目录**：`{task_id}/` 目录与数据库行分开存储，备份/恢复必须把 SQLite 文件与任务产物目录一起处理，
只恢复数据库会缺少报告与产物文件。

**建议的冷备份（一致性好）**：先停止 `app`，再打包数据卷，最后启动。SQLite 的 WAL 文件必须与主库一起快照，
不要只复制 `.db` 文件而漏掉 `-wal`。

```bash
# 1) 停止应用（避免写入中快照；daemon 可保留）
docker compose -f ops/docker-compose.yml stop app
# 2) 备份数据卷内容（卷名以 docker volume ls 输出为准）
docker run --rm -v ops_aw-artifacts:/data:ro -v "$PWD/backup:/backup" alpine \
  sh -c 'tar czf /backup/aw-artifacts-$(date +%Y%m%d-%H%M%S).tgz -C /data .'
# 3) 恢复启动
docker compose -f ops/docker-compose.yml start app
```

**恢复**：

```bash
docker compose -f ops/docker-compose.yml stop app
docker run --rm -v ops_aw-artifacts:/data -v "$PWD/backup:/backup" alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/aw-artifacts-YYYYMMDD-HHMMSS.tgz -C /data'
docker compose -f ops/docker-compose.yml start app
# 检查 /readyz 与任务列表；已验证的备份应先在隔离实例恢复演练
```

说明：

- `sandbox-daemon` 的数据卷只缓存沙箱镜像，丢失后重新执行 `sandbox-image` 预下载即可，不需要备份；
- 删除单个终态/中断/待启动任务会同时清理任务/事件/审批/checkpoint 行、`{task_id}/` 产物目录、关联长期记忆与内存状态；
- 周期 gc 按 `AW_RETENTION_DAYS`（默认 30 天）删除超期终态任务的数据库记录与产物目录，并清理无任务记录的孤儿产物目录、
  过期长期记忆与超过 `AW_REPLAY_RETENTION_DAYS` 的回放记录；因此**只恢复数据库会缺少产物**，需要整卷一起备份/恢复；
- 恢复后先检查 `/readyz` 与任务/记忆列表；建议定期在隔离实例演练一次完整恢复（停止 → 替换卷内容 → 启动 → 校验任务报告与 `trace.jsonl`）；
- 目前没有内置在线热备命令，也没有导出/导入 API；备份由运维在应用停止窗口执行。

## 7. 日志保留

- `app` 与 `sandbox-daemon` 的容器日志使用 `json-file` 驱动，单文件上限 10MB、最多 3 个（约 30MB/服务）；
  `sandbox-image` 为 5MB × 2。超过后 Docker 自动轮转，避免日志无限写满磁盘。
- 应用使用 structlog 写结构化日志到容器 stdout/stderr；启动日志只打印数据目录名与运行模式，不打印 API key。
  所有结构化日志与标准库 logging 都经过统一敏感字段过滤（凭据键名整体掩码、字符串里的密钥形态掩码），
  异常只记录类型与脱敏后的摘要（不输出完整堆栈）；每个 HTTP 请求日志带 `request_id`（同时写入响应头 `X-Request-ID`）。
- MCP stdio 子进程的 stdout 是第三方数据：解码失败时只记录行长度，不记录内容。
- 本地 `scripts/start-dev.ps1` 启动的进程日志与 pid 写入仓库 `logs/`（已 gitignore），不自动轮转，长期开发使用请手动清理。
- 事件/轨迹不是日志：`{task_id}/trace.jsonl` 与事件表是审计数据。单个 `trace.jsonl` 超过 `AW_TRACE_MAX_BYTES`
  （默认 10MB，0=关闭）后轮转为 `trace.jsonl.1`（只保留 1 个备份），避免单文件无限增长；超期任务由
  `AW_RETENTION_DAYS` 周期 gc 清理，可在宿主机监控 `artifacts` 卷用量。
- 录制回放文件（`AW_LLM_REPLAY_FILE`）记录带 `ts` 时间戳，由周期 gc 按 `AW_REPLAY_RETENTION_DAYS`（默认 30 天）
  清理超期记录；没有 `ts` 的旧记录保留不动。没有 `ts` 的历史 fixture 需要人工归档。
- OpenTelemetry 追踪可通过 `AW_OTEL_ENABLED` / `AW_OTEL_ENDPOINT` 导出，采样率由 `AW_OTEL_SAMPLE_RATIO`（0~1）
  控制；进程关闭时先 `force_flush` 再 `shutdown`，尽量发出批量导出器中未发送的 span。具体保留期由外部追踪后端决定。

### 7.1 数据保留速查

| 数据 | 清理/保留策略 | 配置/入口 |
|---|---|---|
| 任务行、事件行、checkpoint、任务产物目录 | 终态任务超期由周期 gc 删除；删除单个任务时立即清理 | `AW_RETENTION_DAYS`、`DELETE /api/v1/tasks/{id}`、`POST /api/v1/admin/gc` |
| `trace.jsonl` | 超过大小上限轮转为 `trace.jsonl.1`；随任务保留期删除 | `AW_TRACE_MAX_BYTES`、`AW_RETENTION_DAYS` |
| 长期记忆 | 容量上限淘汰最旧、TTL 过期不参与检索、周期 gc 物理清理；仅评审通过/Agent 结论写入；按默认或 Agent 命名空间逐条删除、清空；命名空间白名单校验（仅允许定义中启用的合法标签，拒绝 `agent:` 等内部前缀） | `AW_MEMORY_MAX_ITEMS`、`AW_MEMORY_TTL_DAYS`、`GET/DELETE /api/v1/memories?namespace=`、`GET /api/v1/memories/namespaces`、前端「长期记忆」页面 |
| 录制回放文件 | 周期 gc 按记录 `ts` 清理超期条目 | `AW_REPLAY_RETENTION_DAYS` |
| 容器日志 | Docker `json-file` 10MB × 3 / 5MB × 2 自动轮转 | `ops/docker-compose.yml` |
| 追踪数据 | 由外部追踪后端按自身策略保留 | `AW_OTEL_*` |

## 8. 监控与告警

### 8.1 指标接口

- `GET /metrics` 输出 Prometheus 文本格式（配置 `AW_API_KEY` 或开启 `AW_AUTH_ENABLED` 时与 `/api/*` 一样需要认证：可用会话 `Authorization: Bearer`、`X-API-Key`，或在反向代理层放行内网抓取）。开启用户体系后普通用户只看到自己任务相关的指标，管理员看到全局指标；Prometheus 抓取建议使用绑定管理员（或专用）用户的 `AW_API_KEY` 或管理员令牌。
- 主要指标：
  - HTTP：`aw_http_requests_total{method,path,status}`、`aw_http_request_errors_total{status}`、
    `aw_http_error_ratio`、`aw_http_request_duration_seconds`（histogram，按秒分桶）；
  - 任务与队列：`aw_tasks`、`aw_tasks_by_status{status}`、`aw_tasks_queued`、
    `aw_task_queue_wait_seconds_sum/count/avg`；
  - 事件流与写入：`aw_sse_connections`（当前事件流连接数）、`aw_events`、`aw_event_write_failures`、
    `aw_event_write_failures_consecutive`、`aw_event_write_retries`、`aw_events_dropped`；
  - 审批与预算：`aw_approvals_pending`、`aw_approvals_timed_out_total`、`aw_budget_exceeded_total`；
  - 模型调用：`aw_llm_calls`、`aw_llm_tokens_total`、`aw_llm_input_tokens_total`、
    `aw_llm_output_tokens_total`、`aw_llm_estimated_cost`，以及按模型的
    `aw_llm_model_calls{model}`、`aw_llm_model_tokens_total{model}`、
    `aw_llm_model_duration_seconds_sum/count{model}`；
  - 进程：`aw_up`、`aw_process_memory_bytes`、`aw_process_uptime_seconds`。
- 估算费用：`AW_COST_INPUT_PER_1K_TOKENS` 与 `AW_COST_OUTPUT_PER_1K_TOKENS` 分别配置输入/输出 token 单价；
  任一大于 0 时按输入、输出 token 分项计费（供应商未返回拆分时按总量与输出单价保守估算）。未配置分项单价时
  回退到旧的 `AW_COST_PER_1K_TOKENS` 统一单价；全为 0 时费用恒为 0。`/api/v1/stats` 的 `cost_estimate`、
  `llm.by_model[*].cost_estimate` 与 `aw_llm_estimated_cost` 口径一致。

### 8.2 Prometheus 抓取与告警规则

仓库提供可直接加载的告警规则文件 `ops/alerts.yml`（`groups` + `rules` 标准格式），覆盖：

| 告警 | 触发条件（默认阈值，可调） |
|---|---|
| `AgentWorkbenchDown` | 抓取目标不可用或 `aw_up == 0` 持续 1 分钟 |
| `AgentWorkbenchHighServerErrorRate` / `HighClientErrorRate` | 5xx 比例 > 5%（5 分钟）/ 4xx 比例 > 50%（10 分钟） |
| `AgentWorkbenchTaskBacklog` | 排队任务 > 5 或待启动任务 > 20 持续 10 分钟 |
| `AgentWorkbenchApprovalTimeout` | 10 分钟内出现审批超时 |
| `AgentWorkbenchBudgetExceeded` / `AgentWorkbenchCostSpike` | 15 分钟内出现预算超限 / 估算费用超过阈值（默认 10，按实际单价调整） |
| `AgentWorkbenchEventWriteFailures` / `ConsecutiveWriteFailures` | 5 分钟内有事件写入失败 / 连续失败 > 10 |

抓取配置示例（密钥放到 `authorization` 或用 `x-api-key` header；不要把密钥写进仓库）：

```yaml
scrape_configs:
  - job_name: agentworkbench
    metrics_path: /metrics
    authorization:
      credentials_file: /etc/prometheus/aw-api-key
    static_configs:
      - targets: ["127.0.0.1:8000"]

rule_files:
  - /etc/prometheus/alerts.yml   # 复制仓库 ops/alerts.yml
```

规则中的指标名与 `/metrics` 实际导出一致（测试 `test_metrics_cover_http_queue_approvals_budget_models_and_process`
会校验）；阈值请结合真实流量调整，费用告警只有在配置了单价时才有意义。

### 8.3 追踪与日志关联

- 开启 `AW_OTEL_ENABLED=true` 后，LLM 与工具调用生成 span；`AW_OTEL_ENDPOINT` 配置 OTLP HTTP 导出，未配置时输出到控制台。
- `AW_OTEL_SAMPLE_RATIO`（0~1，默认 1.0）使用 `ParentBased(TraceIdRatioBased)` 采样；高流量环境可降低采样率。
- 应用关闭时按 `force_flush` → `shutdown` 顺序关闭 provider，减少未发送 span 丢失。
- 每个 HTTP 请求绑定 `request_id`（取请求头 `X-Request-ID` 或生成 UUID），响应头回写 `X-Request-ID`，同请求内的
  结构化日志都带该字段，便于把访问日志、错误日志与追踪关联起来。

## 9. 生产部署安全基线

| 项 | 要求 | 原因 / 配置 |
|---|---|---|
| 认证（强制） | 显式设置 `AW_API_KEY`，或开启 `AW_AUTH_ENABLED=true` 并配置初始管理员；对外部署建议同时设置 `AW_API_KEY` | 非回环绑定没有认证会拒绝启动；`AW_API_KEY` 是单密钥门禁，开启用户体系后提供按用户登录/隔离，但仍不应把未认证服务直接暴露到公网 |
| 关闭模拟模式 | `AW_ALLOW_MOCK=false`，配置真实 `AW_LLM_API_KEY` + `AW_LLM_BASE_URL` | 防止对外服务静默返回脚本化演示数据；模拟模式只用于本地回环或演示 |
| 真实浏览器 | `AW_BROWSER_MODE=playwright`（compose 默认），`AW_BROWSER_HEADLESS=true` | 生产默认真实抓取；镜像已安装 Chromium 与系统依赖 |
| 浏览器出网限制 | 配置 `AW_BROWSER_DOMAIN_ALLOWLIST`，保持 `AW_BROWSER_ALLOWED_PORTS=80,443` | 域白名单 + 端口白名单 + 固定出口代理；留空域白名单等于不限制域 |
| 沙箱模式与镜像 | `AW_SANDBOX_MODE=docker`，不要设置 `AW_ALLOW_INSECURE_SANDBOX=true`；`AW_SANDBOX_IMAGE` 固定 `@sha256:` digest | 代码执行必须隔离；compose 启动前默认预下载沙箱镜像，避免运行期拉取失败 |
| 审批 | `AW_APPROVAL_TIMEOUT_S=300`，`AW_APPROVAL_TIMEOUT_ACTION=fail` | 高风险动作 fail-closed |
| 网络暴露 | 宿主机仅发布到 `127.0.0.1:8000`，由反向代理终止 TLS 并转发；显式配置 `AW_EXTRA_TRUSTED_HOSTS`（如代理域名） | 应用自身不做 TLS；账号体系为可选开关（默认关闭）；`TrustedHostMiddleware` 默认只信任绑定地址/localhost/127.0.0.1 |
| 资源与日志 | 保持 compose 中的 mem/CPU/pids 上限与日志轮转 | 防止单实例被并发任务或大日志拖垮 |
| 数据备份 | 定期按第 6 节冷备 `aw-artifacts` 卷并演练恢复 | SQLite 单实例数据无内置副本 |
| 数据保留 | 设置 `AW_RETENTION_DAYS`、`AW_TRACE_MAX_BYTES`、`AW_REPLAY_RETENTION_DAYS`，按合规要求调整 | 周期 gc 清理超期终态任务/产物/记忆/回放记录；trace 按大小轮转 |
| 限流与代理 | 反向代理后按需设置 `AW_TRUSTED_PROXIES`（代理 IP/CIDR）；默认不信任 `X-Forwarded-For` | 先鉴权再限流；仅可信代理解析真实客户端地址 |
| 监控告警 | 抓取 `/metrics` 并加载 `ops/alerts.yml`；配置费用单价以启用费用告警 | 见第 8 节 |
| 单实例 | 只运行一个 `app` 副本 | 任务表/总线在进程内存中，SQLite 单写者；多副本会出现状态不一致（开启用户体系后仍是单实例 + SQLite，限流计数也在进程内） |

## 10. 排障

| 现象 | 原因与处置 |
|---|---|
| 填了 key 仍走 mock | 确认文件在 `ops/env/local.env` 或 `.env`（优先级 `.env` > `ops/env/local.env`，OS 环境变量最高），看启动日志模式声明；检查是否设置了 `AW_LLM_MODE=replay` |
| 启动报 extra_forbidden | env 文件里有未知 `AW_*` 变量（拼错或已删除的死配置） |
| 启动报 local sandbox refused | 真实 key + local 沙箱被拒；改 docker 或显式豁免（生产不应豁免） |
| 启动报 AW_API_KEY must be set | 绑定到非回环地址或 compose 设置了 `AW_API_HOST=0.0.0.0`，需提供 `AW_API_KEY`，或设置 `AW_AUTH_ENABLED=true` 启用用户体系 |
| 登录后立即 401 / 前端跳回登录页 | 会话已过期（`AW_AUTH_SESSION_TTL_S`）、已登出，或管理员停用了账户；重新登录；CLI 检查 `~/.agent-workbench/credentials.json` 或用 `--token` |
| 注册返回 403 | `AW_AUTH_ALLOW_REGISTRATION=false`（仅管理员可建号），或未开启 `AW_AUTH_ENABLED`（返回 404） |
| SSE 返回 400 | Last-Event-ID / after 非法（非整数或负数）；404/401 时前端停止重连并展示对应状态 |
| 任务一直 running（旧版本） | P0 前 REL-01 缺陷；现在任何异常都落终态，看 task.failed 的 error |
| 浏览器工具报 UrlBlockedError | URL 策略拦截：非 http/https、内网/保留地址、端口不在 `AW_BROWSER_ALLOWED_PORTS`、或不在 `AW_BROWSER_DOMAIN_ALLOWLIST`；见 SECURITY.md L2 |
| 浏览器启动失败（playwright 模式） | 确认 `AW_BROWSER_MODE=playwright` 时 Chromium 已安装：本地执行 `python -m playwright install --with-deps chromium`；镜像内 `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright` 已内置；以 `awb` 用户运行时需 `/ms-playwright` 可读 |
| 沙箱执行失败：镜像不存在或下载失败 | 观察 `docker compose -f ops/docker-compose.yml logs sandbox-image`（拉取命令的退出码与报错）：检查 `AW_SANDBOX_IMAGE` 拼写、registry 网络或 `ops/.env` 中的 `AW_SANDBOX_REGISTRY_MIRROR`（示例见 `ops/.env.example`；不要写进 `ops/env/local.env`）；重新执行 `docker compose -f ops/docker-compose.yml run --rm sandbox-image` 验证；必要时手动 `docker compose -f ops/docker-compose.yml up sandbox-image`。**后端按异常类型区分文案：`Docker sandbox image ... is not available` 表示镜像缺失或拉取失败，`Docker sandbox service is unavailable` 表示连不上沙箱服务** |
| 沙箱执行失败：沙箱服务不可用 | 检查 `docker compose ps sandbox-daemon` 是否 healthy、`docker compose logs sandbox-daemon` 是否有 rootlesskit/dockerd 报错；确认 app 容器内 `DOCKER_HOST=tcp://sandbox-daemon:2375` 可达且未手动停止 daemon。错误文案为 `Docker sandbox service is unavailable` 时属于本行情形 |
| CI docker 用例 ImageNotFound | runner 需预拉 `python:3.12-slim`（ci.yml 已含 pull 步骤） |
| 报告页提示「报告尚未生成」 | 任务未完成或报告未定稿（后端返回 404）；等待任务完成或在任务详情页续跑 |
| 页面提示「模拟模式」 | 后端运行在 MockProvider：配置真实 `AW_LLM_API_KEY`/`AW_LLM_BASE_URL` 并重启；这是预期提示，不是前端故障 |
| 端到端测试连到本机服务或失败 | `npm run test:e2e` 已改为独立端口（默认后端 18080、前端 15173）、临时数据目录、MockProvider 与假浏览器且 `reuseExistingServer=false`；可用 `AW_E2E_BACKEND_PORT` / `AW_E2E_FRONTEND_PORT` 避让端口冲突 |