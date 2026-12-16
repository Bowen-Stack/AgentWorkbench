# AgentWorkbench · 端到端多 Agent 研究工作台

> 纯 Python 后端 + React 前端。自研 Agent 编排循环，多 Agent（Supervisor / Researcher / Coder / Reviewer）
> 协作完成「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」的端到端任务。
>
> **这个项目不是什么**：不是生产级多 Agent 系统。它是 **Agent 循环与工具使用、同条件对照的实验平台**——
> 金标准集降级为冒烟、评测口径已改为双轴状态，Replay 边界与 LangGraph 取舍均有独立文档；
> 生产级部署、自主协商式协作不在本项目范围内。

版本 0.1.1 · Python ≥ 3.12 · 未配置 LLM 时自动使用 MockProvider，**离线即可跑通全链路**。

> **当前状态（2026-12-16 核对）**：核心链路（六层安全、持久化与断点续跑、离线冒烟评测）有自动化回归。
> 断点续跑（FUNC-04）覆盖**真进程硬杀**场景：规划后 / 首个子任务后 / 评审中 kill 进程，新进程
> `resume` 不重跑已完成子任务（`backend/tests/test_crash_recovery_process.py`）。
> 评测口径为双轴状态（execution / quality），方法与结果见 [docs/EVAL.md](docs/EVAL.md)；
> 历史体检项、未关闭缺口与路线见 [docs/AUDIT.md](docs/AUDIT.md)、[docs/ROADMAP.md](docs/ROADMAP.md)。
> 本文只陈述当前代码真实具备的能力，不宣称生产级可靠性。

## 定位

对外表述收敛为三件事：**结论可回溯**（引用 + append-only 轨迹 + 评审记录）、
**高风险动作有人签字**（fail-closed 审批，载荷键名 + 值级脱敏）、**运行可确定性回放**（record/replay + 离线冒烟门禁）。

与 [AgentFlow](https://github.com/Bowen-Stack/AgentFlow)（Vue + Java 控制面 + 自研事件溯源引擎）和
[DocQA](https://github.com/Bowen-Stack/DocQA)（Vue + Java + LangGraph）相比，本项目的差异化在于：

| 维度 | AgentFlow | DocQA | **AgentWorkbench** |
|---|---|---|---|
| 前端 | Vue 3 | Vue 3 | **React 18 + TypeScript** |
| 后端控制面 | Java Spring Boot | Java Spring Boot | **纯 Python（FastAPI）** |
| 编排 | DAG 工作流（无自主循环） | LangGraph 单 Agent | **自研编排循环，多 Agent 监督式协作 + 子任务依赖图** |
| 真实世界操作 | 无 | 无 | **Playwright 只读浏览器 + Docker 禁网沙箱** |
| 安全 | 租户隔离 + 提示注入围栏 | 租户隔离 + 提示注入围栏 | **不可信输入的六层纵深防御 + INJ-01~06 回归用例** |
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

单进程模型：编排核心只活在 FastAPI 进程内，CLI 与看板都是它的客户端——同一任务、同屏实时。
分层依赖由 import-linter 契约强制（CI 必需检查）。详细设计见 [docs/PLAN.md](docs/PLAN.md) 与
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 两种工作流

| 命令 | 模式 | 流程 |
|---|---|---|
| `agent-workbench run "目标"` | 单 Agent 循环 | LLM → 工具调用（白名单 + 高风险审批）→ 写回，直到给出最终回答 |
| `agent-workbench research "目标"` | 多 Agent 监督式 | 规划（契约校验 + 回喂重试）→ 按依赖拓扑派发 → 逐个写回结果 → 汇总 → 评审循环 → 定稿 |

终止条件：最终回答 / 预算耗尽 / 最大步数 / 审批超时（默认 fail-closed，可配置跳过）/ 取消。
**任何未预期异常都会落到终态**，不会留下永久 running 的任务。

## 技术栈

- **后端**：Python ≥ 3.12 + asyncio · FastAPI · Pydantic v2 · OpenAI 兼容 Provider · Playwright · Docker（docker-py）·
  aiosqlite · structlog · OpenTelemetry（可选 OTLP）· Typer + Rich（CLI）
- **前端**：React 18 + TypeScript（strict）· Vite 8 · Tailwind CSS · TanStack Query · Zustand · Recharts ·
  react-markdown · framer-motion · 自托管 Inter / JetBrains Mono
- **测试**：pytest + pytest-asyncio + pytest-cov · respx 模拟 OpenAI 端点 · MockProvider 脚本化响应 ·
  record/replay 确定性回放 · INJ-01~06 注入回归 · mypy --strict（core/llm）· import-linter ·
  前端 Vitest + Testing Library + Playwright e2e 冒烟 · ESLint + Prettier

## 快速开始

### 后端

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows Git Bash；PowerShell 用 .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium          # 仅 AW_BROWSER_MODE=playwright 时需要
```

配置 LLM（可选）：复制 `ops/env/local.env.example` 为 `ops/env/local.env` 填写即可（自动加载），
或直接设置环境变量：

```bash
export AW_LLM_API_KEY="sk-..."               # PowerShell：$env:AW_LLM_API_KEY = "sk-..."
export AW_LLM_BASE_URL="https://api.openai.com/v1"
export AW_LLM_MODEL="gpt-4o-mini"
```

启动日志会声明运行模式（real model / mock），**不会打印 key**。未设置 key 时自动走 MockProvider。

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

- **本地模式**：源码直跑，改代码即时热更新，适合日常开发调试。
- **容器模式**：构建产物单容器交付，模拟生产部署，不依赖本机 Python / Node。
- LLM 密钥自动派生：未设 `AW_LLM_API_KEY` 时，脚本会按 `DASHSCOPE_API_KEY` → `DEEPSEEK_API_KEY` 顺序从环境变量派生，两者都没有则走 MockProvider 离线兜底。
- 日志与 pid 写入 `logs/`（已 gitignore）。

### 单镜像部署

```bash
docker build -t agent-workbench .
# 镜像内 uvicorn 绑定 0.0.0.0，必须显式提供 AW_API_KEY（否则启动即拒绝）；
# 裸 docker run 没有沙箱 daemon 连接，sandbox.run_python 会失败（见下）
docker run -e AW_API_KEY=... -p 127.0.0.1:8000:8000 agent-workbench
# 推荐：docker compose（含 rootless 沙箱 daemon；需 AW_API_KEY）
AW_API_KEY=... docker compose -f ops/docker-compose.yml up -d
```

### Docker 沙箱

`sandbox.run_python` 默认使用 Docker（禁网 / 只读 rootfs / 非 root / cap_drop ALL / 内存 CPU pids 上限 / 超时 kill）。
Compose 部署内置 `sandbox-daemon`（rootless dind，仅内部网络可达；app 非 root、不挂宿主机 socket），
代码与产物经 Docker archive 传输，不依赖宿主机 bind 路径。可提前预热镜像（与实际执行共用 `AW_SANDBOX_IMAGE`）：

```bash
AW_API_KEY=... docker compose -f ops/docker-compose.yml --profile warmup up sandbox-image
```

裸 `docker run` 没有配置 `DOCKER_HOST`/沙箱 daemon 时，沙箱工具会明确失败而不是静默降级。
无 Docker 的环境可设 `AW_SANDBOX_MODE=local` 降级——**该模式没有任何隔离**；配置真实 LLM key 时启动即拒绝，
除非显式 `AW_ALLOW_INSECURE_SANDBOX=true`（见 [docs/SECURITY.md](docs/SECURITY.md)）。

## 配置

全部配置使用 `AW_` 前缀的环境变量，完整参考见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。最常用的几项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AW_LLM_API_KEY` | 空 | 为空则走 MockProvider |
| `AW_LLM_BASE_URL` / `AW_LLM_MODEL` | 空 / `gpt-4o-mini` | OpenAI 兼容端点 |
| `AW_MAX_STEPS` / `AW_BUDGET_TOKENS` | `20` / `200000` | 单任务步数与 token 预算 |
| `AW_APPROVAL_TIMEOUT_S` / `AW_APPROVAL_TIMEOUT_ACTION` | `300` / `fail` | 审批超时；fail=任务失败，reject=跳过该次调用 |
| `AW_API_KEY` | 空 | 配置后 /api/* 需携带；非回环绑定必填 |
| `AW_BROWSER_MODE` | `fake` | `fake`（fixture）/ `playwright`（真实抓取） |
| `AW_BROWSER_DOMAIN_ALLOWLIST` | 空 | 浏览器域白名单，逗号分隔，空 = 不限 |
| `AW_SANDBOX_MODE` | `docker` | `docker` / `local`（降级，无隔离） |

## 测试与质量检查

```bash
make lint          # ruff check + format --check + 前端 lint/format
make typecheck     # mypy --strict core/llm + 前端 tsc
make test          # pytest + 前端 Vitest
make coverage      # 覆盖率门禁：整体 ≥85，core/security ≥95，适配层 ≥80
make e2e           # Playwright 冒烟：创建任务 → 事件 → 报告
python -m agent_workbench.eval                 # 离线冒烟门禁：5 个 fixture 任务，只证明链路通
python -m agent_workbench.eval --nightly       # 真模型冒烟门禁（需 AW_LLM_API_KEY）
# 真实任务对照 / 跨任务统计验证 / LangGraph 对照见 docs/EVAL.md（--compare / --cross-task / --langgraph-compare）
```

当前基线（2026-12-16 本机实测）：后端 **447 通过 / 1 跳过**（Docker 用例无 daemon 时跳过，CI 中实际执行）；
前端 **91 单测** + 1 e2e 冒烟；CI 矩阵 ubuntu/windows × Python 3.12/3.13，覆盖率门禁（整体 ≥85%、core/security ≥95%）
由 `make coverage` 与 CI 执行。

## 安全模型（摘要）

针对「不可信输入」的六层纵深防御，详见 [docs/SECURITY.md](docs/SECURITY.md)：

| 层 | 机制 | 位置 |
|---|---|---|
| L1 | HTML 净化 + `<untrusted_source>` 数据框架（含 agent 间传递） | `src/agent_workbench/security/sanitize.py`、`src/agent_workbench/agents/context.py` |
| L2 | 浏览器只读白名单 + URL 策略（协议/DNS/逐请求含重定向） | `src/agent_workbench/security/url_policy.py`、`src/agent_workbench/tools/browser/` |
| L3 | 高风险动作人工审批，超时 fail-closed，载荷带脱敏参数 | `src/agent_workbench/core/approval.py` |
| L4 | 工具参数出网/外泄启发式检测 | `src/agent_workbench/security/egress.py` |
| L5 | 角色-工具白名单，越权调用先于执行被拒 | `src/agent_workbench/core/registry.py` |
| L6 | 每任务独立代码沙箱，task_id 由执行上下文注入 | `src/agent_workbench/tools/sandbox/runner.py` |

**诚实的边界**：单机单用户定位；API 认证为可选 API key（非回环绑定强制），无租户隔离。
artifact 读写限本任务目录，报告版本化不覆盖。剩余已知缺口（正则净化绕过、出网误报、轨迹保留期等）
见 [docs/AUDIT.md](docs/AUDIT.md) 与 ROADMAP 的 P2 排期。

## 已知限制

- 浏览器为只读工具集，不支持点击等交互（P3 决策项）。
- 离线 smoke 集仅 5 个手写 fixture 任务，只用于链路冒烟；nightly 真模型门禁仍使用 fixture 网页（TEST-05）。
- 离线指标只代表链路回归，不代表模型泛化能力；对照评测结论的适用范围见 [docs/EVAL.md](docs/EVAL.md)。
- 审批 pending 为单进程内存态，无多用户身份体系（`operator` 目前固定记为 `user`）；MCP stdio server 仍是受信任扩展代码。
- 引用回访有并发上限（Semaphore=5），但引用数极多时仍可能耗时较长。

完整清单与修复方案见 [docs/AUDIT.md](docs/AUDIT.md)。

## 项目结构

```
AgentWorkbench/
├── src/agent_workbench/   # 发行名 agent-workbench，导入名 agent_workbench（src 布局）
│   ├── agents/            # 四角色、提示词、ContextProjector（不可信框架）
│   ├── api/               # 薄路由 + TaskService + AppContainer
│   ├── cli/               # Typer thin client（run/research/list/cancel/approve）
│   ├── core/              # 协议模型、状态机、总线、注册表、RunContext、Scheduler、审批门
│   ├── eval/              # golden set / judge / 离线与 nightly 门禁
│   ├── llm/               # Provider 抽象、OpenAI 兼容、Mock、replay、工厂
│   ├── memory/            # SQLite checkpoint + 任务仓库/事件存储
│   ├── observability/     # structlog、OTel（OTLP 可选）、LLM 指标
│   ├── security/          # URL 策略、出网检测、净化、脱敏与保留期
│   └── tools/             # builtin / browser / sandbox 工具
├── backend/tests/         # pytest 回归（含安全/持久化/压力门禁用例）
├── frontend/              # React 看板（Vite 8 + Tailwind）+ e2e
├── ops/                   # docker-compose、env 示例、覆盖率/压力门禁脚本
├── docs/                  # 设计、架构、安全、API、运维、体检、路线图
├── .github/workflows/     # ci.yml、eval-nightly.yml、image.yml、codeql.yml
├── Dockerfile / Makefile / .nvmrc
└── pyproject.toml
```

运行时产物统一写入 `artifacts/`（路径由 `Settings.artifacts_dir` 配置，默认相对进程工作目录）：`{task_id}/trace.jsonl` 为 append-only 事件轨迹，
`{task_id}/research/` 为 Researcher 数据产物，`{task_id}/report/` 为版本化报告，`checkpoints.db` 为 SQLite checkpoint。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/INDEX.md](docs/INDEX.md) | 文档导航与阅读顺序 |
| [docs/PLAN.md](docs/PLAN.md) | 设计说明书（重建版；代码注释中 `§x.y` 的出处） |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构详解：模块、数据流、ADR |
| [docs/SECURITY.md](docs/SECURITY.md) | 威胁模型、防御层次、已知缺口、安全配置基线 |
| [docs/EVAL.md](docs/EVAL.md) | 评测口径单一事实源：四档评测、禁止措辞、原始记录与限制 |
| [docs/API.md](docs/API.md) | HTTP / SSE 接口、事件目录、工具目录 |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | 配置参考、运行与部署、排障手册 |
| [docs/AUDIT.md](docs/AUDIT.md) | 深度体检报告：85 项问题、证据与修复方案 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 通往高质量工程的路线图与质量门禁 |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | 贡献流程、编码规范、PR 检查单 |
| [CHANGELOG.md](CHANGELOG.md) | 阶段复检记录 |

## 路线图

M0–M3 原型已完成，当前处于 **P3 产品化**探索阶段；历史 P0/P1/P2 各项的落地情况与仍未关闭的缺口
以 [docs/ROADMAP.md](docs/ROADMAP.md) 与 [docs/AUDIT.md](docs/AUDIT.md) 为准，不笼统宣称“全部关闭”。

## 许可证

MIT · Copyright (c) 2026 袁博文（见 [LICENSE](LICENSE)）。