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
| `src/agent_workbench/api` | HTTP/SSE 面、任务内存表、runner 生命周期；`agent_service.py` / `agent_routes.py` 负责自定义 Agent 版本管理、校验、导入导出与流式试运行；`auth.py` 负责会话/API key 主体解析、认证与管理员路由、按用户归属校验 | 不含编排逻辑；路由只做 HTTP 适配（ARCH-02 已收口）；默认单用户主体，开启用户体系后主体来自会话或绑定用户的 API key |
| `src/agent_workbench/core` | 编排循环、状态机、总线、注册表、调度器、协议模型 | 协议层不依赖 LLM SDK |
| `src/agent_workbench/agents` | 四角色 + 提示词 + Supervisor 工作流；`presets.py` 提供只读预设，`custom.py` 负责自定义提示词拼装、模型配置解析、记忆与事件元数据 | worker 消息史局部视图；平台安全规则始终追加在用户提示词之后 |
| `src/agent_workbench/llm` | Provider 抽象、mock、OpenAI 兼容适配、Anthropic 适配、replay | SDK 只做序列化↔协议适配 |
| `src/agent_workbench/security` | 审批门、URL 策略、净化、出网启发式 | fail-closed |
| `src/agent_workbench/tools` | builtin / browser / sandbox 工具 | 白名单先于执行；异常转协议错误 |
| `src/agent_workbench/memory` | checkpoint（SQLite WAL）、上下文投影、长期记忆（longterm + 轻量检索与命名空间视图）、`TaskRepository` / `EventStore` / `AgentRepository` | 编排循环独占 checkpoint 写；定义版本迁移 v6 幂等追加 |
| `src/agent_workbench/observability` | structlog、可选 OTel | 关闭时零开销 |
| `src/agent_workbench/eval` | golden set、judge、nightly 门禁 | 离线确定性 |
| `frontend/src` | pages / components / hooks / stores / lib（含 `Agents` 管理页、`AgentEditor` 编辑与试运行、`TaskAgentUsage`） | 类型由 OpenAPI 生成（ARCH-09 已收口） |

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

### 3.1 自定义 Agent 数据模型与运行时

**数据模型（`core/models.py`）**
- `AgentContent` = `{name, description, icon, category, spec}`；`AgentSpec` = `{system_prompt(1..20000), model, tools, memory, max_steps(1..200), token_budget(500..2,000,000)}`。
- `AgentModelConfig` = `{provider: deployment|openai|anthropic|ollama, model(空=部署默认), temperature(0..2), max_tokens(16..32768|null)}`；密钥只来自部署配置。
- `AgentMemoryConfig` = `{enabled, namespace}`；`default` 使用部署默认长期记忆，其他值映射为 `agent:<namespace>` 独立存储。
- `AgentSnapshot` 冻结到任务：`definition_id, version_id, version, name, description, icon, category, builtin, preset_role, spec`。`Task.agent` 用于单 Agent 任务，`Task.role_agents` 用于研究模式按工作角色（researcher/coder/reviewer）替换。

**持久化与版本（`memory/persistence.py`、迁移 v6）**
- `agent_definitions(id, name, description, icon, category, source_preset_id, published_version_id, created_at, updated_at)`。
- `agent_versions(id, agent_id, version, status[draft|published|superseded], content_json, created_at, published_at)`；`(agent_id, version)` 唯一。
- `tasks` 增加 `agent_json` / `role_agents_json`（旧行为 NULL，可空，向后兼容）。
- 保存草稿：事务内取 `MAX(version)+1`，把旧 `draft` 置为 `superseded` 并插入新 `draft`；发布：仅 `draft` 可置为 `published` 并更新 `published_version_id`；回滚：复制目标版本内容插入新的 `published` 版本并替代现有草稿；已发布版本与历史内容不可修改。
- 内置预设（`agents/presets.py`）不落库：`preset-supervisor|researcher|coder|reviewer` 固定版本 1、只读；复制/基于预设新建生成自定义草稿。导入导出格式为 `agent-workbench.agent/v1`（`{format, exported_at, agent: AgentContent}`），导入时 Pydantic `extra=forbid` + 工具存在性/提供方校验。

**运行时接入（`api/service.py`、`core/loop.py`、`agents/*`）**
- 单 Agent `Orchestrator` 增加可选 `system_prompt / allowed_tools / agent_ref / initial_messages / pre_messages / on_complete`；`AgentRunner` 增加 `allowed_tools`、`step_limit`、`token_budget` 与 `agent_ref`；定义内步数/token 上限与部署上限同时生效（取较小值），研究模式角色 worker 的 token 上限同样取 `min(AW_BUDGET_TOKENS, token_budget)`；所有模型调用（Runner 循环、Supervisor 直接调用、Reviewer 结论调用）在发起前按消息内容估算输入 + 最大输出 token，预计超出剩余预算时不调用模型直接按预算耗尽处理，响应返回后按实际 usage 结算（超限响应不落账）。自定义模型配置通过 `Settings.model_copy` 传 `llm_temperature / llm_max_tokens / llm_model`，由 `provider_factory` 新建 provider 并在任务收尾时关闭。
- 系统提示词由 `compose_custom_system_prompt` 生成：用户提示词在**前**，平台安全规则 `PLATFORM_AGENT_RULES` 与 `UNTRUSTED_RULES` 由平台追加在**后**；工具权限由 `ToolRegistry` 的 allowlist 分支、高风险 `ApprovalGate`、`security/egress.check_arguments`、浏览器 URL 策略与沙箱独立执行，不依赖提示词措辞。
- 研究模式：Supervisor 保持原有规划/汇总/评审编排；`Researcher` / `Coder` / `Reviewer` 可接收快照替换提示词、provider、工具白名单、步数/token 上限与长期记忆；子任务描述仍作为内部指令，外部内容隔离框架不变。
- 试运行：`AgentService.stream_dry_run` 使用未启动 writer 的临时 `MessageBus`（不落盘）、独立临时 task id，并把 `dryrun-*` 会话登记在内存注册表中；`ApprovalGate(timeout=approval_timeout_s)` 等待人工审批，客户端经 `POST /api/v1/agents/{id}/dry-run/{run_id}/approve` 批准/拒绝后继续流式执行（批准的工具真实运行，拒绝/超时按跳过处理）。流式产出与任务事件同构的 SSE 帧，结束关闭 provider 并清理会话与审批状态，不写任务/事件/长期记忆。

## 4. 前端结构

- `pages/`：TaskList（看板 + Agent 选择）、TaskDetail（事件流 + 成本遥测 + Agent 版本徽标）、Report（报告页 + Agent 版本徽标）、Agents（自定义 Agent 管理与版本历史）、Memories（长期记忆，可按默认命名空间或自定义 Agent 的命名空间查看/删除）。
- `components/`：EventStream（含审批条）、AgentEditor（表单 + 版本历史 + 对话式试运行，试运行中显示高风险工具的批准/拒绝按钮）、AgentUsage（任务 Agent 名称/版本）、charts、motion、transit 等。
- `hooks/useSSE.ts`：SSE 订阅与重连；`stores/`：Zustand；`lib/api.ts`：fetch 封装与试运行 POST SSE 解析；`lib/agentSecretScan.ts`：提示词疑似密钥建议性扫描。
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
| ADR-0009 | 产品形态 = 单实例工具，定位为多 Agent 研究与评测平台（ROADMAP D1，2026-12-20 收敛） | 安全护栏/持久化按单实例设计；默认单用户模式，另提供可选的用户体系与数据隔离（见 ADR-0018） | 生效（POS-03 关闭；用户体系边界见 ADR-0018） |
| ADR-0010 | 任务与事件落 SQLite WAL（tasks/events + schema_version），启动标 interrupted + resume | 单机规模下最简持久化；Postgres 仅在转向多用户时考虑（D2） | 生效（P1 FUNC-04） |
| ADR-0011 | MCP 接入**自研协议层**（JSON-RPC → transport → 能力 → sampling），不引官方 `mcp` SDK | MCP 是「协议」不是「框架」；自研才能讲清 transport 分帧、能力协商、sampling 双向性这些底层，且 MCP 工具经适配后落入既有六层安全，治理零重复 | 生效（P3 §1，2026-11-27） |
| ADR-0012 | **Skill ≠ Tool**：Skill 是「领域能力包」（知识 + 关联工具名 + 触发描述），Tool 是「原子副作用动作」 | Skill 改变 Agent 的知识边界（注入 system prompt），Tool 是循环中可调用的函数（有 schema/治理/审批）；Skill 关联工具是「名字引用」而非「内联实现」，工具本体仍由 builtin/MCP 注册，天然复用六层安全 | 生效（P3 §2，2026-11-27） |
| ADR-0013 | **Prompt 版本化 + 评测闭环**：角色 prompt 升级为版本化模板（PromptRegistry），golden set 快照对比证明「改动更好」 | 硬编码 prompt 无法回答「改得更好了吗」；版本化让 prompt 可追踪、可回放、可回归。模板用正则精确替换 `{var}` 而非 `str.format`（prompt 常内嵌 JSON 示例，str.format 会误判）；变量缺失/版本缺失一律 fail-closed | 生效（P3 §3，2026-11-27） |
| ADR-0014 | **token 级流式输出**：`generate_stream` 接口 + `agent.stream` 事件，增量 chunk 走同一 MessageBus，非流式 provider 默认回退 | 每步才发事件让前端看不到生成过程；流式是 AI 应用体验基本功。设计上不新增「每 token 一个事件」的打爆式方案，而是「增量 delta 事件 + 流结束 done 事件」，既实现实时可见，又不破坏 seq 单调/append-only/确定性回放；record/replay 与 MockProvider 自动继承默认回退，离线仍可跑 | 生效（P3 §4，2026-11-28） |
| ADR-0015 | **多模型 Provider 路由**：`llm_provider` 配置分派 `openai`/`anthropic`/`ollama`；Anthropic 用自研 httpx 适配器（不引 SDK），Ollama 复用 OpenAI 兼容协议 | 只支持 OpenAI 兼容无法体现 provider 抽象的价值。Anthropic Messages API 有三处结构性差异（system 顶层字段、tool_use/tool_result block、input_schema），用自研适配器抹平；Ollama 走 OpenAI 兼容仅 base_url 差异，零新增适配器 | 生效（P3 §5，2026-11-28） |
| ADR-0016 | **Agent 长期记忆分层**：工作记忆=State / 短期=tasks 表 / 长期=独立 `memory_items` 表；规划前检索注入 supervisor 视图，定稿后沉淀结论 | 只靠单任务上下文无法复用历史经验。分层让检索范围收敛（长期记忆量小），轻量 n-gram Jaccard 相似度排序零新依赖、离线可跑，检索接口 `retrieve` 签名稳定、可平滑替换为向量检索 | 生效（P3 §6，2026-11-28） |
| ADR-0017 | **自定义 Agent = 版本化定义 + 任务内冻结快照 + 平台追加安全规则** | 草稿/已发布版本分离与不可变历史保证可回滚和可审计；任务保存完整快照使定义修改/删除后历史任务仍可回放；用户提示词只决定角色与风格，工具白名单、高风险审批、出网检测、URL 策略、沙箱与不可信内容框架由平台确定性机制追加并执行；密钥只来自部署配置，模型提供方限制为部署已配置 provider；内置四角色作为只读预设有助平滑迁移。取舍：内容明文存储，Supervisor 不开放替换 | 生效（2026-12-20 第三轮；归属隔离见 ADR-0018） |
| ADR-0018 | **可选用户体系与数据隔离**：`AW_AUTH_ENABLED`（默认 false）开启注册/登录/会话与按用户归属；关闭时行为与单用户模式一致 | 用户明确要求补上账号与隔离，同时不能破坏既有本地/单用户流程。采用零新依赖方案（标准库 `hashlib.scrypt` 加盐慢哈希 + `secrets` 不透明令牌，数据库只存令牌 SHA-256 摘要）；`tasks` 与 `agent_definitions` 增 `owner_id`（迁移 v7，历史数据归 `default`），事件/审批/产物随任务归属，长期记忆在 `user:<id>` 命名空间下并叠加自定义命名空间；`AW_API_KEY` 保留为绑定明确用户的备用凭据；新增模块集中在 `api/auth.py`、`memory/users.py`、`security/passwords.py`，服务层只加归属过滤。边界：仍是单实例 + SQLite（内存态任务表/总线，不支持多副本），无找回密码/邮箱验证，限流为进程内计数 | 生效（2026-12-20 用户体系迭代） |