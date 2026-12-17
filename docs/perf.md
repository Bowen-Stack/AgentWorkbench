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
| 前端单测 | Vitest 91 passed（11 files，约 33 s） | `npm test` |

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

## 4. 尚未测量的项

- **20 并发压测**：限流与全局并发上限已有单测覆盖（`test_task_mutation_rate_limit_returns_429`、
  `test_global_task_concurrency_is_bounded`），但未用 locust / k6 对真实 uvicorn 进程做端到端压测。
- **`--cross-task` 96 次统计验证本机重跑**：耗时较长，本次未重跑，仅保留 2026-12-15 记录。
- **前端 Playwright 端到端**：Vitest 单测已跑通（见 §1）；浏览器 E2E 套件本机未复跑。
