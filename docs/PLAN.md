# 设计说明书（重建版）

> **性质：重建。** 原计划书已丢失。本版本按 2026-11-26 P0 修复完成后的代码实际行为反推，
> 章节与源码模块一一对应（对照表见附录 C）。
> "设计意图"是推断，"现状"是事实；尚未实现的能力在正文中明确标注，不冒充已实现。
> 原计划书若找回，应以原件替换本重建版。

## 1. 定位与目标

多 Agent 研究与评测平台：自研编排循环，内置角色（Supervisor / Researcher / Coder / Reviewer）协作完成调研、浏览器操作、代码执行与报告生成与评测。产品定位为单实例部署、单用户口径，支持用户自定义 Agent（定义/版本/预设/试运行，单实例内共享），没有多用户体系。

- §1.1 单进程模型：唯一常驻业务进程是 FastAPI（`src/agent_workbench/api/main.py`），编排核心只活在这里。
- §1.2 离线优先：未配置 LLM 时全链路走 MockProvider，可确定性跑通与回放。
- §1.3 thin client：CLI（`src/agent_workbench/cli/app.py`，Typer + Rich）只通过 HTTP/SSE 调本地 API，不持有编排逻辑；
  检测不到本地 API 时自动拉起 uvicorn 子进程。支持 `--env-file` 指定配置文件。

## 4. 技术栈与依赖

- §4.1 版本表（与 `pyproject.toml` 同步；升级代际须显式修改两处并跑全依赖验证）：

| 包 | 范围 | 用途 |
|---|---|---|
| openai | >=1.40,<4 | OpenAI 兼容端点适配 |
| pydantic / pydantic-settings | >=2.7,<3 / >=2.3,<3 | 协议模型与配置校验 |
| fastapi / uvicorn / sse-starlette | >=0.111,<1 / >=0.30,<1 / >=2.1,<3 | HTTP + SSE |
| beautifulsoup4 / lxml | >=4.12,<5 / >=5.2,<7 | HTML 净化真解析器（SEC-12） |
| typer / rich / httpx | >=0.12,<1 / >=13.7,<16 / >=0.27,<1 | CLI |
| structlog | >=24.1,<27 | 结构化日志 |
| aiosqlite | >=0.20,<1 | checkpoint / 任务仓库 |
| playwright（extra `browser`） | >=1.45,<2 | 只读无头浏览器 |
| docker（extra `sandbox`） | >=7,<8 | 禁网沙箱 |
| opentelemetry-api/sdk/otlp-proto-http（extra `otel`） | >=1.25,<2 | 可选追踪与 OTLP 导出 |
| langgraph（extra `compare`） | >=1.0,<2 | LangGraph 对照评测 |
| dev（含上界） | pytest>=8.2,<10 / pytest-asyncio>=0.23,<2 / pytest-cov>=5,<8 / respx>=0.21,<1 / ruff>=0.5,<1 / mypy>=2.4,<3 / import-linter>=2,<3 | 测试与门禁 |

**可复现性（DEP-02）**：`uv.lock` 为唯一解析来源；CI 与镜像用 `uv export --frozen` 导出安装。
**按需安装（DEP-03）**：`pip install -e ".[dev]"` 含全部 extras；最小安装仅核心依赖，
启动时按配置检查缺失并提示 `pip install 'agent-workbench[browser|sandbox|otel]'`。

前端：React 18 + TypeScript + Vite 8 + Tailwind CSS 4 + TanStack Query 5 + Zustand 5 +
react-router-dom 7 + recharts 3 + framer-motion 14 + react-markdown 10（three/@react-three/fiber 与 @xyflow/react 已作为死依赖清除）。
测试：Vitest + Testing Library + Playwright e2e + axe 无障碍扫描。

## 5. 编排核心

- §5.2 编排循环（`src/agent_workbench/core/loop.py`）：`AgentRunner` 是多 Agent 共享步进引擎：
  LLM → 工具调用（白名单 + 高风险审批）→ 写回。终止条件：最终回答 / 预算耗尽 / 最大步数 /
  审批超时 / 取消。**任何未预期异常都必须落到终态**（P0 REL-01 兜底）。
- §5.2.2 状态机（`src/agent_workbench/core/state.py`）：`AgentPhase` 迁移全部显式校验，非法迁移抛
  `IllegalTransitionError`；审批等待是独立相位 `waiting_approval`。
- §5.2.3 消息总线（`src/agent_workbench/core/bus.py`）：进程内广播 + 单消费者落盘；seq 按 task 单调递增；
  轨迹 `artifacts/{task_id}/trace.jsonl`。**终态事件是最后一个事件**：终态后的 publish 被丢弃（P0 REL-02）。
- §5.2.4 工具注册表（`src/agent_workbench/core/registry.py`）：角色-工具白名单先于执行；统一治理
  （超时 / 取消 / 风险等级 / 异常转协议错误）。绑定表见 SECURITY.md。
- §5.2.5 调度器（`src/agent_workbench/core/scheduler.py`）：监督式派发，Semaphore 钳制并发；
  `asyncio.TaskGroup` 保证任一子任务失败即取消兄弟（P0 REL-02）。
- §5.2.6 LLM 双通道（`src/agent_workbench/llm/openai_compat.py`）：native tool_calls / json 文本解析，
  由 `AW_TOOL_PROTOCOL` 切换。json 通道的结构校验加固属 FUNC-07（P1）。
- §5.3 MockProvider（`src/agent_workbench/llm/mock.py`）：脚本化响应序列；`by_role` 按 system prompt 首行
  `[role:x]` 路由；记录每次请求供 record/replay 与测试断言。
- §5.4 Supervisor 工作流（`src/agent_workbench/agents/supervisor.py`）：规划 → 派发 → 汇总 → 评审循环 → 定稿。
  计划契约：1–12 个子任务、id 唯一、assignee 必须是已注册 worker（researcher/coder）；
  校验失败把错误回喂模型重试最多 2 次（P0 FUNC-03）。评审与报告是工作流相位，不是子任务。
- §5.5 State（`src/agent_workbench/core/state.py`）：共享执行上下文只含协议数据，运行时句柄不进 State；
  checkpoint 见 §10。

## 7. 接口与协议

- §7 HTTP + SSE 面（`src/agent_workbench/api/main.py`）：完整目录见 API.md。
- §7.3 协议模型（`src/agent_workbench/core/models.py`）：Message / ToolCall / AgentEvent / Task / SubTask /
  Plan / Result / Citation / ReviewVerdict / ApprovalRequest，一次定形；协议层不依赖 LLM SDK 类型。

## 8. Agent 角色

- §8.1 ContextProjector（`src/agent_workbench/agents/context.py`）：State 持全量，角色视图在入口裁剪；
  worker 消息史是局部视图，不写回 State.messages。
- §8.3 WorkerAgent（`src/agent_workbench/agents/base.py`）：子任务级工具循环 → Result；引用从
  `browser.fetch_page` 的工具结果采集。四个角色：supervisor / researcher / coder / reviewer。

## 9. 安全

- §9 六层防线 L1–L6 与威胁模型：见 SECURITY.md。
- §9.2 关键实现：L2 只读浏览器 + 统一 URL 策略（`src/agent_workbench/security/url_policy.py`，P0 SEC-01/02：
  http/https only、DNS 后拒内网/保留地址、出网端口白名单，浏览器请求统一经仅本机监听的固定出口代理 PinnedEgressProxy，代理重新校验并把连接固定到已校验数字 IP，覆盖重定向与子资源）；
  L3 fail-closed 审批（`src/agent_workbench/core/approval.py`，载荷带脱敏参数与真实风险等级，P0 SEC-04）；
  L6 每任务沙箱（`src/agent_workbench/tools/sandbox/runner.py`，task_id 32 位十六进制校验，P0 SEC-03）。
- §9.3 安全回归：INJ-01~05 离线用例（`backend/tests/test_security.py` 等）；INJ-06 属 SEC-10（P1）。

## 10. 产物与持久化

- artifacts/ 为运行时产物根：`{task_id}/trace.jsonl`、`{task_id}/sandbox/`、报告与 checkpoint 数据库。
- checkpoint（`src/agent_workbench/memory/checkpoint.py`）：SQLite WAL + busy_timeout，编排循环独占写。
  任务仓库与事件存储已落地，启动时加载未到终态任务并标记为 `interrupted`，支持 `resume` 续跑（FUNC-04，P1 已关闭）。
- 产物治理（保留策略、gc 命令）属 HYG-05（P2）。

## 11. 可观测性

- structlog 结构化日志（`src/agent_workbench/observability/logging.py`）：事件落盘即日志，绑定 task_id / type / seq。
- 可选 OTel 追踪（`src/agent_workbench/observability/tracing.py`）：`AW_OTEL_ENABLED=false` 时零开销 no-op；
  配置 `AW_OTEL_ENDPOINT` 后走 OTLP HTTP 导出，同时暴露 `/metrics`（OBS-01，P1 已关闭）。
- 日志关联 ID（request id / trace id 绑定）属 OBS-02（P1）。

## 12. 评测与回放

- §12.1 record/replay（`src/agent_workbench/llm/replay.py`）：录制 provider 请求/响应，回放时归一化 task_id。
- §12.2 效果评测（`src/agent_workbench/eval/`）：golden set（MVF 裁剪为 3 任务）+ judge + 引用回访 + 成本 + 诚实口径；
  `python -m agent_workbench.eval [--nightly]`；离线版 fixture 网页伺服保证可复现。

## 15. 已知限制与降级

- local 沙箱模式无禁网与文件系统隔离，仅用于无 Docker 的开发验证；配置真实 LLM key 时默认拒绝
  （P0 SEC-07，`AW_ALLOW_INSECURE_SANDBOX=true` 显式豁免）。
- 出网检测是启发式且只识别密钥形态与高熵字符串，存在误报/漏报，不做 PII 掩码（SEC-11）；HTML 净化使用 `bs4 + lxml` 解析器（SEC-12 已关闭）。
- Docker 调用在 `asyncio.to_thread` 中，取消协程不会中断线程内调用（跑到自身超时为止）。
- 交互式浏览、DAG 画布：**未实现**，属 P3 决策（FUNC-12）。
- token 级流式输出：已实现 `generate_stream` + `agent.stream` 事件（ADR-0014，2026-11-28）。

## 附录 A · 环境变量

完整表与默认值见 OPERATIONS.md 第 4 节（唯一权威来源）；`AW_` 前缀，pydantic-settings 校验，
env 文件加载顺序 OS 环境变量 > `.env` > `ops/env/local.env`（后者优先级更高），空值视为未设置，未知变量拒绝启动（P0 FUNC-06/REL-05）。

## 附录 C · 章节对照表

| § | 源码位置 |
|---|---|
| 1.3 | src/agent_workbench/cli/app.py |
| 4.1 | pyproject.toml |
| 5.2 / 5.2.2 / 5.2.3 / 5.2.4 / 5.2.5 | src/agent_workbench/core/loop.py / state.py / bus.py / registry.py / scheduler.py |
| 5.2.6 | src/agent_workbench/llm/openai_compat.py、src/agent_workbench/llm/provider.py |
| 5.3 | src/agent_workbench/llm/mock.py |
| 5.4 | src/agent_workbench/agents/supervisor.py、src/agent_workbench/agents/prompts.py |
| 5.5 | src/agent_workbench/core/state.py、src/agent_workbench/memory/checkpoint.py |
| 7 / 7.3 | src/agent_workbench/api/main.py / src/agent_workbench/core/models.py |
| 8.1 / 8.3 | src/agent_workbench/agents/context.py / src/agent_workbench/agents/base.py |
| 9 / 9.2 / 9.3 | src/agent_workbench/security/*、src/agent_workbench/tools/browser/*、src/agent_workbench/tools/sandbox/* |
| 10 | src/agent_workbench/memory/checkpoint.py、artifacts/ 布局 |
| 11 | src/agent_workbench/observability/* |
| 12.1 / 12.2 | src/agent_workbench/llm/replay.py / src/agent_workbench/eval/* |
| 15 | 各模块 docstring 中的降级声明 |