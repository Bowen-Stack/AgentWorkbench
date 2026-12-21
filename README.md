# AgentWorkbench · 多 Agent 研究与评测平台

纯 Python 后端（FastAPI）+ React 18 前端。自研 Agent 编排循环，内置多 Agent（Supervisor / Researcher / Coder / Reviewer）角色协作完成「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」的端到端任务；支持**用户自定义 Agent**（预设复制、提示词/模型/工具/记忆/预算配置、草稿与不可变已发布版本、回滚、导入导出、对话式试运行，以及多 Agent 研究模式的工作角色替换），并提供离线评测门禁与同条件对照评测。

> **产品定位**：AgentWorkbench 是一个**多 Agent 研究与评测平台**，**单实例部署 + SQLite**。默认是**单用户模式**（`AW_AUTH_ENABLED=false`，不开启登录，行为与旧版一致，API 认证仅是可选的单 API key）；设置 `AW_AUTH_ENABLED=true` 可开启**用户注册/登录与数据隔离**：除登录/注册/配置查询外的 `/api/*` 与 `/metrics` 都需要登录会话或绑定用户的 API key，任务、事件流、审批、导出、自定义 Agent 定义/版本与长期记忆按用户归属隔离，内置四个 Agent 预设对所有用户只读可见，管理员可管理用户并查看全局统计与指标。开启用户体系后仍为单实例部署，不提供找回密码、邮箱验证、多副本或租户级计费；开启方式与影响见下文「用户体系（可选）」。

[![ci](https://github.com/Bowen-Stack/AgentWorkbench/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Bowen-Stack/AgentWorkbench/actions/workflows/ci.yml)
[![codeql](https://github.com/Bowen-Stack/AgentWorkbench/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/Bowen-Stack/AgentWorkbench/actions/workflows/codeql.yml)
[![license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)

## 界面截图

以下截图取自本机正在运行的实例（默认单用户模式，`AW_AUTH_ENABLED=false`）。该实例中仅有一条已取消的研究任务，且没有长期记忆与自定义 Agent；截图如实反映当前界面状态，未为截图创建任务或调用模型。

![任务总览](docs/images/home.png)
*任务总览（`/`）：运行模式读数、遥测指标、任务列表与新建任务入口。*

![任务详情](docs/images/task-detail.png)
*任务详情（`/task/:id`）：多 Agent 行进图、各 Agent 状态、中文事件流、成本与步数面板（示例为已取消任务）。*

![Agent 管理](docs/images/agents.png)
*Agent 管理（`/agents`）：四个只读内置预设（可复制、基于此新建或导出 JSON）与自定义 Agent 列表。*

![长期记忆](docs/images/memories.png)
*长期记忆（`/memories`）：默认命名空间的空状态；有数据时可按 Agent 切换命名空间、逐条删除或清空。*

## 问题

让 Agent 自主完成一次真实调研，难点不在多调几次模型，而在：工具输出可能藏着提示注入、高风险动作要有人签字、任务中途崩了不能重跑已完成步骤、离线也要能确定性复现整条链路。

## 做法

- **自研编排循环**：Supervisor 规划（契约校验 + 回喂重试）→ 按依赖拓扑派发 Researcher / Coder 子任务 → 汇总 → Reviewer 引用回访评审 → 定稿；任何未预期异常都落到终态，不留永久 running 的任务。
- **工具与边界**：网页/工具输出、上游结果、评审意见、修订草稿、引用、长期记忆与上下文压缩摘要等外部及中间内容统一包进 `<untrusted_source>` 再进模型上下文（Supervisor 下发的子任务描述按内部任务指令处理，其工具调用仍受白名单/审批/沙箱/出网检测约束）；六层防御覆盖输入清洗、工具白名单、高风险审批（fail-closed）、浏览器只读策略与 Docker 禁网沙箱。对外出站工具参数只做**密钥形态与高熵字符串**的启发式检测（如 `sk-` 密钥、Bearer token、大块高熵 base64、长裸 hex）；**不提供个人信息（PII）识别或掩码**。
- **可恢复与可回放**：SQLite WAL checkpoint 持久化，真进程硬杀后可 `resume` 不重跑已完成子任务；record/replay 确定性回放；离线冒烟评测作为回归门禁。
- **运行治理**：先鉴权再限流（未认证请求不消耗任务限流配额；默认按 TCP 对端地址计数，开启用户体系后按用户计数；`AW_TRUSTED_PROXIES` 配置可信代理后才解析 `X-Forwarded-For`）、全局并发上限（默认 4，超出的任务排队）、token 预算调用前按「输入消息 + 最大输出」估算并先判后记（预计超限不发起模型调用，实际用量返回后结算，超预算不落账；自定义 Agent 的任务上限与工作角色上限实际取部署预算与定义预算的较小值）、按输入/输出 token 分别配置单价估算费用；长期记忆每个命名空间默认 500 条上限与 90 天 TTL：部署默认命名空间由研究模式 Supervisor 在评审通过后写入任务结论，自定义 Agent 启用记忆后可写入 `default` 或独立的 `agent:<namespace>` 命名空间（单 Agent 完成摘要、工作角色子任务摘要与评审意见），开启用户体系后同时按用户隔离；「长期记忆」页面可按 Agent 切换命名空间查看、逐条删除与清空。
- **自定义 Agent**：新增「Agent 管理」页面与 `/api/v1/agents` 接口。内置四个只读预设（`preset-supervisor` / `preset-researcher` / `preset-coder` / `preset-reviewer`），可复制、导入/导出 JSON、从空白创建；定义包含系统提示词、模型提供方/模型名/温度/最大输出 token、工具白名单、长期记忆开关与命名空间、最大步数与 token 预算；草稿每次保存生成新版本，已发布版本不可修改，回滚以历史内容创建新版本。任务创建时可选择已发布版本（单 Agent 模式）或按调研/编码/评审角色替换（研究模式，Supervisor 不变），任务行保存版本快照。平台安全规则（不可信内容隔离、工具权限、高风险审批、出网检测、地址策略与沙箱）始终由平台在用户提示词之外追加并由确定性机制执行，用户提示词不能移除；试运行通过独立流式接口验证草稿或已发布版本，不落任务/事件/记忆，试运行中的高风险工具会在页面上给出批准/拒绝按钮，经独立审批接口 `POST /api/v1/agents/{id}/dry-run/{run_id}/approve` 继续执行（审批会话仅存于内存，超时按跳过处理）。模型密钥只来自部署配置，模型提供方可选 `deployment`（沿用部署）或与部署一致的 `openai` / `anthropic` / `ollama`。
- **界面反馈**：任务创建后自动开始；模拟模型、录制回放、假浏览器、本地沙箱降级或真实浏览器/沙箱不可用时页面顶部持续提示；任务详情展示中文事件说明、失败/预算原因、待审批提示与倒计时，长任务事件窗口裁剪时保留流式输出片段，并显示所用 Agent 名称与版本快照；报告页支持复制/下载 Markdown、下载轨迹、导出可审计执行步骤，并展示任务目标、质量结论、评审意见、引用列表与 Agent 名称/版本；另提供「Agent 管理」「长期记忆」页面，开启用户体系后提供登录/注册页与管理员可见的「用户管理」页。
- **可观测与运维**：`/metrics` 提供 HTTP 请求量/延迟直方图/按状态码错误率、当前 SSE 连接数、排队任务数与平均等待、各状态任务数、待审批与审批超时、预算超限、按模型调用次数/token/耗时、进程内存与运行时间、事件写入失败等指标；`ops/alerts.yml` 为可直接加载的 Prometheus 告警规则；结构化日志与标准库日志统一过滤敏感字段、异常只记类型与脱敏摘要、请求日志带 `request_id`；追踪可配采样率且关闭时刷新未发送 span。

## 数字（2026-12-21 本机实测，部分历史测量与机器信息见 [docs/perf.md](docs/perf.md)）

| 指标 | 数值 | 口径 |
|---|---|---|
| 后端测试 / 覆盖率 | 680 passed, 2 skipped；覆盖率 90.34%（core 98.88% / security 96.18%） | `pytest --cov=agent_workbench`（离线，约 3 分钟），门槛 85%（core/security ≥95%）；ruff / format / mypy strict / import-linter 通过 |
| 前端单元测试 | 210 passed（19 个文件） | `cd frontend && npm test`（Vitest + Testing Library） |
| 前端端到端 / 无障碍 | 16 passed | `npm run test:e2e`（独立端口与临时数据目录、MockProvider、假浏览器，axe WCAG AA 扫描 0 serious/critical；含登录/注册/管理员用户管理流程、Agent 管理页、自定义 Agent 创建/发布/试运行/任务流程与移动端任务详情无横向溢出） |
| 离线冒烟评测 | 5/5 任务通过，quality=passed，引用 1/1–2/2，tokens 450–670 | `python -m agent_workbench.eval`（MockProvider，只证明链路通，不代表模型效果；wall 时间随机器负载波动） |
| 同条件对照（本机复测） | 12 任务单轮：两臂 `task_success` 均 12/12，引用回访 100%（native 36/36、json 31/31）；tokens 183161 vs 194587，steps 58 vs 70 | `--compare`，DashScope qwen-plus；单轮不具统计显著性，方法见 [docs/EVAL.md](docs/EVAL.md) |
| 跨任务验证（仓库记录） | 24 任务 × 2 轮 × 2 臂 = 96 次，任务级置换检验 | 2026-12-15 记录，本机未重跑；见 [docs/EVAL.md](docs/EVAL.md) |

版本 0.2.1 · Python ≥ 3.12 · 本地未配置 LLM 时，回环地址（`127.0.0.1` / `localhost` / `::1`）自动使用 MockProvider，对外绑定地址需显式 `AW_ALLOW_MOCK=true`（见 [docs/OPERATIONS.md](docs/OPERATIONS.md)），**离线即可跑通全链路**。生产编排默认要求真实模型与真实浏览器（见下文部署）。

> **这个项目不是什么**：不是生产级多 Agent 平台，也不是多租户 SaaS；没有实现个人信息（PII）掩码，没有找回密码/邮箱验证，也不支持多副本水平扩展。它是 **单实例部署的多 Agent 循环、工具治理与评测实验平台**：内存态任务表 + SQLite 存储；默认单用户模式，开启 `AW_AUTH_ENABLED=true` 后可在同一实例内按用户隔离数据（自定义 Agent 默认私有，内置预设只读共享）。
> 断点续跑覆盖**真进程硬杀**场景：规划后 / 首个子任务后 / 评审中 kill 进程，新进程 `resume` 不重跑已完成子任务
> （`backend/tests/test_crash_recovery_process.py`）。历史体检项与路线见 [docs/AUDIT.md](docs/AUDIT.md)、[docs/ROADMAP.md](docs/ROADMAP.md)。

## 定位

对外表述收敛为三件事：**结论可回溯**（引用 + append-only 轨迹 + 评审记录）、
**高风险动作有人签字**（fail-closed 审批，载荷键名 + 值级秘密脱敏）、**运行可确定性回放**（record/replay + 离线冒烟门禁）。

与 [AgentFlow](https://github.com/Bowen-Stack/AgentFlow)（Vue + Java 控制面 + 自研事件溯源引擎）和
[DocQA](https://github.com/Bowen-Stack/DocQA)（Vue + Java + LangGraph）相比，本项目的差异化在于：

| 维度 | AgentFlow | DocQA | **AgentWorkbench** |
|---|---|---|---|
| 前端 | Vue 3 | Vue 3 | **React 18 + TypeScript** |
| 后端控制面 | Java Spring Boot | Java Spring Boot | **纯 Python（FastAPI）** |
| 编排 | DAG 工作流（无自主循环） | LangGraph 单 Agent | **自研编排循环，多 Agent 监督式协作 + 子任务依赖图 + 版本化自定义 Agent（预设/草稿/发布/回滚/试运行）** |
| 真实世界操作 | 无 | 无 | **Playwright 只读浏览器 + Docker 禁网沙箱** |
| 安全 | 租户隔离 + 提示注入围栏 | 租户隔离 + 提示注入围栏 | **不可信输入的六层纵深防御 + 注入回归用例；可选用户体系与按用户数据隔离（默认单用户模式）** |
| 可回放 | — | — | **record/replay 确定性回放 + 离线冒烟门禁；对照评测见 docs/EVAL.md** |

## 架构

```mermaid
flowchart LR
    CLI[CLI · Typer + Rich<br/>thin client] -->|HTTP + SSE| API[FastAPI · 唯一业务进程]
    WEB[React 执行看板] -->|HTTP + SSE| API
    API --> ORCH[编排核心<br/>StateMachine + MessageBus + ToolRegistry + RunContext]
    ORCH --> SUP[Supervisor 监督者]
    SUP --> RES[Researcher 浏览器 Agent<br/>只读白名单 + URL 策略]
    SUP --> COD[Coder 代码 Agent<br/>Docker 沙箱]
    SUP --> REV[Reviewer 评审者<br/>引用回访校验]
    RES --> PW[Playwright]
    COD --> SANDBOX[Docker 沙箱<br/>每任务独立容器]
    ORCH --> LLM[OpenAI 兼容 Provider<br/>或 MockProvider]
    ORCH --> CKPT[(SQLite WAL checkpoint)]
    ORCH --> TRACE[trace.jsonl<br/>append-only 事件轨迹]
```

单实例模型：编排核心只活在单个 FastAPI 进程内，CLI 与看板都是它的客户端——同一任务、同屏实时。数据（任务、事件、审批、长期记忆）存于本地 SQLite 与 `artifacts/` 目录，不支持多副本共享状态。分层依赖由 import-linter 契约强制（CI 必需检查）。详细设计见 [docs/PLAN.md](docs/PLAN.md) 与
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 两种工作流

| 命令 | 模式 | 流程 |
|---|---|---|
| `agent-workbench run "目标"` | 单 Agent 循环 | LLM → 工具调用（白名单 + 高风险审批）→ 写回，直到给出最终回答 |
| `agent-workbench research "目标"` | 多 Agent 监督式 | 规划（契约校验 + 回喂重试）→ 按依赖拓扑派发 → 逐个写回结果 → 汇总 → 评审循环 → 定稿 |

终止条件：最终回答 / 预算耗尽 / 最大步数 / 审批超时（默认 fail-closed，可配置跳过）/ 取消。
**任何未预期异常都会落到终态**，不会留下永久 running 的任务。

## 技术栈

- **后端**：Python ≥ 3.12 + asyncio · FastAPI · Pydantic v2 · OpenAI 兼容 / Anthropic / Ollama Provider · Playwright · Docker（docker-py）·
  aiosqlite · structlog · OpenTelemetry（可选 OTLP）· Typer + Rich（CLI）
- **前端**：React 18 + TypeScript（strict）· Vite 8 · Tailwind CSS · TanStack Query · Zustand · Recharts ·
  react-markdown · framer-motion · 自托管 Overpass / Overpass Mono（`@fontsource`）
- **测试**：pytest + pytest-asyncio + pytest-cov · respx 模拟 OpenAI 端点 · MockProvider 脚本化响应 ·
  record/replay 确定性回放 · 注入回归用例 · mypy --strict（全量源码）· import-linter ·
  前端 Vitest + Testing Library + Playwright e2e + axe 无障碍扫描 · ESLint + Prettier

## 快速开始

### 后端

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows Git Bash；PowerShell 用 .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium          # 仅 AW_BROWSER_MODE=playwright 时需要（本地默认 fake）
```

配置 LLM（可选）：复制 `ops/env/local.env.example` 为 `ops/env/local.env` 填写即可（自动加载），
或直接设置环境变量：

```bash
export AW_LLM_API_KEY="sk-..."               # PowerShell：$env:AW_LLM_API_KEY = "sk-..."
export AW_LLM_BASE_URL="https://api.openai.com/v1"
export AW_LLM_MODEL="gpt-4o-mini"
```

启动日志会声明运行模式（real model / mock），**不会打印 key**。未设置 key 时，回环地址默认走 MockProvider，
且启动横幅以 **WARN** 级别醒目声明「脚本化 MockProvider（离线演示，非真实模型输出）」；前端也会在页面顶部显示持续的模拟模式提示条，并在报告页显示同样提示。离线开箱即跑是产品承诺，
但评测/验收口径必须意识到默认输出不是模型效果；非回环绑定必须显式设 `AW_ALLOW_MOCK=true`，否则启动即拒绝。

```bash
agent-workbench run "列出 artifacts 目录"                          # 单 Agent，离线可跑
agent-workbench research "调研 2026 年 LLM Agent 框架的技术趋势"     # 多 Agent，离线可跑
agent-workbench serve                                             # 只启动 API（默认 127.0.0.1:8000）
```

### 前端

```bash
cd frontend
npm ci
npm run dev          # http://localhost:5173 ，/api 代理到 127.0.0.1:8000
```

### 一键启动（Windows PowerShell）

依赖装好后，用 `scripts/start-dev.ps1` 一条命令同时拉起后端 + 前端（无需手动开两个终端）：

```powershell
cd AgentWorkbench
.\scripts\start-dev.ps1              # 本地模式：后端 :8000 + 前端 :5173
.\scripts\start-dev.ps1 -Containers  # 全容器模式：单镜像 docker（前端由后端托管，仅 :8000）
.\scripts\stop-dev.ps1               # 停止（-Containers 连容器一起停）
```

- **本地模式**：源码直跑，改代码即时热更新，默认假浏览器（`AW_BROWSER_MODE=fake`），适合日常开发调试。
- **容器模式**：构建产物单容器交付，模拟生产部署，不依赖本机 Python / Node；compose 默认真实浏览器。
- LLM 密钥自动派生：未设 `AW_LLM_API_KEY` 时，脚本会按 `DASHSCOPE_API_KEY` → `DEEPSEEK_API_KEY` 顺序从环境变量派生，两者都没有则走 MockProvider 离线兜底（`-Containers` 模式脚本会显式注入 `AW_ALLOW_MOCK=true`）。
- 日志与 pid 写入 `logs/`（已 gitignore）。

### 单镜像部署

```bash
docker build -t agent-workbench .
# 镜像内 uvicorn 绑定 0.0.0.0，必须显式提供 AW_API_KEY 或开启用户体系（AW_AUTH_ENABLED=true），否则启动即拒绝；
# 镜像已内置 Chromium 运行所需的系统依赖与浏览器（构建期需要联网下载）；
# 裸 docker run 没有沙箱 daemon 连接，sandbox.run_python 会失败（见下）
docker run -e AW_API_KEY=... -p 127.0.0.1:8000:8000 agent-workbench
# 推荐：docker compose（含 rootless 沙箱 daemon 与沙箱镜像预下载；需提供 AW_API_KEY，或开启 AW_AUTH_ENABLED=true 并配置初始管理员）
# 需要镜像站时先 cp ops/.env.example ops/.env 并填写 AW_SANDBOX_REGISTRY_MIRROR
# （ops/.env 仅 Compose 读取且已被 Git 忽略，不会传给 app 进程，也不要写进 ops/env/local.env）
AW_API_KEY=... docker compose -f ops/docker-compose.yml up -d
# 开启用户体系：AW_AUTH_ENABLED=true AW_AUTH_ADMIN_USERNAME=admin AW_AUTH_ADMIN_PASSWORD=... docker compose -f ops/docker-compose.yml up -d
```

Compose 默认行为（详见 [docs/OPERATIONS.md](docs/OPERATIONS.md)）：

- 先把沙箱镜像预下载到内部沙箱 daemon（`sandbox-image` 服务默认执行，成功后 `app` 才启动，不再需要 `--profile warmup`）；无法直连 Docker Hub 时在 `ops/.env`（示例 `ops/.env.example`）设置 `AW_SANDBOX_REGISTRY_MIRROR`，启动与校验步骤见 `docs/OPERATIONS.md` 第 5 节；
- `AW_BROWSER_MODE` 默认为 `playwright`（真实浏览器），本地开发直接跑源码时仍为 `fake`；
- 应用镜像默认标签与 `pyproject.toml` 版本一致（`0.2.1`，可用 `AW_IMAGE_TAG` 覆盖）；
- 所有服务设置了内存 / CPU / pids 上限与 `json-file` 日志轮转。

### Docker 沙箱

`sandbox.run_python` 默认使用 Docker（禁网 / 只读 rootfs / 非 root / cap_drop ALL / 内存 CPU pids 上限 / 超时 kill）。
Compose 部署内置 `sandbox-daemon`（rootless dind，仅内部网络可达；app 非 root、不挂宿主机 socket），
代码与产物经 Docker archive 传输，不依赖宿主机 bind 路径。`sandbox-image` 默认在 `app` 启动前拉取与实际执行相同的 `AW_SANDBOX_IMAGE`。
若镜像拉取失败，`sandbox-image` 容器会以非零退出阻止应用启动；运行期沙箱失败时，后端按异常区分
`Docker sandbox service is unavailable`（daemon/API 不可用）与 `Docker sandbox image ... is not available`
（镜像缺失或拉取失败），排障步骤见 [docs/OPERATIONS.md](docs/OPERATIONS.md) 第 10 节。

裸 `docker run` 没有配置 `DOCKER_HOST`/沙箱 daemon 时，沙箱工具会明确失败而不是静默降级。
无 Docker 的环境可设 `AW_SANDBOX_MODE=local` 降级——**该模式没有任何隔离**；配置真实 LLM key 时启动即拒绝，
除非显式 `AW_ALLOW_INSECURE_SANDBOX=true`（见 [docs/SECURITY.md](docs/SECURITY.md)）。

## 配置

全部配置使用 `AW_` 前缀的环境变量，完整参考见 [docs/OPERATIONS.md](docs/OPERATIONS.md) 与 `ops/env/local.env.example`。最常用的几项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AW_LLM_API_KEY` | 空 | 为空且为回环地址时走 MockProvider；对外绑定需同时设 `AW_ALLOW_MOCK=true` |
| `AW_LLM_PROVIDER` | `openai` | `openai` / `anthropic` / `ollama`；`anthropic` 未设 base URL 时使用官方默认端点 |
| `AW_LLM_BASE_URL` / `AW_LLM_MODEL` | 空 / `gpt-4o-mini` | 模型端点与模型名（OpenAI 兼容、Anthropic Messages 或 Ollama） |
| `AW_LLM_TEMPERATURE` / `AW_LLM_MAX_TOKENS` | 空 / 空 | 自定义 Agent 覆盖的默认温度（0–2）与最大输出 token（16–32768）；留空不显式下发 |
| `AW_ALLOW_MOCK` | 空（按绑定地址判定） | 显式允许无 key 时走 MockProvider；`false` 则无 key 启动即拒绝 |
| `AW_MAX_STEPS` / `AW_BUDGET_TOKENS` | `20` / `200000` | 单任务步数与 token 预算 |
| `AW_MAX_CONCURRENT_TASKS` | `4` | 全局同时运行的任务上限，超出的排队（排队中的任务对外状态显示为 running，实际等待并发槽位后才开始执行） |
| `AW_RATE_LIMIT_PER_MINUTE` | `120` | 任务写接口（创建 / 启动 / 恢复）与 Agent 试运行（dry-run）每分钟请求上限；单用户模式按 TCP 对端地址计数，开启用户体系后按用户计数，超限返回 429 + `Retry-After` |
| `AW_TRUSTED_PROXIES` | 空 | 可信反向代理 IP/CIDR（逗号分隔）；默认空=不信任代理头，按 TCP 对端计数 |
| `AW_COST_INPUT_PER_1K_TOKENS` / `AW_COST_OUTPUT_PER_1K_TOKENS` | `0` / `0` | 输入/输出 token 每 1k 单价，任一 >0 时启用分项费用估算 |
| `AW_TRACE_MAX_BYTES` / `AW_REPLAY_RETENTION_DAYS` | `10485760` / `30` | `trace.jsonl` 轮转大小上限 / 录制回放文件保留天数 |
| `AW_MEMORY_MAX_ITEMS` / `AW_MEMORY_TTL_DAYS` | `500` / `90` | 每个长期记忆命名空间（默认命名空间与自定义 Agent 独立命名空间）的条数上限与过期天数；开启用户体系后按用户隔离。另有 `GET /api/v1/memories/namespaces`、`GET/DELETE /api/v1/memories` 与前端「长期记忆」页面管理 |
| `AW_APPROVAL_TIMEOUT_S` / `AW_APPROVAL_TIMEOUT_ACTION` | `300` / `fail` | 审批超时；fail=任务失败，reject=跳过该次调用 |
| `AW_API_KEY` | 空 | 配置后 `/api/*` 与 `/metrics` 需携带（`X-API-Key` 或 `Authorization: Bearer`）；未开启用户体系时非回环绑定必填；单密钥；开启用户体系后绑定到 `AW_AUTH_API_KEY_USER` 指定用户（默认 `default`） |
| `AW_AUTH_ENABLED` | `false` | 用户体系与数据隔离总开关；关闭时保持单用户模式，行为与旧版一致 |
| `AW_AUTH_ALLOW_REGISTRATION` | `true` | 开启用户体系后是否开放自助注册；关闭后仅管理员可创建用户 |
| `AW_AUTH_SESSION_TTL_S` | `604800` | 会话令牌有效期（秒，≥60，默认 7 天） |
| `AW_AUTH_RATE_LIMIT_PER_MINUTE` | `10` | 注册/登录接口单 IP 每分钟请求上限 |
| `AW_AUTH_PASSWORD_MIN_LENGTH` | `8` | 密码最小长度（6–128） |
| `AW_AUTH_ADMIN_USERNAME` / `AW_AUTH_ADMIN_PASSWORD` | 空 / 空 | 初始管理员凭据，必须成对配置；启动时创建或确保为管理员（不改写已有密码） |
| `AW_AUTH_API_KEY_USER` | `default` | 开启用户体系后 `AW_API_KEY` 绑定的用户名（该用户默认非管理员） |
| `AW_BROWSER_MODE` | 本地 `fake`；compose `playwright` | `fake`（fixture）/ `playwright`（真实抓取，需 Chromium） |
| `AW_BROWSER_DOMAIN_ALLOWLIST` | 空 | 浏览器域白名单，逗号分隔，空 = 不限 |
| `AW_SANDBOX_MODE` | `docker` | `docker` / `local`（降级，无隔离） |
| `AW_SANDBOX_IMAGE` | `python:3.12-slim` | 沙箱镜像；生产建议固定 `@sha256:` digest，compose 启动前默认预下载 |

环境变量加载顺序：OS 环境变量 > `.env` > `ops/env/local.env`（同一变量以优先级高者为准）；空值视为未设置。

### 用户体系（可选，默认关闭）

默认 `AW_AUTH_ENABLED=false`：不显示登录页，接口行为与旧版一致，所有数据归属内置 `default` 用户，API 认证仅是可选的单 `AW_API_KEY`。设置 `AW_AUTH_ENABLED=true` 后：

- 除 `/api/v1/auth/config`、`/api/v1/auth/register`、`/api/v1/auth/login` 外，`/api/*` 与 `/metrics` 都需要有效会话令牌（`Authorization: Bearer`）或已配置 `AW_API_KEY` 时绑定到 `AW_AUTH_API_KEY_USER` 指定用户的 API key；前端未登录会跳转到登录页，并提供注册（若开放）与退出登录。
- 建议首次启动时同时设置 `AW_AUTH_ADMIN_USERNAME` / `AW_AUTH_ADMIN_PASSWORD` 创建初始管理员；`AW_AUTH_ALLOW_REGISTRATION=false` 可关闭自助注册，改由管理员在「用户管理」页或 `POST /api/v1/admin/users` 建号、停用/启用与调整管理员（重置密码可在「用户管理」页面点击「重置密码」完成，也支持经 `PATCH /api/v1/admin/users/{id}` 的 `password` 字段调用）。普通用户没有管理员权限，也看不到全局统计/指标；管理员可查看全局统计与指标、调用 `/api/v1/admin/gc`。
- 任务、事件流、审批、导出、自定义 Agent 定义/版本与长期记忆按用户归属隔离；内置四个预设对所有用户只读可见；自定义 Agent 默认仅创建者可读写。历史数据在迁移到 schema v7 时归入 `default` 用户。
- 密码以标准库 `hashlib.scrypt` 加盐慢哈希存储，会话令牌在数据库中只保存 SHA-256 摘要，登出或管理员停用后立即失效；注册/登录限流按客户端地址计数（`AW_AUTH_RATE_LIMIT_PER_MINUTE`）。
- CLI 提供 `agent-workbench login [--register]`、`logout`、`whoami`；会话令牌默认保存在 `~/.agent-workbench/credentials.json`（权限 0600），也可通过 `AW_TOKEN` 环境变量或全局 `--token` 传入。
- 开启后仍是单实例 + SQLite（schema v7，不再能被旧版本打开），不提供找回密码、邮箱验证、自助改密、多副本或租户级计费；会话令牌保存在浏览器 localStorage。

## 测试与质量检查

```bash
make lint          # ruff check + format --check + 前端 lint/format
make typecheck     # mypy --strict + 前端 tsc
make test          # pytest + 前端 Vitest
make coverage      # 覆盖率门禁：整体 ≥85，core/security ≥95，适配层 ≥80
make e2e           # Playwright 冒烟与无障碍：创建任务 → 自动开始 → 事件 → 报告；审批提示条；手机导航
python -m agent_workbench.eval                 # 离线冒烟门禁：5 个 fixture 任务，只证明链路通
python -m agent_workbench.eval --nightly       # 真模型冒烟门禁（需 AW_LLM_API_KEY）
# 真实任务对照 / 跨任务统计验证 / LangGraph 对照见 docs/EVAL.md（--compare / --cross-task / --langgraph-compare）
```

当前基线（2026-12-21 本机实测）：后端 **680 通过 / 2 跳过**（Docker/浏览器用例缺少本机可选依赖时跳过，CI 中实际执行），覆盖率 90.34%（core 98.88% / security 96.18%）；
前端 **210 个单元/组件测试**（19 个文件）+ **16 个 e2e 与无障碍用例**（含登录/注册/管理员用户管理、Agent 管理、自定义 Agent 创建/发布/试运行、移动端任务详情无横向溢出）。CI 矩阵 ubuntu/windows × Python 3.12/3.13，覆盖率门禁（整体 ≥85%、core/security ≥95%）
由 `make coverage` 与 CI 执行。端到端测试使用独立端口（默认后端 18080、前端 15173；用户体系用例另起后端 18081、前端 15174）与临时数据目录，强制 MockProvider 与假浏览器，不复用本机已有服务。

## 安全模型（摘要）

针对「不可信输入」的六层纵深防御，详见 [docs/SECURITY.md](docs/SECURITY.md)：

| 层 | 机制 | 位置 |
|---|---|---|
| L1 | `bs4 + lxml` HTML 解析净化 + `<untrusted_source>` 数据框架（外部内容与受其影响的中间产出；子任务描述按内部指令） | `src/agent_workbench/security/sanitize.py`、`src/agent_workbench/agents/context.py` |
| L2 | 浏览器只读白名单 + URL 策略（协议/DNS/端口）+ 仅本机监听的固定出口代理（PinnedEgressProxy，逐请求含重定向与子资源） | `src/agent_workbench/security/url_policy.py`、`src/agent_workbench/tools/browser/` |
| L3 | 高风险动作人工审批，超时 fail-closed，载荷带脱敏参数；待审批项落库，重启后可恢复 | `src/agent_workbench/core/approval.py`、`src/agent_workbench/security/redact.py` |
| L4 | 工具参数出网/外泄启发式检测（仅密钥形态与高熵字符串，**无 PII 掩码**） | `src/agent_workbench/security/egress.py` |
| L5 | 角色-工具白名单；自定义 Agent 只下发定义内显式选择的工具（`custom_accessible=true`），未选工具/越权调用先于执行被拒；平台安全规则追加在用户提示词之后 | `src/agent_workbench/core/registry.py`、`src/agent_workbench/agents/custom.py` |
| L6 | 每任务独立代码沙箱，task_id 由执行上下文注入 | `src/agent_workbench/tools/sandbox/runner.py` |

**诚实的边界**：单实例 + SQLite 部署；默认单用户模式（API 认证为可选单 API key），开启 `AW_AUTH_ENABLED=true` 后按用户隔离任务/审批/自定义 Agent/长期记忆，但**仍是单实例**（内存态任务表与进程内限流，不支持多副本），没有找回密码、邮箱验证或自助改密（管理员可经 `PATCH /api/v1/admin/users/{id}` 重置密码）；前端会话令牌存于 localStorage。开启用户体系后所有受保护接口都要求会话令牌或绑定用户的 API key，`default` 迁移用户默认非管理员且不可用密码登录（仅可被 `AW_AUTH_API_KEY_USER` 绑定或由管理员管理）；自定义 Agent 内容明文存储（前端对疑似密钥给出建议性警告但不阻断保存），模型提供方必须与部署配置一致。日志与 MCP stdout 只记录脱敏内容/长度，异常只保留类型与脱敏摘要；`trace.jsonl` 有大小轮转，录制回放与长期记忆有保留期和清理入口。
artifact 读写限本任务目录，报告版本化不覆盖。出网检测是启发式，可能误报/漏报；它**只识别密钥形态和高熵字符串，不识别也不掩码邮箱、手机号、身份证号等个人信息**。其他已知缺口见
[docs/AUDIT.md](docs/AUDIT.md) 与 ROADMAP。

## 已知限制

- **自定义 Agent 的边界**：默认单用户模式下定义与版本共享；开启用户体系后自定义 Agent 默认私有、仅创建者可读写（内置预设只读共享），但仍没有细粒度角色权限；Supervisor 的规划与派发逻辑固定不可替换（只允许替换研究模式下的调研/编码/评审工作角色）；模型提供方只能选择部署已配置的 provider（密钥不进入定义）；系统提示词中的疑似密钥扫描是前端建议性警告，定义与快照以明文存入 SQLite；试运行仍会消耗模型 token，受任务写接口限流约束，且不写入任务/事件/长期记忆；试运行中的高风险工具审批只在内存临时会话中有效。
- **用户体系的边界**：默认单用户模式（任务、报告、长期记忆与自定义 Agent 对所有访问者共享，API key 只是单密钥门禁）；开启 `AW_AUTH_ENABLED=true` 后启用账号、会话与数据隔离，但仍是单实例 + SQLite，没有找回密码、邮箱验证、自助改密、多副本或租户级配额；注册/登录限流与任务限流计数都在进程内。开启用户体系后数据库 schema 升到 v7，旧版本（只支持到 v6）无法再打开该库，回退需恢复升级前备份。
- 浏览器为只读工具集，不支持点击等交互（P3 决策项）；`playwright` 模式需要 Chromium 与系统依赖（镜像已内置）。
- 离线 smoke 集仅 5 个手写 fixture 任务，只用于链路冒烟；nightly 真模型门禁仍使用 fixture 网页。
- 离线指标只代表链路回归，不代表模型泛化能力；对照评测结论的适用范围见 [docs/EVAL.md](docs/EVAL.md)。
- 待审批项已落库并在重启后恢复；审批 `operator` 由服务端认证面推导（开启用户体系后为真实用户名；单用户模式为 `api-key` / `local-user`），不是外部 IdP 的强身份审计；MCP stdio server 仍是受信任扩展代码。
- 出网检测是启发式（存在误报与漏报），不做 PII 掩码；沙箱运行期错误按异常区分为 daemon/API 不可用与镜像缺失或拉取失败，但底层异常文本会透传到工具结果，排障见 [docs/OPERATIONS.md](docs/OPERATIONS.md) 第 10 节。
- 引用回访有并发上限（Semaphore=5），但引用数极多时仍可能耗时较长。
- 备份与恢复需要运维侧按 [docs/OPERATIONS.md](docs/OPERATIONS.md) 第 6 节执行（停止应用后快照数据卷，SQLite 主库与 WAL/SHM 及产物目录一并处理并定期演练恢复）；日志保留由容器日志轮转、`trace.jsonl` 大小轮转、`AW_RETENTION_DAYS` / `AW_REPLAY_RETENTION_DAYS` / 长期记忆 TTL 共同约束，详见 [docs/OPERATIONS.md](docs/OPERATIONS.md) 第 7 节。
- 监控与告警：抓取 `/metrics` 并加载 `ops/alerts.yml`（服务不可用、错误率、任务堆积、审批超时、预算/费用异常、事件写入失败），说明见 [docs/OPERATIONS.md](docs/OPERATIONS.md) 第 8 节。

历史体检报告见 [docs/AUDIT.md](docs/AUDIT.md)（历史记录，已过时；当前口径以 [docs/SECURITY.md](docs/SECURITY.md) 与 [docs/OPERATIONS.md](docs/OPERATIONS.md) 为准）。

## 项目结构

```
AgentWorkbench/
├── src/agent_workbench/   # 发行名 agent-workbench，导入名 agent_workbench（src 布局）
│   ├── agents/            # 四角色、提示词、ContextProjector（不可信框架）、预设与自定义 Agent
│   ├── api/               # 薄路由 + TaskService/AgentService + 认证 + AppContainer
│   ├── cli/               # Typer thin client（serve/run/research/list/cancel/resume/gc/approve/login/logout/whoami）
│   ├── core/              # 协议模型、状态机、总线、注册表、RunContext、Scheduler、审批门
│   ├── eval/              # golden set / judge / 离线与 nightly 门禁
│   ├── llm/               # Provider 抽象、OpenAI 兼容、Anthropic、Ollama、Mock、replay、工厂
│   ├── memory/            # SQLite checkpoint + 任务仓库/事件存储 + 长期记忆 + 用户/会话
│   ├── observability/     # structlog、OTel（OTLP 可选）、LLM 指标
│   ├── security/          # URL 策略、出网检测、净化、脱敏与保留期
│   └── tools/             # builtin / browser / sandbox 工具
├── backend/tests/         # pytest 回归（含安全/持久化/压力门禁用例）
├── frontend/              # React 看板（Vite 8 + Tailwind）+ e2e
├── ops/                   # docker-compose、env 示例、覆盖率/压力门禁脚本、许可证生成脚本
├── docs/                  # 设计、架构、安全、API、运维、体检、路线图
├── .github/workflows/     # ci.yml、eval-nightly.yml、image.yml、codeql.yml、release.yml、sbom.yml
├── Dockerfile / Makefile / .nvmrc
└── pyproject.toml
```

运行时产物统一写入 `artifacts/`（路径由 `Settings.artifacts_dir` 配置，默认相对仓库根解析为绝对路径）：`{task_id}/trace.jsonl` 为 append-only 事件轨迹，
`{task_id}/research/` 为 Researcher 数据产物，`{task_id}/report/` 为版本化报告，`{task_id}/sandbox/` 为沙箱执行产物；`workbench.db`（任务/事件/审批/自定义 Agent 定义与版本/用户与会话）、`checkpoints.db` 与 `longterm_memory.db`（长期记忆）为 SQLite 数据库。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/INDEX.md](docs/INDEX.md) | 文档导航与阅读顺序 |
| [docs/PLAN.md](docs/PLAN.md) | 设计说明书（重建版） |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构详解：模块、数据流、ADR |
| [docs/SECURITY.md](docs/SECURITY.md) | 威胁模型、防御层次、已知缺口、生产部署安全基线 |
| [docs/EVAL.md](docs/EVAL.md) | 评测口径单一事实源：四档评测、禁止措辞、原始记录与限制 |
| [docs/API.md](docs/API.md) | HTTP / SSE 接口、事件目录、工具目录 |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | 配置参考、运行与部署、备份恢复、日志与数据保留、监控告警、资源限制、排障手册 |
| [docs/AUDIT.md](docs/AUDIT.md) | 历史深度体检报告（2026-11-26，已过时；以 SECURITY.md / OPERATIONS.md 为准） |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 通往高质量工程的路线图与质量门禁 |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | 贡献流程、编码规范、PR 检查单 |
| [CHANGELOG.md](CHANGELOG.md) | 阶段复检记录 |

## 路线图

M0–M3 原型已完成，当前处于 **P3 产品化**维护阶段；产品方向已确定为**多 Agent 研究与评测平台**（支持版本化自定义 Agent；默认单用户模式，可选开启用户体系与按用户数据隔离，保持单实例部署）。
历史 P0/P1/P2 各项的落地情况与仍未关闭的缺口以 [docs/ROADMAP.md](docs/ROADMAP.md) 与 [docs/AUDIT.md](docs/AUDIT.md) 为准，不笼统宣称“全部关闭”。

## 本地一键验证

```powershell
.venv\Scripts\python.exe -m pytest backend\tests -q --cov=agent_workbench --cov-report=json:coverage.json --cov-fail-under=85
.venv\Scripts\python.exe -m ruff check src backend\tests
.venv\Scripts\python.exe -m mypy --strict src\agent_workbench
```

当前实测（2026-12-21）：680 passed / 2 skipped，覆盖率 90.34%（core 98.88% / security 96.18%），ruff、format、mypy strict 与 import-linter 全绿；环境、未执行项与常见故障排查见 [VERIFY.md](VERIFY.md)。

## 许可证

MIT · Copyright (c) 2026 Bowen-Stack（见 [LICENSE](LICENSE)）；第三方依赖及许可证清单见 [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md)（由 `ops/gen-third-party-licenses.py` 生成，包含本地 Python 依赖与 `frontend/package-lock.json` 中的前端 npm 依赖，生成方式见该文件开头）。