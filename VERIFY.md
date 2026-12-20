# 本地验证记录（AgentWorkbench）

> 最近更新：2026-12-20（GMT+8）
> 环境：Windows 11 / Python 3.14.7（仓库 `.venv`）/ Node 22 / Docker 29.8.0

本文件记录本机实际执行过的命令与结果，以及未执行项与常见故障排查。所有数字均为本机实测。

## 1. 结果总览

| 范围 | 命令 | 结果 |
|---|---|---|
| 后端全量 + 覆盖率 | `.venv/Scripts/python.exe -m pytest backend/tests -q --cov=agent_workbench --cov-report=json:coverage.json --cov-fail-under=85` | 609 passed, 1 skipped，总覆盖率 89.75%（约 86s；core 99.54%、security 95.39%） |
| 静态检查 | `.venv/Scripts/python.exe -m ruff check src backend/tests` | All checks passed |
| 严格类型检查 | `.venv/Scripts/python.exe -m mypy --strict src/agent_workbench` | Success: no issues found in 95 source files |
| 前端单元测试 | `cd frontend && npm run test` | 14 files / 169 tests passed |
| 前端 E2E + 无障碍 | `cd frontend && npx playwright test` | 12 passed（约 33s；独立端口 18080/15173、临时数据目录、MockProvider、假浏览器；含移动端任务详情无横向溢出） |
| 镜像构建 | `docker build -t agentworkbench:verify .` | 构建成功；容器内以 uid 10001 启动 Chromium 并渲染成功（`PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`） |
| Compose 校验 | `AW_API_KEY=dummy docker compose -f ops/docker-compose.yml config -q` | 通过（仅校验，未启动本机服务） |
| 真模型对照 | `python -m agent_workbench.eval --compare`（deepseek-chat） | native `taskSuccess` 10/12、json 4/12；`runErrors` 为空；详见 `docs/EVAL.md` §3.4 |

真模型对照记录：`docs/eval-runs/compare-20261218T102420Z-deepseek-chat.json`（现场产物在
`artifacts/compare-20261218-180420-479794/`）。

## 2. 主要改动与对应回归测试

- **工具输出框架校验**：`security/sanitize.py` 的 `frame_tool_result` 不再凭首尾标签透传，改为校验「单一合法外层标签 + 正文不含原始 `<`/`>`」；伪造框架一律重新转义。新增 2 个恶意输出用例。
- **Anthropic 多工具合并**：`llm/anthropic.py` 合并连续同角色消息，多个 tool 结果合并为一条 `user(tool_result[])`；新增并行工具结果用例。
- **终态事件不丢**：`core/bus.py` 终态事件走独立积压、不进有界丢旧队列，writer 按序落盘且 `flush()` 等待；新增满队列终态不丢用例。
- **浏览器出网端口白名单**：`security/url_policy.py` 默认只放行 80/443（`AW_BROWSER_ALLOWED_PORTS`），端口校验先于 DNS；`tools/browser/proxy.py` / `playwright.py` / `api/container.py` 全链路透传；5 个回归用例。
- **审批 operator 服务端推导**：`ApprovalDecision` 拒绝额外字段（伪造 `operator` → 422），`TaskService.approve` 按认证面推导 operator；新增 API 回归。
- **受限重规划（默认关闭）**：`AW_REPLAN_MAX_ROUNDS`（0–3，默认 0）；评审轮耗尽未通过时带评审意见重规划，已完成子任务 id 语义锁定，只执行新子任务；轮次与审计记录进 `State.replan_count / State.replans`，发布 `plan.revised` 事件；4 个回归用例。compare 报告新增 `replanMaxRounds` / `summaries.*.replans` / `perTask.*.replans`。
- **部署修复**：compose 镜像名 `ghcr.io/Bowen-Stack/...` 改小写。

## 3. 本地最小验证步骤

```powershell
.venv\Scripts\python.exe -m pytest backend\tests -q --cov=agent_workbench --cov-report=json:coverage.json --cov-fail-under=85   # 609 passed, 1 skipped，约 86s
.venv\Scripts\python.exe -m ruff check src backend\tests
.venv\Scripts\python.exe -m mypy --strict src\agent_workbench

cd frontend
npm run test         # 14 files / 169 passed
npx playwright test  # 12 passed（独立端口 + 临时数据目录；不复用本机 8000 服务）

cd ..
$env:AW_API_KEY='<local-key>'; $env:AW_IMAGE_TAG='0.1.2'
docker compose -f ops/docker-compose.yml up -d
```

Compose 校验：`http://127.0.0.1:8000/healthz` → 200，`/readyz` → 200，无 key 访问 `/api/v1/tasks` → 401，
带 `x-api-key` → 200，`/` → 200。

真模型对照（需要 `AW_LLM_API_KEY`）：

```powershell
$env:AW_LLM_PROVIDER='openai'; $env:AW_LLM_BASE_URL='https://api.deepseek.com/v1'
$env:AW_LLM_API_KEY=$env:DEEPSEEK_API_KEY; $env:AW_LLM_MODEL='deepseek-chat'
.venv\Scripts\python.exe -m agent_workbench.eval --compare
```

## 4. 常见故障排查

- **Compose 报 `invalid reference format: repository name must be lowercase`**：镜像名大写；使用小写 `ghcr.io/bowen-stack/agentworkbench`。
- **非回环绑定被拒**：未配置 `AW_LLM_API_KEY` 时必须回环地址或显式 `AW_ALLOW_MOCK=true`；容器绑定 `0.0.0.0` 必须同时提供 `AW_API_KEY`。
- **`sandbox.run_python` 报 Docker 不可用**：`AW_SANDBOX_MODE=docker` 需要可连通的 sandbox daemon（compose 内置 rootless dind 的 `DOCKER_HOST`）；不要用 `AW_SANDBOX_MODE=local` 跑真实模型。当前错误文案未区分「镜像不存在/下载失败」与「沙箱服务不可用」，排障先看 `docker compose logs sandbox-image` 与 `sandbox-daemon`（见 `docs/OPERATIONS.md` 第 9 节）。
- **Anthropic 多工具 400**：检查请求体 `messages` 是否出现连续同角色消息（tool 结果未合并）。
- **审批卡住/超时**：默认 `AW_APPROVAL_TIMEOUT_S=300`、`AW_APPROVAL_TIMEOUT_ACTION=fail`（fail-closed）；用 `/api/v1/tasks/{id}/approve` 决策。
- **SSE 断线**：带 `Last-Event-ID` 头重连可从事件库补齐；终态事件不会被背压丢弃。
- **重规划没有触发**：`AW_REPLAN_MAX_ROUNDS` 默认 0；启用需设为 ≥1 且评审返回 `approved=false`，事件流中应有 `plan.revised`。
- **pytest 退出时报临时目录删除被拦截**：给 `pytest` 加 `--basetemp <dir>` 避免复用旧临时目录。

## 5. 未在本机执行

- 本轮已按 Dockerfile 从最新源码重建镜像并验证容器内 Chromium；未使用 compose 重建并启动完整全栈（避免操作本机正在运行的服务容器）。
- 未复跑 `--nightly` 与 `--cross-task` 真模型评测。
- `make coverage` 中的分模块覆盖率门槛由 CI 执行；本地只跑总覆盖率门槛（85%）。
