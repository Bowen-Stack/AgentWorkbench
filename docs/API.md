# 接口目录

> 逐项对照当前 `src/agent_workbench/api/` 实现。AgentWorkbench 为单实例部署的多 Agent 研究与评测平台，接口没有用户/租户维度。

## 1. HTTP

| 方法 | 路径 | 说明 | 状态码 |
|---|---|---|---|
| GET | `/healthz` | 存活探针 | 200 |
| GET | `/livez` | 存活探针（OBS-03） | 200 |
| GET | `/readyz` | 就绪探针，反映真实依赖（DB 可写 + 总线 writer + 任务持久化，OBS-03） | 200 / 503 |
| GET | `/api/v1/stats` | 全量统计（见下） | 200 |
| POST | `/api/v1/tasks` | 创建任务。body：`title`(1–200)、`goal`(1–32768)、`mode`(run\|research) | 201 / 422 |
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
| POST | `/api/v1/admin/gc` | 按保留天数清理超期终态任务、孤儿产物目录、过期记忆与超期回放记录（HYG-05） | 200 |
| GET | `/api/v1/memories` | 查看长期记忆条目 | 200 |
| DELETE | `/api/v1/memories/{memory_id}` | 删除单条长期记忆 | 200 / 404 |
| DELETE | `/api/v1/memories` | 清空全部长期记忆，返回 `{status, deleted}` | 200 |
| GET | `/metrics` | Prometheus 文本：HTTP 请求量/状态码/延迟直方图、任务与排队、SSE 连接数、审批与预算、按模型调用统计、进程内存与运行时长、事件写入失败等（见 OPERATIONS.md 第 8 节） | 200 |

认证（SEC-09 已收口）：默认绑定 127.0.0.1；配置 `AW_API_KEY` 后 `/api/*` 与 `/metrics` 需 `X-API-Key` 或
`Authorization: Bearer`（否则 401）；非回环绑定未配 key 时启动即拒绝。`/healthz`、`/livez`、`/readyz`
与看板静态资源不受认证限制。认证是单密钥，不区分用户。
所有响应带 `X-Request-ID`（可传入，OBS-02），请求日志带同一 `request_id`。限流在鉴权之后执行，
未认证请求不会消耗已认证客户端的限流配额；`AW_TRUSTED_PROXIES` 默认空（不信任 `X-Forwarded-For`）。

持久化（FUNC-04）：任务、事件与待审批项落 SQLite WAL（tasks/events/approvals 表 + schema 版本）；启动时未到终态的任务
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
     "duration_ms": 120, "tokens": 300, "input_tokens": 200, "output_tokens": 100, "tool_calls": []},
    {"seq": 3, "kind": "tool_call", "ts": "...", "agent": "researcher", "tool_call_id": "...",
     "name": "browser.fetch_page", "arguments": {"url": "..."}, "status": "ok",
     "duration_ms": 85, "completed_ts": "...", "error": null, "error_code": null,
     "risk_level": "low", "approval": null}
  ],
  "summary": {"model_calls": 1, "tool_calls": 1, "tokens": 300, "input_tokens": 200,
              "output_tokens": 100, "model_duration_ms": 120, "tool_duration_ms": 85, "events_total": 12}
}
```

`steps` 覆盖该任务的全部模型调用（Supervisor 规划/汇总、Reviewer、worker 每次模型调用均有 `model.called` 事件，见第 3 节）与工具调用；没有 `model.called` 的历史任务回退到 `agent.step` 事件。工具参数与错误字段经脱敏/截断；报告中提供「导出执行步骤」按钮下载该 JSON。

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
| agent.started | agent；worker 带 subtask_id |
| agent.step | step、tokens_used、content、tool_calls(名称列表)、duration_ms、tokens、input_tokens、output_tokens、model（后四项为计量富化字段） |
| model.called | agent、step、model、duration_ms、tokens、input_tokens、output_tokens、tool_calls(名称列表)；每次经计量的模型调用（含 Supervisor 规划/汇总与 Reviewer 直接调用）发出，供 `/replay` 导出完整模型调用步骤 |
| plan.revised | 重规划记录（轮次/原因/保留与新增子任务） |
| agent.stream | delta、tokens、done（P3 §4 token 级流式；连续事件聚合为一段实时文本）。**瞬态 UI 信号：仅内存/SSE 广播，不落盘**（AW-P2-003），seq 仍连续分配 |
| agent.completed | agent；worker 带 subtask_id |
| agent.failed | error |
| tool.called | tool_call_id、name、arguments |
| tool.result / tool.failed | tool_call_id、name、result/error、risk_level、approval、duration_ms |
| state.transition | from、to（AgentPhase） |
| budget.exceeded | tokens_used（投影/已用）、budget_tokens |
| approval.required | approval_id、tool_call_id、name、**risk_level、arguments（脱敏）**（P0 SEC-04） |
| approval.decided | approval_id、name、decision(approved\|rejected)、operator（api-key / local-user / timeout / superseded） |
| approval.timeout | approval_id、name、operator=timeout |
| injection.blocked | name、role、reason |
| egress.blocked | name、role、reason |
| task.completed | output |
| task.failed | error |
| task.cancelled | — |

不变量：seq 按 task 单调递增；**终态事件是最后一个事件**（终态后的 publish 被总线丢弃）。

## 4. 工具目录（模型可见 schema 按角色裁剪）

| name | 参数 | 风险 | 角色 |
|---|---|---|---|
| builtin.read_artifact | path | low | 全部 |
| builtin.list_artifacts | subdir | low | 全部 |
| builtin.write_report | path、content | high | supervisor |
| browser.fetch_page | url | low | researcher、reviewer |
| browser.search | query | low | researcher |
| browser.extract | url、selector | low | researcher、reviewer |
| sandbox.run_python | task_id(32 hex)、code | high | coder |

浏览器实现按 `AW_BROWSER_MODE` 选 fake / playwright；playwright 模式经本机固定出口代理受统一 URL 策略约束
（见 SECURITY.md L2）。sandbox 按 `AW_SANDBOX_MODE` 选 docker / local。角色固定，不支持自定义 Agent。

## 5. AgentEvent / Task 模型

见 `src/agent_workbench/core/models.py`（§7.3）：AgentEvent{id, task_id, type, agent, payload, seq, ts}；
Task{id, title, goal, mode, status, quality_status, created_at, updated_at}；
status ∈ pending/running/completed/failed/cancelled/interrupted；
quality_status ∈ not_evaluated/passed/failed/needs_human_review。