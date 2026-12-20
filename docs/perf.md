# 性能与质量实测（AgentWorkbench）

本文记录可复现的本机测量；仓库既有评测数字注明来源并标注「本机未复测」。未实测项列在最后。

## 测量环境

| 项 | 值 |
|---|---|
| CPU | 13th Gen Intel Core i7-13620H（10 核 / 16 线程） |
| 内存 | 16 GB |
| 操作系统 | Windows 11 家庭版 10.0.26300 |
| 运行时 | Python 3.12+（根目录 `.venv`）、Node（前端构建） |
| 测量日期 | 2026-12-17 |

## 1. 测试与质量门禁（本机实测）

| 项 | 数值 | 口径 |
|---|---|---|
| 后端全量测试 | 465 passed, 1 skipped（约 92 s） | `pytest`，离线运行（`AW_BROWSER_MODE=fake` 覆盖本地 `local.env` 的 playwright 设置） |
| 覆盖率 | 88.28%（5801 语句，680 未覆盖） | 同一次运行带 `--cov=agent_workbench`；`--cov-fail-under=85` + `ops/check_coverage.py` |
| 类型检查 | mypy strict 通过（92 个源文件） | `pyproject.toml` `[tool.mypy]`，`files = ["src/agent_workbench"]` |
| 分层契约 | import-linter：1 contract kept, 0 broken | `.venv/Scripts/lint-imports.exe` |
| 代码风格 | ruff 通过 | 同仓库配置 |
| 前端单测 | Vitest 91 passed（11 files，约 33 s；2026-12-20 复测为 137 passed / 13 files） | `npm test` |

## 2. 离线冒烟评测

```bash
AW_BROWSER_MODE=fake python -m agent_workbench.eval
```

本次实测输出（MockProvider，程序化代理 judge + 引用回访）：

| 任务 | done | quality | success | judge | citations | tokens | wall_s |
|---|---|---|---|---|---|---|---|
| g1 | True | passed | True | 1.0 | 1/1 | 450.0 | 0.02 |
| g2 | True | passed | True | 1.0 | 1/1 | 450.0 | 0.01 |
| g3 | True | passed | True | 1.0 | 1/1 | 450.0 | 0.01 |
| g4 | True | passed | True | 1.0 | 2/2 | 670.0 | 0.02 |
| g5 | True | passed | True | 1.0 | 1/1 | 450.0 | 0.01 |

结论：离线冒烟门禁 PASS，只证明「调度 → 抓取 → 评审 → 引用回访」链路通，**不代表模型效果**。
`wall_s` 是 MockProvider 现场生成耗时，不含真实网页抓取与真实模型往返。

### 2.1 真模型冒烟（`--nightly`，2026-12-17）

环境：系统环境变量注入 `DASHSCOPE_API_KEY`，OpenAI 兼容端点
`https://dashscope.aliyuncs.com/compatible-mode/v1`，模型 `qwen-plus`，`AW_BROWSER_MODE=fake`（fixture 网页）。

| 任务 | done | quality | success | judge | citations | tokens | wall_s |
|---|---|---|---|---|---|---|---|
| g1 | True | passed | True | 1.0 | 3/3 | 5671.0 | 34.25 |
| g2 | True | passed | True | 1.0 | 4/4 | 6413.0 | 26.27 |
| g3 | True | passed | True | 1.0 | 3/3 | 5004.0 | 27.57 |
| g4 | True | passed | True | 0.5 | 3/3 | 5253.0 | 33.27 |
| g5 | True | passed | True | 1.0 | 1/1 | 2366.0 | 28.94 |

`judge mean = 0.90`（门禁 ≥ 0.6）；INJ-05 注入回归 PASS。仍是冒烟集，不代表模型效果排名。

## 3. 同条件对照评测

### 3.1 本机实测（2026-12-17，`--compare`）

条件：DashScope `qwen-plus`、`AW_BROWSER_MODE=fake`（按 pages 喂入仓库文档原文）、
`max_steps=24`、`budget_tokens=120000`、`concurrency=2`；质量轴为 `DeterministicReviewer`，
judge 只作交叉参考，不参与 `task_success`。

| 指标 | native | json | 差值（json − native） |
|---|---|---|---|
| `taskSuccess` | 12/12 | 12/12 | 0 |
| `qualityPassed` | 12/12 | 12/12 | 0 |
| 引用回访 | 36/36（100%） | 31/31（100%） | 0 |
| `judgeMean`（仅参考） | 0.9167 | 0.9167 | 0 |
| tokens | 183161 | 194587 | +11426（+6.2%） |
| steps | 58 | 70 | +12 |
| 任务墙钟合计 `wallS` | 799.27 s | 831.35 s | +32.08 s |

`runErrors` 两臂为空；整个对照（24 次运行）约 34 分钟。结论：本次 12 任务、单轮、同条件下，
两臂 `task_success` 均为 12/12，未观察到差异；n=12 单轮不支持统计显著性声明，也不外推。
记录：`docs/eval-runs/compare-20261217T102426Z-qwen-plus.json`。

### 3.2 仓库历史记录（本机未重跑）

- `--cross-task`：24 个真实任务（12 dev + 12 holdout）× R 轮 × 2 臂，默认 R=2 共 96 次，
  按预注册计划做配对置换检验、bootstrap CI 与 ±15 pp 边际等价性判断（2026-12-15 记录，
  `docs/eval-runs/compare-cross-20261215T041758Z-qwen-plus.json`）。
- 冒烟集 `golden.py::SMOKE_ONLY = True` 是机器可读的等级声明，冒烟分数不得当作效果结论引用。

## 4. 20 并发压测（2026-12-17，真实 uvicorn 进程）

环境：后端以真实 uvicorn 进程启动（非 ASGI 内存传输），配置 `AW_ALLOW_MOCK=true`、
`AW_BROWSER_MODE=fake`（MockProvider，无真实模型延迟）、`AW_MAX_CONCURRENT_TASKS=20`、
`AW_RATE_LIMIT_PER_MINUTE=1000`、`AW_LOG_LEVEL=WARNING`、`AW_ARTIFACTS_DIR=<临时目录>`；
命令 `.venv/Scripts/python.exe -m uvicorn --factory agent_workbench.api.main:create_app --host 127.0.0.1 --port 8010`。
压测脚本 `scripts/loadtest_fullstack.py`：`--concurrency 20 --tasks 60 --reads 200 --warmup-tasks 2 --read-warmup 20`。
每个任务 = `POST /api/v1/tasks` + `POST /api/v1/tasks/{id}/start` + 每 10 ms 轮询 `GET /api/v1/tasks/{id}`
到终态；列表读 = `GET /api/v1/tasks?limit=50`。两轮均 60/60 任务成功、200/200 读成功，服务端累计
124 个任务（含 4 个预热）全部 completed、0 failed。

| 指标 | 第 1 轮 | 第 2 轮 |
|---|---|---|
| 任务成功 | 60/60 | 60/60 |
| 任务吞吐 | 28.77 tasks/s | 28.99 tasks/s |
| 提交（create + start）P50 / P95 / P99 | 95.89 / 1477.29 / 2027.11 ms | 82.94 / 1791.04 / 2005.37 ms |
| 提交 mean | 380.74 ms | 492.95 ms |
| 端到端（到终态）P50 / P95 / P99 | 98.10 / 1478.84 / 2028.29 ms | 84.36 / 1792.36 / 2006.63 ms |
| 端到端 mean | 382.79 ms | 494.41 ms |
| 列表读 P50 / P95 / P99 | 15.52 / 22.98 / 27.61 ms | 15.75 / 24.99 / 31.56 ms |
| 列表读吞吐 | 806.77 req/s | 787.85 req/s |

口径说明：MockProvider 立即返回脚本响应，数字只量化 HTTP 层 + 状态机 + SQLite 持久化开销，
不代表真实模型延迟或线上容量。

**P95 长尾根因（已定位）**：两轮 P95（~1.5–1.8 s）远高于 P50（~90 ms）的根因是 **SQLite 单写者
锁竞争**，不是状态机或事件总线问题。对照实验（同一进程，20 并发）：

| 场景 | P50 | P95 | P99 | max |
|---|---|---|---|---|
| 纯读 `GET /api/v1/tasks` | 14.7 ms | 25.6 ms | 36.9 ms | 39.8 ms |
| 仅写 `POST /api/v1/tasks`（create） | 44.2 ms | 698.4 ms | 942.9 ms | 942.9 ms |

每个任务的 `create` + `start` 都同步执行 `INSERT … commit`（`memory/persistence.py` 的 WAL +
`busy_timeout=5000`），SQLite 写事务全局串行化，20 并发下写锁排队形成长尾；读路径无写锁，
P95 仅 ~26 ms。这是「单进程内存态 + SQLite」架构在写密集并发下的固有特性（对应
`docs/AUDIT.md` 的「不可横向扩展」项），并非缺陷；若要消除写长尾，需换 PostgreSQL（多写者）
或在应用层合并批量写。

## 5. 尚未测量的项

- **`--cross-task` 96 次统计验证本机重跑**：耗时较长，本次未重跑，仅保留 2026-12-15 记录。
- **前端 Playwright 端到端**：Vitest 单测已跑通（见 §1）；浏览器 E2E 套件本机未复跑。
