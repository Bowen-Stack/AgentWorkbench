# 架构

> 按 P0 修复完成后的代码现状描述。重大决策记为 ADR（第 7 节）。
> 分层违规与循环依赖的收口（import-linter 契约）属 ARCH-01（P1），本文的依赖方向是**目标**兼现状描述。

## 1. 系统组成

单常驻进程（FastAPI）+  thin client（CLI / React 看板）+ 按需子进程（Docker 沙箱容器、无头 Chromium）。

```
frontend (React 18 / Vite 8)  ──HTTP/SSE──┐
cli (Typer / Rich)            ──HTTP/SSE──┤
                                          ▼
                              app/api/main.py (FastAPI, lifespan)
                                          │
                 ┌────────────┬───────────┼────────────┬─────────────┐
                 ▼            ▼           ▼            ▼             ▼
            agents/       core/       security/     tools/        llm/
         supervisor    loop/bus     policy/url    browser/      mock/openai/
         researcher    scheduler    sanitize/     sandbox/      replay
         coder         registry     egress        builtin/
         reviewer      state
                 │            │           │            │             │
                 └────────────┴───────────┴────────────┴─────────────┘
                                          │
                              memory/ (checkpoint, context)
                              observability/ (logging, tracing)
                              eval/ (golden, judge, runner, safety)
                                          │
                                          ▼
                              artifacts/ (trace.jsonl, sandbox/, checkpoints.db)
```

## 2. 模块职责

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `src/agent_workbench/api` | HTTP/SSE 面、任务内存表、runner 生命周期 | 不含编排逻辑；上帝函数拆分属 ARCH-02（P1） |
| `src/agent_workbench/core` | 编排循环、状态机、总线、注册表、调度器、协议模型 | 协议层不依赖 LLM SDK |
| `src/agent_workbench/agents` | 四角色 + 提示词 + Supervisor 工作流 | worker 消息史局部视图 |
| `src/agent_workbench/llm` | Provider 抽象、mock、OpenAI 兼容适配、Anthropic 适配、replay | SDK 只做序列化↔协议适配 |
| `src/agent_workbench/security` | 审批门、URL 策略、净化、出网启发式 | fail-closed |
| `src/agent_workbench/tools` | builtin / browser / sandbox 工具 | 白名单先于执行；异常转协议错误 |
| `src/agent_workbench/memory` | checkpoint（SQLite WAL）、上下文投影、长期记忆（longterm + 轻量检索） | 编排循环独占写 |
| `src/agent_workbench/observability` | structlog、可选 OTel | 关闭时零开销 |
| `src/agent_workbench/eval` | golden set、judge、nightly 门禁 | 离线确定性 |
| `frontend/src` | pages / components / hooks / stores / lib | 类型手抄漂移属 ARCH-09（P2） |

## 3. 运行时数据流（research 模式）

1. `POST /tasks` 建任务（内存表）→ `POST /tasks/{id}/start` 创建 runner task。
2. Supervisor 规划（Plan 校验 + 回喂重试）→ checkpoint。
3. Scheduler 以 TaskGroup 派发子任务（Semaphore 钳制并发）；worker 走 AgentRunner 工具循环。
4. 工具调用：白名单 → 出网启发式 → 高风险审批（fail-closed）→ 执行（超时/取消治理）→ 事件写回。
5. 汇总 → 评审循环（最多 `AW_REVIEW_MAX_ROUNDS` 轮）→ 定稿 → `task.completed`。
6. **规划失败 → 受限重规划**（可选，`AW_REPLAN_MAX_ROUNDS`，默认 0 关闭）：评审轮耗尽仍未通过时，
   把评审意见作为反馈重新规划（复用 `ops.plan_with_retries` 的校验与回喂重试）；已完成子任务 id
   **语义锁定**——只允许原样复用（等同跳过、保留已有结果）或改用新 id，不得把已完成 id 改写成
   别的子任务；只执行新增子任务，再汇总 + 评审。轮次 `State.replan_count` 先落 State 再调规划
   （进 checkpoint，resume 不超限），逐轮审计进 `State.replans`，并发布 `plan.revised` 事件；
   重规划仍不合法不升级为新失败，保留上一版结论按「未通过评审」收尾。
7. 总线单消费者把每个事件 append 到 `artifacts/{task_id}/trace.jsonl`；SSE 订阅者只读广播队列。

**不变量**：seq 按 task 单调递增；终态事件是最后一个事件；任何未预期异常到达终态；
重启恢复已实现：启动时将未到终态的任务标记为 `interrupted`，可通过 `POST /tasks/{id}/resume` 续跑（FUNC-04，P1 已关闭）。

## 4. 前端结构

- `pages/`：TaskList（看板）、TaskDetail（事件流 + 成本遥测）、Report（报告页）。
- `components/`：hud（Gauge/Radar/Sparkline/Led）、EventStream（含审批条）、charts、interaction、motion、Prism3D。
- `hooks/useSSE.ts`：SSE 订阅与重连；`stores/`：Zustand；`lib/api.ts`：fetch 封装。
- 看板**只渲染真实遥测或明确空状态**（P0 FUNC-09，有 Vitest 守护）。

## 5. 部署

开发机双进程（uvicorn + vite dev，vite 代理 /api）；单镜像（多阶段 Dockerfile + FastAPI
StaticFiles 托管前端 + compose 编排应用与沙箱 socket）已交付（HYG-03），CI image 工作流构建并冒烟。
API 入口为薄路由 + TaskService + AppContainer（ARCH-02）。

## 6. 演进方向

P1 已交付：服务层与容器、任务仓库与事件存储（interrupted/resume）、分层契约、数据交接与依赖图、
安全收口、可观测、单镜像。P2：包改名 `agent_workbench` + src 布局（ARCH-06）、
内存治理（REL-03）、前端类型生成（ARCH-09）、API 补全（FUNC-08）。详见 ROADMAP.md。

## 7. 决策记录（ADR）

| 编号 | 决策 | 理由 | 状态 |
|---|---|---|---|
| ADR-0001 | 单进程 + 进程内总线，不引消息队列 | 单机单用户规模下最简；SSE 天然适配 | 生效 |
| ADR-0002 | 协议模型与 LLM SDK 解耦，双通道适配 | 可 mock / 可回放 / 可换端点 | 生效 |
| ADR-0003 | checkpoint 用 SQLite WAL，编排循环独占写 | 单写者避免锁竞争 | 生效（P1 起读路径经 TaskRepository） |
| ADR-0004 | 浏览器出网统一经仅监听 127.0.0.1 的固定出口代理（PinnedEgressProxy），代理执行 URL 策略并把上游连接固定到已校验数字 IP；不依赖 `page.route` | `page.route` 不拦截服务端重定向链；代理逐请求覆盖重定向与子资源并关闭 URL 校验与浏览器 DNS 之间的 TOCTOU（AW-02 实测本机地址请求均经代理） | 生效（实现已从早期 CDP Fetch 演进为固定出口代理） |
| ADR-0005 | 子任务并发用 `asyncio.TaskGroup`，失败即取消兄弟 | `gather` 留孤儿 worker，破坏终态不变量（P0 REL-02） | 生效（P0） |
| ADR-0006 | URL 策略集中在 `security/url_policy`，入口 + 逐请求双重执行 | 单一策略源；DNS 后拒内网/保留地址；测试回环开关显式化 | 生效（P0） |
| ADR-0007 | 配置 fail-fast：字段约束 + SecretStr + 未知变量拒绝 + 真实 key 拒 local 沙箱 | 离谱配置与危险组合在启动时被拒绝（P0 REL-05/SEC-07/FUNC-06） | 生效（P0） |
| ADR-0008 | 审批超时默认 fail-closed，可配置 reject 跳过该次调用 | 高风险动作默认不放行；长任务可选韧性（FUNC-10） | 生效（P1） |
| ADR-0009 | 产品形态 = 单实例、单用户工具，定位为多 Agent 研究与评测平台（ROADMAP D1，2026-12-20 收敛） | 安全护栏/持久化/认证按单实例设计；不支持用户自定义 Agent，不建设多用户体系 | 生效（POS-03 关闭） |
| ADR-0010 | 任务与事件落 SQLite WAL（tasks/events + schema_version），启动标 interrupted + resume | 单机规模下最简持久化；Postgres 仅在转向多用户时考虑（D2） | 生效（P1 FUNC-04） |
| ADR-0011 | MCP 接入**自研协议层**（JSON-RPC → transport → 能力 → sampling），不引官方 `mcp` SDK | MCP 是「协议」不是「框架」；自研才能讲清 transport 分帧、能力协商、sampling 双向性这些底层，且 MCP 工具经适配后落入既有六层安全，治理零重复 | 生效（P3 §1，2026-11-27） |
| ADR-0012 | **Skill ≠ Tool**：Skill 是「领域能力包」（知识 + 关联工具名 + 触发描述），Tool 是「原子副作用动作」 | Skill 改变 Agent 的知识边界（注入 system prompt），Tool 是循环中可调用的函数（有 schema/治理/审批）；Skill 关联工具是「名字引用」而非「内联实现」，工具本体仍由 builtin/MCP 注册，天然复用六层安全 | 生效（P3 §2，2026-11-27） |
| ADR-0013 | **Prompt 版本化 + 评测闭环**：角色 prompt 升级为版本化模板（PromptRegistry），golden set 快照对比证明「改动更好」 | 硬编码 prompt 无法回答「改得更好了吗」；版本化让 prompt 可追踪、可回放、可回归。模板用正则精确替换 `{var}` 而非 `str.format`（prompt 常内嵌 JSON 示例，str.format 会误判）；变量缺失/版本缺失一律 fail-closed | 生效（P3 §3，2026-11-27） |
| ADR-0014 | **token 级流式输出**：`generate_stream` 接口 + `agent.stream` 事件，增量 chunk 走同一 MessageBus，非流式 provider 默认回退 | 每步才发事件让前端看不到生成过程；流式是 AI 应用体验基本功。设计上不新增「每 token 一个事件」的打爆式方案，而是「增量 delta 事件 + 流结束 done 事件」，既实现实时可见，又不破坏 seq 单调/append-only/确定性回放；record/replay 与 MockProvider 自动继承默认回退，离线仍可跑 | 生效（P3 §4，2026-11-28） |
| ADR-0015 | **多模型 Provider 路由**：`llm_provider` 配置分派 `openai`/`anthropic`/`ollama`；Anthropic 用自研 httpx 适配器（不引 SDK），Ollama 复用 OpenAI 兼容协议 | 只支持 OpenAI 兼容无法体现 provider 抽象的价值。Anthropic Messages API 有三处结构性差异（system 顶层字段、tool_use/tool_result block、input_schema），用自研适配器抹平；Ollama 走 OpenAI 兼容仅 base_url 差异，零新增适配器 | 生效（P3 §5，2026-11-28） |
| ADR-0016 | **Agent 长期记忆分层**：工作记忆=State / 短期=tasks 表 / 长期=独立 `memory_items` 表；规划前检索注入 supervisor 视图，定稿后沉淀结论 | 只靠单任务上下文无法复用历史经验。分层让检索范围收敛（长期记忆量小），轻量 n-gram Jaccard 相似度排序零新依赖、离线可跑，检索接口 `retrieve` 签名稳定、可平滑替换为向量检索 | 生效（P3 §6，2026-11-28） |