# AgentWorkbench · 端到端多 Agent 研究工作台

> 纯 Python 后端 + React 前端。自研 Agent 编排循环，多 Agent（Supervisor / Researcher / Coder / Reviewer）
> 协作完成「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」的端到端任务。

版本 0.1.0 · Python ≥ 3.12 · 未配置 LLM 时自动使用 MockProvider，**离线即可跑通全链路**。

> **当前状态（2026-11-26）**：M0–M3 原型已完成，处于「原型 → 工程化」的过渡阶段。项目刚完成一次深度体检，
> 结论是骨架质量不错，但距离高质量工程还有系统性差距。体检结论见 [docs/AUDIT.md](docs/AUDIT.md)，
> 修复路线见 [docs/ROADMAP.md](docs/ROADMAP.md)。本 README 只陈述当前代码真实具备的能力。

## 定位

与 [AgentFlow](https://github.com/ybw0405-study/AgentFlow)（Vue + Java 控制面 + 自研事件溯源引擎）和
[DocQA](https://github.com/ybw0405-study/DocQA)（Vue + Java + LangGraph）相比，本项目的差异化在于：

| 维度 | AgentFlow | DocQA | **AgentWorkbench** |
|---|---|---|---|
| 前端 | Vue 3 | Vue 3 | **React 18 + TypeScript** |
| 后端控制面 | Java Spring Boot | Java Spring Boot | **纯 Python（FastAPI）** |
| 编排 | DAG 工作流（无自主循环） | LangGraph 单 Agent | **自研编排循环，多 Agent 监督式协作** |
| 真实世界操作 | 无 | 无 | **Playwright 只读浏览器 + Docker 禁网沙箱** |
| 安全 | 租户隔离 + 提示注入围栏 | 租户隔离 + 提示注入围栏 | **不可信网页输入的六层纵深防御 + 注入回归用例** |
| 可回放 | — | — | **record/replay 确定性回放 + golden set 评测门禁** |

## 架构

```mermaid
flowchart LR
    CLI[CLI · Typer + Rich<br/>thin client] -->|HTTP + SSE| API[FastAPI · 唯一业务进程]
    WEB[React 执行看板] -->|HTTP + SSE| API
    API --> ORCH[编排核心<br/>StateMachine + MessageBus + ToolRegistry]
    ORCH --> SUP[Supervisor 监督者]
    SUP --> RES[Researcher 浏览器 Agent<br/>只读白名单]
    SUP --> COD[Coder 代码 Agent<br/>Docker 沙箱]
    SUP --> REV[Reviewer 评审者]
    RES --> PW[Playwright]
    COD --> SANDBOX[Docker 沙箱<br/>每任务独立容器]
    ORCH --> LLM[OpenAI 兼容 Provider<br/>或 MockProvider]
    ORCH --> CKPT[(SQLite WAL checkpoint)]
    ORCH --> TRACE[trace.jsonl<br/>append-only 事件轨迹]
```

单进程模型：编排核心只活在 FastAPI 进程内，CLI 与看板都是它的客户端——同一任务、同屏实时。
详细设计见 [docs/PLAN.md](docs/PLAN.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 两种工作流

| 命令 | 模式 | 流程 |
|---|---|---|
| `agent-workbench run "目标"` | 单 Agent 循环 | LLM → 工具调用（白名单 + 高风险审批）→ 写回，直到给出最终回答 |
| `agent-workbench research "目标"` | 多 Agent 监督式 | 规划 → 派发（Researcher / Coder）→ 汇总 → 评审循环 → 定稿 |

终止条件：最终回答 / 预算耗尽 / 最大步数 / 审批超时（fail-closed）/ 取消。

## 技术栈

- **后端**：Python ≥ 3.12 + asyncio · FastAPI · Pydantic v2 · OpenAI 兼容 Provider · Playwright · Docker（docker-py）·
  aiosqlite · structlog · OpenTelemetry（可选）· Typer + Rich（CLI）
- **前端**：React 18 + TypeScript（strict）· Vite · Tailwind CSS · TanStack Query · Zustand · Recharts · react-markdown · framer-motion
- **测试**：pytest + pytest-asyncio · MockProvider 脚本化响应 · record/replay 确定性回放 · 注入回归用例 INJ-01~04（离线）/ INJ-05（nightly 真模型）

## 快速开始

### 后端

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows Git Bash；PowerShell 用 .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium          # 仅 AW_BROWSER_MODE=playwright 时需要
```

配置 LLM（可选）。**注意：当前版本不会自动读取 `ops/env/*.env` 文件**，环境变量必须直接存在于进程中
（见 [体检 FUNC-06](docs/AUDIT.md#func-06--中配置链路断裂env-文件不加载--死配置项)）：

```bash
export AW_LLM_API_KEY="sk-..."               # PowerShell：$env:AW_LLM_API_KEY = "sk-..."
export AW_LLM_BASE_URL="https://api.openai.com/v1"
export AW_LLM_MODEL="gpt-4o-mini"
```

未设置 `AW_LLM_API_KEY` 时自动走 MockProvider，无需联网即可验证整条链路。

```bash
agent-workbench run "列出 artifacts 目录"                          # 单 Agent，离线可跑
agent-workbench research "调研 2026 年 LLM Agent 框架的技术趋势"     # 多 Agent，离线可跑
agent-workbench serve                                             # 只启动 API（默认 127.0.0.1:8000）
```

### 前端

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173 ，/api 代理到 127.0.0.1:8000
```

### Docker 沙箱（可选）

`sandbox.run_python` 默认使用 Docker（禁网 / 只读 rootfs / 内存与 CPU 上限 / 超时 kill）。可提前预热镜像：

```bash
docker compose -f ops/docker-compose.yml --profile warmup up sandbox-image
```

无 Docker 的环境可设 `AW_SANDBOX_MODE=local` 降级——**该模式没有任何隔离，LLM 生成的代码直接在本机执行，
仅限离线 mock 验证使用**（见 [体检 SEC-07](docs/AUDIT.md#sec-07--中local-沙箱模式缺少护栏)）。

## 配置

全部配置使用 `AW_` 前缀的环境变量，完整参考见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。最常用的几项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AW_LLM_API_KEY` | 空 | 为空则走 MockProvider |
| `AW_LLM_BASE_URL` / `AW_LLM_MODEL` | 空 / `gpt-4o-mini` | OpenAI 兼容端点 |
| `AW_MAX_STEPS` / `AW_BUDGET_TOKENS` | `20` / `200000` | 单任务步数与 token 预算 |
| `AW_APPROVAL_TIMEOUT_S` | `300` | 高风险动作审批超时，超时按拒绝处理 |
| `AW_BROWSER_MODE` | `fake` | `fake`（fixture）/ `playwright`（真实抓取） |
| `AW_BROWSER_DOMAIN_ALLOWLIST` | 空 | 浏览器域白名单，逗号分隔，空 = 不限 |
| `AW_SANDBOX_MODE` | `docker` | `docker` / `local`（降级，无隔离） |

## 测试与质量检查

```bash
ruff check backend                 # 静态检查
ruff format --check backend        # 格式检查
pytest backend/tests               # 单元 / 集成 / 安全回归
python -m app.eval                 # 离线 golden set 回归门禁
python -m app.eval --nightly       # 真模型门禁（需 AW_LLM_API_KEY）
cd frontend && npm run typecheck && npm run build
```

当前基线：58 个用例通过 / 1 个跳过（Docker 禁网用例，本机无 daemon 时跳过）；近似行覆盖率约 86%
（真实 LLM 适配层与 CLI 覆盖很低，见 [体检 TEST-02](docs/AUDIT.md#test-02--中生产关键路径几乎没有测试)）。

## 安全模型（摘要）

针对「不可信网页输入」的六层纵深防御，详见 [docs/SECURITY.md](docs/SECURITY.md)：

| 层 | 机制 | 位置 |
|---|---|---|
| L1 | HTML 净化 + `<untrusted_source>` 数据框架 | `app/security/sanitize.py` |
| L2 | 浏览器只读白名单 + 可选域白名单 | `app/tools/browser/` |
| L3 | 高风险动作人工审批，超时 fail-closed | `app/security/policy.py` |
| L4 | 工具参数出网/外泄启发式检测 | `app/security/egress.py` |
| L5 | 角色-工具白名单，越权调用先于执行被拒 | `app/core/registry.py` |
| L6 | 每任务独立代码沙箱 | `app/tools/sandbox/runner.py` |

**诚实的边界**：本地单用户场景，API 无认证、无租户隔离（有意取舍）。2026-11-26 的体检发现安全实现上存在
若干需要优先修复的缺口（浏览器工具可读本地文件、沙箱 `task_id` 路径穿越、审批看不到参数等），
在修复完成前请**只在回环地址上运行，不要暴露到公网**。清单见 [docs/AUDIT.md §4.5](docs/AUDIT.md#45-安全sec)。

## 已知限制

- 多 Agent 的子任务目前是扁平并发派发，**没有依赖关系**，Coder 也拿不到 Researcher 的产出数据（体检 FUNC-01/02）。
- SQLite checkpoint 只写不读，进程重启后任务列表会丢失（体检 FUNC-04）。
- `run`（单 Agent）模式在真实 LLM 调用抛出未预期异常时，任务会停留在 `running` 且没有终态事件（体检 REL-01）。
- 审批通知不携带工具参数，审批人看不到要执行的代码/要写入的路径（体检 SEC-04）。
- 浏览器为只读工具集，不支持点击等交互。
- golden set 仅 3 个同构任务；nightly 真模型门禁仍使用 fixture 网页。
- 离线指标只代表链路回归，不代表模型泛化能力。

完整清单与修复方案见 [docs/AUDIT.md](docs/AUDIT.md)。

## 项目结构

```
AgentWorkbench/
├── backend/
│   ├── app/
│   │   ├── agents/        # Supervisor / Researcher / Coder / Reviewer 与提示词
│   │   ├── api/           # FastAPI 入口：任务 CRUD、SSE、审批
│   │   ├── cli/           # Typer thin client
│   │   ├── core/          # 协议模型、状态机、MessageBus、ToolRegistry、编排循环、Scheduler
│   │   ├── eval/          # golden set / judge / 离线与 nightly 门禁
│   │   ├── llm/           # LLMProvider 抽象、OpenAI 兼容、Mock、record/replay
│   │   ├── memory/        # ContextProjector、SQLite checkpoint
│   │   ├── observability/ # structlog、OTel
│   │   ├── security/      # 审批门、出网检测、净化与数据框架
│   │   └── tools/         # builtin / browser / sandbox 工具
│   └── tests/
├── frontend/              # React 看板（Vite + Tailwind）
├── ops/                   # docker-compose（沙箱镜像预热）、env 示例
├── docs/                  # 设计、架构、安全、API、运维、体检、路线图
├── .github/workflows/     # ci.yml、eval-nightly.yml
└── pyproject.toml
```

运行时产物统一写入 `artifacts/`（相对**进程工作目录**）：`{task_id}/trace.jsonl` 为 append-only 事件轨迹，
`checkpoints.db` 为 SQLite checkpoint。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/INDEX.md](docs/INDEX.md) | 文档导航与阅读顺序 |
| [docs/PLAN.md](docs/PLAN.md) | 设计说明书（代码注释中 `§x.y` 的出处） |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构详解：现状、时序、评估、目标架构 |
| [docs/SECURITY.md](docs/SECURITY.md) | 威胁模型、防御层次、已知缺口、安全配置基线 |
| [docs/API.md](docs/API.md) | HTTP / SSE 接口、事件目录、工具目录 |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | 配置参考、运行与部署、排障手册 |
| [docs/AUDIT.md](docs/AUDIT.md) | 深度体检报告：85 项问题、证据与修复方案 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 通往高质量工程的路线图与质量门禁 |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | 贡献流程、编码规范、PR 检查单 |

## 路线图

M0 骨架、M1 核心循环、M2 多 Agent 与安全骨架、M3 Playwright 与沙箱已完成。下一步按
[docs/ROADMAP.md](docs/ROADMAP.md) 推进：**P0 止血**（安全硬伤与可靠性缺陷）→ **P1 夯实**（持久化、依赖图、
质量门禁）→ **P2 规模化** → **P3 产品化**。

## 许可证

MIT。`LICENSE` 文件尚未随仓库提供，需由版权持有人确认后补充。
