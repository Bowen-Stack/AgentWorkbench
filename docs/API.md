# 接口目录

> 逐项对照当前 `src/agent_workbench/api/` 实现。

## 1. HTTP

| 方法 | 路径 | 说明 | 状态码 |
|---|---|---|---|
| GET | `/healthz` | 存活探针 | 200 |
| GET | `/livez` | 存活探针（OBS-03） | 200 |
| GET | `/readyz` | 就绪探针，反映真实依赖（OBS-03） | 200 / 503 |
| GET | `/api/v1/stats` | 全量统计：tasks/completed/running/failed/tokens/steps/events/tool_calls/injections/approvals/per_agent/latencies(末12)/recent(前14)/uptime_s/budget_tokens/max_steps/concurrency | 200 |
| POST | `/api/v1/tasks` | 创建任务。body：`title`(1–200)、`goal`(1–32768)、`mode`(run\|research) | 201 / 422 |
| GET | `/api/v1/tasks` | 任务列表；支持 `limit`/`offset`/`status` 过滤（FUNC-08 已关闭） | 200 |
| GET | `/api/v1/tasks/{id}` | 单任务 | 200 / 404 |
| POST | `/api/v1/tasks/{id}/start` | 启动 runner；仅 pending 可启动 | 200 / 404 / 409 |
| POST | `/api/v1/tasks/{id}/approve` | body：`approvalId`、`decision`(approve\|reject) | 200 / 404（无匹配 pending） |
| POST | `/api/v1/tasks/{id}/cancel` | 取消 runner | 202 / 404 / 409（未在跑） |
| POST | `/api/v1/tasks/{id}/resume` | 续跑 interrupted 任务；已完成子任务不重跑（FUNC-04） | 200 / 404 / 409 |
| DELETE | `/api/v1/tasks/{id}` | 删除终态任务；DB 行与内存状态清除，磁盘产物由 gc 清理（REL-03） | 200 / 404 / 409 |
| GET | `/api/v1/tasks/{id}/report` | `{task_id, markdown}`；未定稿 404 | 200 / 404 |
| GET | `/api/v1/tasks/{id}/result` | 任务结构化结果 | 200 / 404 |
| GET | `/api/v1/tasks/{id}/trace` | 下载 append-only 事件轨迹 `trace.jsonl` | 200 / 404 |
| GET | `/api/v1/tasks/{id}/events` | SSE 事件流（见下） | 200 / 400 / 404 |
| POST | `/api/v1/admin/gc` | 按保留天数清理超期终态任务（HYG-05） | 200 |
| GET | `/metrics` | Prometheus 文本：aw_tasks/aw_tasks_completed/aw_tasks_running/aw_tasks_failed/aw_tokens_used/aw_steps/aw_events（OBS-01） | 200 |

认证（SEC-09 已收口）：默认绑定 127.0.0.1；配置 `AW_API_KEY` 后 `/api/*` 与 `/metrics` 需 `X-API-Key` 或
`Authorization: Bearer`（否则 401）；非回环绑定未配 key 时启动即拒绝。`/healthz`、`/livez`、`/readyz`
与看板静态资源不受认证限制。
所有响应带 `X-Request-ID`（可传入，OBS-02）。
持久化（FUNC-04）：任务与事件落 SQLite WAL（tasks/events 表 + schema 版本）；启动时未到终态的任务
标记为 `interrupted` 并可在列表看到；`resume` 从仓库重建 State（plan/results/review），只派发未完成子任务；
SSE 回放可从 EventStore 恢复重启前的历史。

## 2. SSE 事件流

- 查询参数 `after`（非负整数）或请求头 `Last-Event-ID`（整数）指定起点；非法值 **400**（P0 REL-04）。
- 先回放 `seq > start` 的历史事件，再订阅实时广播；15s 无事件发 `:ping` 注释。
- 回放完整性口径（AW-P2-003）：审计事件全量落盘、回放无缺口；`agent.stream` 为瞬态信号，
  仅存在于内存历史窗口与实时通道——超出内存窗口的回放（EventStore）不含 stream，
  慢客户端丢帧补发同样只补审计事件。断线重连不会丢失任何审计/终态事件。
- 每条事件：`event: <type>`、`id: <seq>`、`data: <AgentEvent JSON>`。
- 遇到终态事件（task.completed / task.failed / task.cancelled）即结束流。
- 断线重连由前端 useSSE 负责（指数退避）。

## 3. 事件目录（EventType）

| type | 载荷要点 |
|---|---|
| agent.started | agent；worker 带 subtask_id |
| agent.step | step、tokens_used、content、tool_calls(名称列表) |
| agent.stream | delta、tokens、done（P3 §4 token 级流式；连续事件聚合为一段实时文本）。**瞬态 UI 信号：仅内存/SSE 广播，不落盘**（AW-P2-003），seq 仍连续分配 |
| agent.completed | agent；worker 带 subtask_id |
| agent.failed | error |
| tool.called | tool_call_id、name、arguments |
| tool.result / tool.failed | tool_call_id、name、result/error、risk_level、approval、duration_ms |
| state.transition | from、to（AgentPhase） |
| budget.exceeded | tokens_used |
| approval.required | approval_id、tool_call_id、name、**risk_level、arguments（脱敏）**（P0 SEC-04） |
| approval.decided | approval_id、name、decision(approved\|rejected)、operator（P0 新增） |
| approval.timeout | approval_id、name |
| injection.blocked | name、role、reason |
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

浏览器实现按 `AW_BROWSER_MODE` 选 fake / playwright；playwright 模式受统一 URL 策略约束
（见 SECURITY.md L2）。sandbox 按 `AW_SANDBOX_MODE` 选 docker / local。

## 5. AgentEvent / Task 模型

见 `src/agent_workbench/core/models.py`（§7.3）：AgentEvent{id, task_id, type, agent, payload, seq, ts}；
Task{id, title, goal, mode, status, created_at, updated_at}；status ∈ pending/running/completed/failed/cancelled/interrupted。