# 接口目录

> 逐项对照当前 `src/agent_workbench/api/` 实现。AgentWorkbench 为单实例部署的多 Agent 研究与评测平台；默认单用户模式（数据归属内置 `default` 用户），开启 `AW_AUTH_ENABLED=true` 后启用用户会话与按用户数据隔离（仍为单实例 + SQLite）。

## 1. HTTP

| 方法 | 路径 | 说明 | 状态码 |
|---|---|---|---|
| GET | `/healthz` | 存活探针 | 200 |
| GET | `/livez` | 存活探针（OBS-03） | 200 |
| GET | `/readyz` | 就绪探针，反映真实依赖（DB 可写 + 总线 writer + 任务持久化，OBS-03） | 200 / 503 |
| GET | `/api/v1/stats` | 统计（见下）；开启用户体系后普通用户仅返回本人归属的数据，管理员返回全局 | 200 / 401 |
| POST | `/api/v1/tasks` | 创建任务（归属当前认证用户，请求体不能指定归属）。body：`title`(1–200)、`goal`(1–32768)、`mode`(run\|research)；可选 `agent_id`(+`agent_version`) 仅 run 模式指定已发布自定义 Agent，`role_agents: {researcher/coder/reviewer: {agent_id, version?}}` 仅 research 模式按工作角色替换；不指定时行为不变。任务保存定义版本快照，引用不存在的 Agent 404、未发布/模式非法 422 | 201 / 404 / 422 |
| GET | `/api/v1/tasks` | 任务列表；支持 `limit`/`offset`/`status`/`mode` 过滤与 `sort`（`created_asc` 默认 / `created_desc`），由服务端过滤排序后分页 | 200 / 422 |
| GET | `/api/v1/tasks/{id}` | 单任务（含执行轴 `status` 与质量轴 `quality_status`） | 200 / 404 |
| POST | `/api/v1/tasks/{id}/start` | 启动 runner；仅 pending 可启动 | 200 / 404 / 409 |
| POST | `/api/v1/tasks/{id}/approve` | body：`approvalId`、`decision`(approve\|reject)；operator 由服务端推导 | 200 / 404（无匹配 pending） |
| POST | `/api/v1/tasks/{id}/cancel` | 取消 runner | 202 / 404 / 409（未在跑） |
| POST | `/api/v1/tasks/{id}/resume` | 续跑 interrupted 任务；已完成子任务不重跑（FUNC-04） | 200 / 404 / 409 |
| DELETE | `/api/v1/tasks/{id}` | 删除终态/中断/待启动任务；任务/事件/审批/checkpoint 行、产物目录、长期记忆与内存状态一并清除 | 200 / 404 / 409 |
| GET | `/api/v1/tasks/{id}/report` | `{task_id, markdown}`；未定稿 404 | 200 / 404 |
| GET | `/api/v1/tasks/{id}/result` | 任务结构化结果（见下） | 200 / 404 |
| GET | `/api/v1/tasks/{id}/trace` | 下载 append-only 事件轨迹 `trace.jsonl`（NDJSON） | 200 / 404 |
| GET | `/api/v1/tasks/{id}/replay` | 导出可审计执行步骤（模型调用/工具调用的时间、耗时、token；见下） | 200 / 404 |
| GET | `/api/v1/tasks/{id}/events` | SSE 事件流（见下） | 200 / 400 / 404 |
| GET | `/api/v1/auth/config` | 认证配置探针（免认证）：`{auth_enabled, registration_open}` | 200 |
| POST | `/api/v1/auth/register` | 自助注册并登录（仅 `AW_AUTH_ENABLED` 且开放注册时）。body：`username`(3–32 字母数字`_.-`)、`password`(≥最小长度)、可选 `email`；返回 `{token, expires_at, user}` | 201 / 403 / 404 / 409 / 422 / 429 |
| POST | `/api/v1/auth/login` | 登录。body：`identifier`（用户名或邮箱）、`password`；返回 `{token, expires_at, user}` | 200 / 401 / 403 / 404 / 429 |
| POST | `/api/v1/auth/logout` | 使当前会话令牌失效 | 200 / 401 / 404 |
| GET | `/api/v1/auth/me` | 当前用户 `UserPublic`（不含密码哈希） | 200 / 401 / 404 |
| GET | `/api/v1/admin/users` | 管理员列出用户（含内置 `default`） | 200 / 401 / 403 / 404 |
| POST | `/api/v1/admin/users` | 管理员创建用户（注册关闭时也可用）。body：`username`/`password`/可选 `email`/`is_admin` | 201 / 401 / 403 / 404 / 409 / 422 |
| PATCH | `/api/v1/admin/users/{user_id}` | 管理员停用/启用、调整管理员、重置密码。body 可选 `is_active`/`is_admin`/`password`；不能停用或降级自己 | 200 / 400 / 401 / 403 / 404 / 409 / 422 |
| POST | `/api/v1/admin/gc` | 按保留天数清理超期终态任务、孤儿产物目录、过期记忆与超期回放记录（HYG-05）；开启用户体系后仅管理员可调用 | 200 / 401 / 403 |
| GET | `/api/v1/agents` | 自定义 Agent 列表：`{presets: AgentSummary[], custom: AgentSummary[]}`（摘要含发布/草稿版本号、是否未发布、更新时间） | 200 |
| GET | `/api/v1/agents/tools` | 可注册工具目录（name/description/risk/category/custom_accessible） | 200 |
| GET | `/api/v1/agents/runtime` | 当前部署提供的模型 provider/默认模型/是否 mock（不含密钥） | 200 |
| POST | `/api/v1/agents` | 创建自定义 Agent（首个 draft v1）。body 含可选 `name/description/icon/category/spec/preset_id`；基于预设时可只传 `preset_id` 与覆盖项 | 201 / 404 / 422 |
| GET | `/api/v1/agents/{id}` | 定义详情（`published`/`draft`/`versions`）；预设返回只读版本 1 | 200 / 404 |
| PUT | `/api/v1/agents/{id}` | 保存草稿（每次生成新 draft 版本，旧活动草稿标记 superseded）；预设只读 | 200 / 404 / 409 / 422 |
| POST | `/api/v1/agents/{id}/publish` | 发布草稿；body 可选 `{version_id}`，省略时发布当前草稿；已发布/被替代版本不可再发布 | 200 / 404 / 409 / 422 |
| POST | `/api/v1/agents/{id}/rollback` | body `{version: int}`；以历史版本内容创建新的已发布版本（不改写历史） | 200 / 404 / 409 / 422 |
| POST | `/api/v1/agents/{id}/copy` | 复制为新的自定义 Agent 草稿（body 可选 `{name}`；支持预设与自定义） | 201 / 404 / 409 / 422 |
| DELETE | `/api/v1/agents/{id}` | 删除定义；被运行中任务引用返回 409，预设不可删 409 | 200 / 404 / 409 |
| GET | `/api/v1/agents/{id}/export` | 导出 `{format: "agent-workbench.agent/v1", exported_at, agent: AgentContent}`（不含内部 id 与密钥字段） | 200 / 404 |
| POST | `/api/v1/agents/import` | body `{format: "agent-workbench.agent/v1", agent: AgentContent}`；严格校验结构与字段、工具已注册、模型提供方一致 | 201 / 422 |
| POST | `/api/v1/agents/{id}/dry-run` | 流式试运行（SSE）。body `{message(1–32768), history?: [{role: user\|assistant, content}], version_id? \| version?}`；省略版本时优先当前草稿，否则已发布版本；不写任务/事件/记忆，高风险工具发出 `approval.required` 后等待人工批准/拒绝（超时按 `approval_timeout_s` 跳过；`approval.timeout` + `tool.failed`）；计入任务写接口限流 | 200 / 404 / 422 / 429 |
| POST | `/api/v1/agents/{id}/dry-run/{run_id}/approve` | 试运行中的高风险工具审批。`run_id` 为 SSE 事件的 `task_id`（`dryrun-*`）；body `{approvalId, decision: approve\|reject}`；只在对应试运行会话仍等待该审批、且请求者就是发起该试运行的用户时成功（否则 404）；`operator` 由服务端认证面推导 | 200 / 404 / 422 |
| GET | `/api/v1/memories/namespaces` | 列出自定义 Agent 定义版本中已启用（`memory.enabled=true`）且非 `default` 的命名空间及所属 Agent：`[{namespace, agents: [{id, name}]}]`；开启用户体系后只列当前用户自己的 Agent | 200 / 401 |
| GET | `/api/v1/memories` | 查看当前用户的长期记忆条目；`?namespace=` 缺省或 `default` 为默认命名空间，否则须为当前用户某个 Agent 定义已启用的合法命名空间标签（非法/未使用/带 `agent:` 等内部前缀返回 422）；开启用户体系后按用户隔离（非 `default` 用户使用 `user:<id>`，自定义 Agent 命名空间映射到 `agent:<namespace>` / `user:<id>:agent:<namespace>`，`default` 用户沿用默认命名空间以兼容历史数据） | 200 / 401 / 422 |
| DELETE | `/api/v1/memories/{memory_id}` | 删除单条长期记忆；可带 `?namespace=`（校验规则同上），只能删除当前用户在该命名空间内的条目，跨命名空间返回 404 | 200 / 404 / 422 |
| DELETE | `/api/v1/memories` | 清空当前用户在指定命名空间下的全部记忆（`?namespace=` 规则同上），返回 `{status, deleted}` | 200 / 422 |
| GET | `/metrics` | Prometheus 文本：HTTP 请求量/状态码/延迟直方图、任务与排队、SSE 连接数、审批与预算、按模型调用统计、进程内存与运行时长、事件写入失败等（见 OPERATIONS.md 第 8 节）；开启用户体系后普通用户仅见本人任务相关指标 | 200 / 401 |

认证（SEC-09 + 用户体系）：默认绑定 127.0.0.1。
- **默认（`AW_AUTH_ENABLED=false`）**：单用户模式，行为与旧版一致；配置 `AW_API_KEY` 后 `/api/*` 与 `/metrics`
  需 `X-API-Key` 或 `Authorization: Bearer`（否则 401）；非回环绑定未配 key 时启动即拒绝。
- **开启用户体系（`AW_AUTH_ENABLED=true`）**：除 `/api/v1/auth/config|register|login` 外，所有 `/api/*` 与 `/metrics`
  都需要有效会话令牌（`Authorization: Bearer <token>`，登录/注册返回）或有效 `AW_API_KEY`（绑定到
  `AW_AUTH_API_KEY_USER`，默认 `default` 用户，不能匿名），否则 401；非回环绑定可不配 `AW_API_KEY`。
  会话有效期 `AW_AUTH_SESSION_TTL_S`，登出/过期/停用后 401。注册/登录按客户端地址限流，任务写入限流按用户计数。
- **归属隔离**：任务及其事件流、报告、结果、轨迹、执行步骤导出、审批、自定义 Agent 定义/版本、长期记忆均按用户隔离；
  越权访问统一 404。内置四个 Agent 预设对所有用户只读可见；自定义 Agent 默认仅创建者可见。开启用户体系后审批
  `operator` 记录真实用户名；`/api/v1/stats` 与 `/metrics` 普通用户仅见本人数据，管理员见全局。
- `/healthz`、`/livez`、`/readyz` 与看板静态资源不受认证限制；`/api/v1/auth/config` 免认证供前端判断开关。
所有响应带 `X-Request-ID`（可传入，OBS-02），请求日志带同一 `request_id`。限流在鉴权之后执行，
未认证请求不会消耗已认证客户端的限流配额；`AW_TRUSTED_PROXIES` 默认空（不信任 `X-Forwarded-For`）。
持久化迁移 v7 新增 `users`、`sessions` 表与 `tasks.owner_id` / `agent_definitions.owner_id`（旧数据归属 `default`）。

持久化（FUNC-04）：任务、事件、待审批项与用户/会话落 SQLite WAL（tasks/events/approvals/users/sessions 表 + schema 版本）；启动时未到终态的任务
标记为 `interrupted` 并可在列表看到；`resume` 从仓库重建 State（plan/results/review），只派发未完成子任务；
SSE 回放可从 EventStore 恢复重启前的历史。

### `/api/v1/stats` 返回字段

| 字段 | 说明 |
|---|---|
| `tasks` / `completed` / `running` / `failed` | 进程内已知任务计数（执行轴；`completed` 不代表评审通过） |
| `status_counts` | 各生命周期状态的任务数（pending/running/completed/failed/cancelled/interrupted） |
| `approvals_pending` / `approval_timeouts` / `budget_exceeded` | 待审批数、审批超时累计次数、预算超限累计次数 |
| `sse_connections` / `queued_tasks` / `avg_queue_wait_ms` | 当前事件流连接数、等待全局并发槽的任务数、平均排队等待毫秒 |
| `memory_bytes` | 当前进程常驻内存（字节，平台不支持时为 0） |
| `tokens` / `steps` | State 预算记账（权威来源） |
| `events` / `tool_calls` / `injections` / `egress_blocked` / `approvals` | 总线计数器 |
| `per_agent` | `{agent: {steps, tools, done}}` |
| `agent_definitions` | 按 Agent 定义版本聚合 `{ "<definition_id>@<version>": {id, name, version, roles[], tasks, tokens} }`；只包含任务显式引用的自定义 Agent |
| `latencies` | 最近 12 条工具延迟 `{name, ms}` |
| `recent` | 最近 14 条事件摘要 `{task_id, type, agent, seq, ts}` |
| `uptime_s` / `budget_tokens` / `max_steps` / `concurrency` | 进程与配置读数 |
| `llm` | `{calls, tokens, input_tokens, output_tokens, avg_ms, max_ms, cost_estimate, by_model: {model: {...}}, recent: [{task_id, duration_ms, tokens, input_tokens, output_tokens, model}]}` |
| `cost_per_1k_tokens` / `cost_input_per_1k_tokens` / `cost_output_per_1k_tokens` / `cost_estimate` | 成本估算单价与结果（分项单价任一 >0 时按输入/输出分项计费，否则回退统一单价） |
| `http` | HTTP 指标快照（请求总数、错误数、按状态码错误、平均耗时） |
| `mock_llm` / `llm_mode` / `llm_provider` / `llm_model` / `browser_mode` / `sandbox_mode` / `sandbox_image` | 当前运行模式（不含密钥） |
| `runtime_health` / `degradations` | 运行期不可用原因（浏览器/沙箱）与降级提示列表 `{code, message}`；前端据此显示模拟/降级提示条 |

### `/api/v1/tasks/{id}/result` 返回字段

```json
{
  "task_id": "...",
  "status": "completed",
  "quality_status": "passed",
  "markdown": "最终报告 markdown 或 null",
  "review": {"rounds": 1, "approved": true, "comments": "..."},
  "results": [
    {
      "subtask_id": "s1",
      "agent": "researcher",
      "summary": "...",
      "content": "...",
      "citations": [{"url": "https://...", "excerpt": "...", "verified": true, "selector": null}],
      "artifacts": []
    }
  ],
  "artifacts": ["report/v1.md"]
}
```

`review` 为空、`results` 为空或字段缺失时，前端隐藏对应区块；报告正文仍可单独渲染。

### `/api/v1/tasks/{id}/replay` 返回字段

```json
{
  "task_id": "...",
  "exported_at": "2026-12-20T00:00:00+00:00",
  "task": {"id": "...", "title": "...", "goal": "...", "mode": "research", "status": "completed"},
  "steps": [
    {"seq": 2, "kind": "model_call", "ts": "...", "agent": "supervisor", "model": "...", "step": 1,
     "duration_ms": 120, "tokens": 300, "input_tokens": 200, "output_tokens": 100, "tool_calls": [],
     "agent_definition": {"id": "...", "version_id": "...", "version": 1, "name": "助手", "role": "agent"}},
    {"seq": 3, "kind": "tool_call", "ts": "...", "agent": "researcher", "tool_call_id": "...",
     "name": "browser.fetch_page", "arguments": {"url": "..."}, "status": "ok",
     "duration_ms": 85, "completed_ts": "...", "error": null, "error_code": null,
     "risk_level": "low", "approval": null, "agent_definition": null}
  ],
  "summary": {"model_calls": 1, "tool_calls": 1, "tokens": 300, "input_tokens": 200,
              "output_tokens": 100, "model_duration_ms": 120, "tool_duration_ms": 85, "events_total": 12,
              "agent_definitions": [{"id": "...", "version_id": "...", "version": 1, "name": "助手", "role": "agent"}]}
}
```

`steps` 覆盖该任务的全部模型调用（Supervisor 规划/汇总、Reviewer、worker 每次模型调用均有 `model.called` 事件，见第 3 节）与工具调用；没有 `model.called` 的历史任务回退到 `agent.step` 事件。工具参数与错误字段经脱敏/截断；使用了自定义 Agent 时，`model_call` / `tool_call` 步骤带 `agent_definition` 引用，`summary.agent_definitions` 汇总任务内出现的定义版本；`task` 字段包含创建时冻结的 `agent` / `role_agents` 快照。报告中提供「导出执行步骤」按钮下载该 JSON。

## 2. SSE 事件流

- 查询参数 `after`（非负整数）或请求头 `Last-Event-ID`（整数）指定起点；非法值 **400**（P0 REL-04）。
- 先回放 `seq > start` 的历史事件，再订阅实时广播；15s 无事件发 `:ping` 注释。
- 回放完整性口径（AW-P2-003）：审计事件全量落盘、回放无缺口；`agent.stream` 为瞬态信号，
  仅存在于内存历史窗口与实时通道——超出内存窗口的回放（EventStore）不含 stream，
  慢客户端丢帧补发同样只补审计事件。断线重连不会丢失任何审计/终态事件。
- 每条事件：`event: <type>`、`id: <seq>`、`data: <AgentEvent JSON>`。
- 遇到终态事件（task.completed / task.failed / task.cancelled）即结束流。
- 断线重连由前端 useSSE 负责（指数退避）；401/404 不再重试，前端停止重连并显示未授权/任务不存在。
- 前端把最近事件限制在内存上限内（默认 2000 条）并按 chunk 批量写入；窗口裁剪时被丢弃的 `agent.stream` 增量会合并为合成事件保留，流式输出片段不会因截断丢失；事件流显示最近 200 条，可展开更早事件（事件流容器可聚焦并带 `role="log"` 读屏标签）。

## 3. 事件目录（EventType）

| type | 载荷要点 |
|---|---|
| agent.started | agent；worker 带 subtask_id；自定义角色带 `agent_definition` |
| agent.step | step、tokens_used、content、tool_calls(名称列表)、duration_ms、tokens、input_tokens、output_tokens、model（后四项为计量富化字段）；自定义 Agent 带 `agent_definition` |
| model.called | agent、step、model、duration_ms、tokens、input_tokens、output_tokens、tool_calls(名称列表)；每次经计量的模型调用（含 Supervisor 规划/汇总与 Reviewer 直接调用）发出，供 `/replay` 导出完整模型调用步骤；自定义 Agent 带 `agent_definition` |
| plan.revised | 重规划记录（轮次/原因/保留与新增子任务） |
| agent.stream | delta、tokens、done（P3 §4 token 级流式；连续事件聚合为一段实时文本）。**瞬态 UI 信号：仅内存/SSE 广播，不落盘**（AW-P2-003），seq 仍连续分配 |
| agent.completed | agent；worker 带 subtask_id |
| agent.failed | error |
| tool.called | tool_call_id、name、arguments；自定义 Agent 带 `agent_definition` |
| tool.result / tool.failed | tool_call_id、name、result/error、risk_level、approval、duration_ms；自定义 Agent 带 `agent_definition` |
| state.transition | from、to（AgentPhase） |
| budget.exceeded | tokens_used（投影/已用）、budget_tokens |
| approval.required | approval_id、tool_call_id、name、**risk_level、arguments（脱敏）**（P0 SEC-04） |
| approval.decided | approval_id、name、decision(approved\|rejected)、operator（api-key / local-user / timeout / superseded） |
| approval.timeout | approval_id、name、operator=timeout |
| injection.blocked | name、role、reason；自定义 Agent 带 `agent_definition` |
| egress.blocked | name、role、reason；自定义 Agent 带 `agent_definition` |
| task.completed | output、execution_status、quality_status；自定义单 Agent 带 `agent_definition` |
| task.failed | error |
| task.cancelled | — |

不变量：seq 按 task 单调递增；**终态事件是最后一个事件**（终态后的 publish 被总线丢弃）。

## 4. 工具目录（模型可见 schema 按角色或自定义白名单裁剪）

| name | 参数 | 风险 | 内置角色 | 自定义 Agent |
|---|---|---|---|---|
| builtin.read_artifact | path | low | 全部 | 可选 |
| builtin.list_artifacts | subdir | low | 全部 | 可选 |
| builtin.write_report | content、filename | high | supervisor | 可选（仍需审批） |
| browser.fetch_page | url | low | researcher、reviewer | 可选 |
| browser.search | query | low | researcher | 可选（playwright 模式） |
| browser.extract | url、selector | low | researcher、reviewer | 可选 |
| sandbox.run_python | code | high | coder | 可选（仍需审批） |
| mcp.<server_tool>（启动时连接） | 由 MCP schema 生成 | high（默认） | supervisor | 可选（仍需审批） |

浏览器实现按 `AW_BROWSER_MODE` 选 fake / playwright；playwright 模式经本机固定出口代理受统一 URL 策略约束
（见 SECURITY.md L2）。sandbox 按 `AW_SANDBOX_MODE` 选 docker / local。
自定义 Agent 的工具开放范围：所有注册且 `custom_accessible=true` 的工具均可在定义中显式选择（当前即内置、浏览器、沙箱与已连接的 MCP 工具）；未在定义内选择的工具不会下发给模型，模型越权调用先于执行被拒；高风险工具始终经 `ApprovalGate` 人工审批，出网检测、URL 策略与沙箱隔离照常生效。定义保存/发布时校验工具名必须已注册。

## 5. AgentEvent / Task 模型

见 `src/agent_workbench/core/models.py`（§7.3）：AgentEvent{id, task_id, type, agent, payload, seq, run, ts}；
Task{id, title, goal, mode, status, quality_status, run, error_retryable, agent, role_agents, created_at, updated_at}；
status ∈ pending/running/completed/failed/cancelled/interrupted；
quality_status ∈ not_evaluated/passed/failed/needs_human_review；
`agent`（单 Agent 快照，`null` 表示默认平台行为）与 `role_agents`（`researcher`/`coder`/`reviewer` → 快照）在任务创建时冻结，历史任务与回放永久保留。

## 6. 自定义 Agent 定义与版本

### 6.1 模型

- `AgentContent`：`name`(1–80)、`description`(≤500)、`icon`/`category`（`^[a-z0-9_-]{1,32}$`）、`spec`。
- `AgentSpec`：
  - `system_prompt`：1–20000 字符，不可全空白；
  - `model`：`provider` ∈ `deployment|openai|anthropic|ollama`（非 `deployment` 必须等于部署 `AW_LLM_PROVIDER`，否则 422）、`model`（空=部署默认）、`temperature`(0–2，默认 0.7)、`max_tokens`(16–32768 或 null)；
  - `tools`：≤64 个、不重复、必须已注册；
  - `memory`：`enabled` 默认 false、`namespace`（`^[a-z0-9][a-z0-9_-]{0,47}$`，`default` 用部署默认命名空间，其余映射为 `agent:<namespace>`）；
  - `max_steps`(1–200，默认 20)、`token_budget`(500–2,000,000，默认 200000)；实际生效值为定义内上限与部署上限的较小值（单 Agent：`min(AW_MAX_STEPS, max_steps)` 与 `min(AW_BUDGET_TOKENS, token_budget)`；研究模式替换角色：`min(AW_RESEARCH_MAX_STEPS, max_steps)` 与 `min(AW_BUDGET_TOKENS, token_budget)`）。所有模型调用（Agent 工具循环、Supervisor 规划/汇总/修订、Reviewer 结论）在发起前按输入消息 + 最大输出估算 token，预计超出剩余预算时不调用模型直接按预算耗尽处理；响应返回后按实际 usage 结算。
- `AgentVersion`：`{id, agent_id, version, status: draft|published|superseded, content, created_at, published_at}`。
- `AgentDetail` = 摘要 + `published`（当前发布版本）+ `draft`（当前活动草稿）+ `versions`（降序全量历史）。`AgentSummary` 含 `published_version`, `published_version_id`, `latest_version`, `draft_version`, `has_unpublished_changes`, `updated_at`。
- 请求体全部 `extra="forbid"`：不允许多余字段（包括任何密钥字段），定义与导出 JSON 均不含密钥。

### 6.2 版本语义

1. `POST /api/v1/agents` 创建定义与草稿 v1。
2. 每次 `PUT /api/v1/agents/{id}`（保存草稿）生成 `MAX(version)+1` 的新 draft，旧的活动 draft 置 `superseded`；已发布版本内容永不修改。
3. `POST .../publish` 将指定 draft（或当前 draft）置为 `published` 并设为 `published_version_id`；对 `published`/`superseded` 版本再次发布返回 409；无草稿返回 409。
4. `POST .../rollback {version}` 读取任意历史版本内容，插入一个新的 `published` 版本（版本号继续递增），同时把现有草稿置 `superseded`，不改写历史版本链。
5. `copy` 以当前草稿（若无则已发布，再否则最新版本；预设使用其 v1）为内容创建新的自定义 Agent 草稿。

### 6.3 任务选择

- 单 Agent（`mode=run`）：`{"agent_id": "...", "agent_version": 1?}`；省略 `agent_version` 使用当前 `published_version_id`；只能使用 `published` 版本，草稿返回 422；预设 id 不能直接选用（422，需先复制）。
- 研究模式（`mode=research`）：`role_agents` 仅接受 `researcher|coder|reviewer` 键；Supervisor 规划/派发/汇总保持不变；未指定的角色使用内置默认实现。两种选择互斥且与模式匹配，否则 422。
- 删除保护：仅当无活跃 runner 引用该定义时可删；完成后历史任务的快照仍可读取与 resume。

### 6.4 试运行事件

`POST /api/v1/agents/{id}/dry-run` 返回 `text/event-stream`，事件结构与任务事件一致（`event:` + `data: AgentEvent JSON`，`task_id` 为 `dryrun-*` 临时 id），包含 `state.transition`、`agent.started`、`agent.step`、`model.called`、`agent.stream`、`tool.called`/`tool.result`/`tool.failed`、`approval.required`/`approval.decided`/`approval.timeout` 与 `task.completed`/`task.failed`/`task.cancelled`；同样经 `redact_event_payload` 脱敏。

试运行中的高风险工具默认等待人工审批：流内出现 `approval.required`（含 `approval_id`、`timeout_s`）后，客户端调用 `POST /api/v1/agents/{id}/dry-run/{task_id}/approve` 提交 `approve` 或 `reject`；批准后工具真实执行并继续流式输出，拒绝后按现有逻辑写入 `tool.failed`（`approval rejected`）后继续；超时按 `AW_APPROVAL_TIMEOUT_ACTION`（试运行固定为 `reject`）跳过该工具并产生 `approval.timeout`。试运行不写入任务表、事件表、产物轨迹或长期记忆，审批状态只保存在内存中的临时会话，流结束即清理；15s 无事件发送 `:ping` 注释。