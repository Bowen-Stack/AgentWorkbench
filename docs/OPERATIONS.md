# 运行与配置

> 逐项对照 `src/agent_workbench/config.py`（P0 修复后）。新增/修改环境变量必须同步本文第 4 节、
> PLAN.md 附录 A 与 `ops/env/local.env.example`。

## 1. 环境要求

- Python ≥3.12（本机验证 3.14；CI 矩阵 ubuntu/windows × Python 3.12/3.13）；Node ≥22.22.2（与锁定 jsdom/ESLint 的 engine 要求一致；本机验证 24）。
- 可选：Docker daemon（禁网沙箱）、Playwright Chromium（`playwright install chromium`，真实浏览器模式）。
- 缺少可选项时自动降级：无 daemon → docker 用例 skip（CI 有 daemon、预拉镜像且固定 digest）；
  本机无 chromium → 浏览器用例 skip（CI 安装 chromium，安全用例实际执行）。

## 2. 本地跑通

```bash
pip install -e ".[dev]"          # 含 browser/sandbox/otel extras；最小安装见下
playwright install chromium        # 仅 playwright 模式需要
# 最小安装：pip install -e . ；按需 pip install -e ".[browser]" / ".[sandbox]" / ".[otel]"
cp ops/env/local.env.example ops/env/local.env   # 填 key 后走真实模型；不填走 mock
agent-workbench serve              # 或 python -m uvicorn agent_workbench.api.main:create_app
cd frontend && npm ci && npm run dev
agent-workbench research "调研目标"  # thin client，自动探活/拉起 API
agent-workbench list               # 任务列表（含 interrupted，可 resume）
agent-workbench cancel <task_id>   # 取消运行中任务
agent-workbench approve <task_id> [--reject] [--approval-id ID]  # 人工签字（FUNC-13）
python -m agent_workbench.eval                 # 离线评测；--nightly 需真实 key
python docs/audit/probes.py        # 体检探针复跑
python ops/stress_check.py         # P2 压力门禁：内存回落 + stats P95
```

启动日志会声明运行模式：`llm mode: real model`（带模型名与 base_url，**绝不打印 key**）
或 `llm mode: mock (offline…)`；local 沙箱模式另有醒目降级警告。

## 3. 配置链路（P0 FUNC-06/REL-05）

- 加载顺序：OS 环境变量 > `ops/env/local.env` > `.env`（pydantic-settings，`AW_` 前缀）。
- **空值视为未设置**（示例文件里的 `AW_LLM_MODEL=` 不会把模型名变成空串）。
- **未知 `AW_*` 变量拒绝启动**（extra=forbid）；拼错变量名会立刻报错而不是静默忽略。
- 字段约束启动即校验：concurrency≥1、max_steps≥1、budget_tokens>0、端口 1–65535 等。
- 配置了 `AW_LLM_API_KEY` 则 `AW_LLM_BASE_URL` 必须非空；key 以 SecretStr 存储，日志/repr 不泄露。
- 真实 key + `AW_SANDBOX_MODE=local` → 启动拒绝，除非 `AW_ALLOW_INSECURE_SANDBOX=true`。
- CLI `--env-file <path>` 覆盖 env 文件（经 `AW_ENV_FILE` 传递给自动拉起的 uvicorn 子进程）。

## 4. 环境变量全表（与 `src/agent_workbench/config.py` 的 `Settings` 一一对应）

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
| AW_TOOL_PROTOCOL | native | native\|json | 工具调用双通道 |
| AW_MAX_STEPS | 20 | ≥1 | 单 runner 步数上限 |
| AW_RESEARCH_MAX_STEPS | 40 | ≥1 | 研究模式共享步数上限 |
| AW_BUDGET_TOKENS | 200000 | >0 | token 预算 |
| AW_BUDGET_RESERVATION_TOKENS | 1000 | ≥1 | 在途模型调用 token 预占估计（不超过剩余预算，结算多退少补） |
| AW_CONCURRENCY | 2 | ≥1 | 子任务并发上限 |
| AW_MAX_CONCURRENT_TASKS | 4 | ≥1 | 全局同时运行的任务上限，超出在信号量上排队 |
| AW_RATE_LIMIT_PER_MINUTE | 120 | ≥1 | 任务创建/启动/恢复的单 IP 每分钟上限，超出 429 + Retry-After |
| AW_APPROVAL_TIMEOUT_S | 300 | ≥0 | 0=立即超时（fail-closed） |
| AW_APPROVAL_TIMEOUT_ACTION | fail | fail\|reject | reject=超时跳过该次调用继续任务 |
| AW_REVIEW_MAX_ROUNDS | 2 | ≥1 | 评审轮数 |
| AW_REPLAN_MAX_ROUNDS | 0 | 0–3 | 规划失败→受限重规划次数上限；0=关闭。评审未通过时带评审意见重规划，已完成子任务 id 语义锁定，轮次进 checkpoint |
| AW_TOOL_RESULT_MAX_CHARS | 8000 | >0 | 单条工具结果进入上下文的字符预算 |
| AW_CONTEXT_MAX_CHARS | 60000 | >1000 | 滚动上下文压缩阈值：历史总字符超限时保首尾、摘要中间 |
| AW_BROWSER_MODE | fake | fake\|playwright | 浏览器实现 |
| AW_BROWSER_HEADLESS | true | bool | 无头 |
| AW_BROWSER_MAX_CONTENT_CHARS | 20000 | >0 | 抓取正文截断 |
| AW_BROWSER_DOMAIN_ALLOWLIST | "" | 逗号分隔域 | 空=不限；子域后缀匹配 |
| AW_BROWSER_ALLOWED_PORTS | 80,443 | 逗号分隔端口 | 浏览器出网端口白名单；默认只放行标准 Web 端口，端口校验先于 DNS |
| AW_SANDBOX_MODE | docker | docker\|local | local 无隔离（见 SECURITY） |
| AW_SANDBOX_IMAGE | python:3.12-slim | | 沙箱镜像；生产建议 @sha256 digest |
| AW_SANDBOX_MEM_LIMIT | 512m | | docker 内存上限 |
| AW_SANDBOX_TIMEOUT_S | 120 | ≥1 | 沙箱超时 |
| AW_ALLOW_INSECURE_SANDBOX | false | bool | 显式豁免真实 key+local 拒绝 |
| AW_MCP_SERVERS | "" | JSON 数组 | MCP server 列表（stdio `command` 或 http `url`） |
| AW_SKILLS_DIR | "" | 路径 | Skill 目录（空=不加载） |
| AW_ARTIFACTS_DIR | artifacts | 路径 | 产物根；相对路径相对仓库根解析为绝对路径 |
| AW_CHECKPOINT_DB | artifacts/checkpoints.db | 路径 | checkpoint 数据库 |
| AW_STATE_DB | artifacts/workbench.db | 路径 | 任务/事件持久化库（WAL + schema 版本） |
| AW_HISTORY_LIMIT | 500 | ≥1 | 总线每任务内存历史窗口 |
| AW_HISTORY_MAX_TASKS | 512 | ≥1 | 总线保留事件窗口的任务数上限（超出按 LRU 驱逐，回放走 EventStore） |
| AW_SSE_QUEUE_SIZE | 256 | ≥1 | SSE 订阅队列上限，溢出丢最旧 |
| AW_RETENTION_DAYS | 30 | ≥1 | 终态任务与产物保留天数（gc 清理） |
| AW_MEMORY_MAX_ITEMS | 500 | ≥1 | 长期记忆单命名空间条数上限，超出淘汰最旧 |
| AW_MEMORY_TTL_DAYS | 90 | ≥1 | 长期记忆条目存活天数，过期不参与检索 |
| AW_COST_PER_1K_TOKENS | 0.0 | ≥0 | 成本估算单价（0=不估算） |
| AW_API_HOST | 127.0.0.1 | | 绑定地址；非回环必须配 AW_API_KEY |
| AW_API_PORT | 8000 | 1–65535 | |
| AW_API_KEY | None | SecretStr | 配置后 /api/* 需 X-API-Key 或 Bearer；非回环绑定必填 |
| AW_EXTRA_TRUSTED_HOSTS | "" | 逗号分隔 Host | 额外 TrustedHost 白名单；测试基建注入 test/testserver，生产默认不含 |
| AW_LOG_LEVEL | INFO | | 日志级别 |
| AW_OTEL_ENABLED | false | bool | OTel 追踪开关 |
| AW_OTEL_ENDPOINT | None | URL | OTLP HTTP 导出端点 |
| AW_ENV_FILE | — | 路径（meta） | CLI --env-file 内部使用，非 Settings 字段 |

已删除的死配置：`AW_BROWSER_ALLOW_CLICK`、`AW_LLMFUSE_ENABLED`（P0 FUNC-06）；`AW_TRACE_RETENTION_DAYS`（C-H-004：从未接入生产清理，误设会在 extra=forbid 下报错提醒清理）。

## 5. 部署

- 开发机双进程：uvicorn + vite dev（代理 /api）。
- 单镜像（HYG-03）：`docker build -t agent-workbench .`。镜像内 `AW_API_HOST=0.0.0.0`
  与 uvicorn CMD 一致，因此**必须提供 `AW_API_KEY`**（见 C-G-001）；不设置会拒绝启动。
  同时对外绑定默认拒绝「无 LLM key 启动」：必须提供 `AW_LLM_API_KEY` + `AW_LLM_BASE_URL`，
  或在明确接受离线脚本响应时显式设置 `AW_ALLOW_MOCK=true`。
- Compose（推荐）：`docker compose -f ops/docker-compose.yml up -d`。编排包含
  `sandbox-daemon`（rootless dind，仅内部 `aw-sandbox` 网络可达，不发布端口），
  app 保持非 root 且不挂载宿主机 Docker socket；沙箱代码/产物经 put_archive/get_archive
  传输。`AW_SANDBOX_IMAGE` 同时约束 app 与预热服务；生产建议固定 digest。
  rootless daemon 不继承宿主机 Docker 的 registry mirror；如部署网络需要镜像站，可在
  `docker compose up` 时显式设置 Compose 专用 `AW_SANDBOX_REGISTRY_MIRROR=https://…/`。
  它不是应用 `Settings` 字段，不应写入应用 env 文件；默认不配置任何第三方镜像站。
- 常用命令收纳于 Makefile（install/dev/test/lint/format/typecheck/coverage/e2e/size/build/image/eval/probes）；
  Node 版本见 `.nvmrc`。

## 6. 排障

| 现象 | 原因与处置 |
|---|---|
| 填了 key 仍走 mock | P0 前 env 文件不加载；现在确认文件在 `ops/env/local.env` 或 `.env`，看启动日志模式声明 |
| 启动报 extra_forbidden | env 文件里有未知 `AW_*` 变量（拼错或已删除的死配置） |
| 启动报 local sandbox refused | 真实 key + local 沙箱被拒；改 docker 或显式豁免 |
| SSE 返回 400 | Last-Event-ID / after 非法（非整数或负数） |
| 任务一直 running（旧版本） | P0 前 REL-01 缺陷；现在任何异常都落终态，看 task.failed 的 error |
| CI docker 用例 ImageNotFound | runner 需预拉 `python:3.12-slim`（ci.yml 已含 pull 步骤） |
| 浏览器工具报 UrlBlockedError | URL 策略拦截：非 http/https、内网/保留地址、或不在白名单；见 SECURITY.md L2 |