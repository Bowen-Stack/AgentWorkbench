# LangGraph 编排实现对照预注册（2026-12-16，结果未见时写定）

> 本文件在运行 LangGraph 对照之前写定。运行后只在文末「执行记录」追加时间戳与原始记录路径，
> 不改动上面的假设、终点、检验与判定规则；实际执行与计划的偏差写在「偏差」一节。

## 1. 要回答的问题

S4 §6.3 / §8.2 L1：AgentWorkbench 自研 `Supervisor` / `AgentRunner` 之外，做一份**真实**
LangGraph `StateGraph` 对照编排，在同一评测集、同模型、同工具、同输入、同预算、同评分下
多次运行，回答两件事：

1. 只替换 Supervisor 编排实现（命令式循环 → StateGraph 节点 + 条件边）时，任务成功率是否改变？
2. 两臂在 tokens / steps / wall_s 上的过程量差异与可复现性如何？

**不回答**：LangGraph 是否「更好」；是否可外推到本任务集之外。

## 2. 两臂（唯一变量：编排实现）

| 项 | `custom` 臂 | `langgraph` 臂 |
|---|---|---|
| 编排器 | `agents/supervisor.py::Supervisor`（命令式循环） | `agents/langgraph_supervisor.py::LangGraphSupervisor`（`StateGraph`：begin → plan → dispatch → aggregate → review → (revise → review)* → finalize，条件边决定修订/定稿） |
| 语义步骤 | `agents/supervisor_ops.py`（提示词 / 规划重试 / 聚合 / 修订 / 引用回访 / 记忆 / 记账） | 同一份 `supervisor_ops` 函数 |
| Workers | 同一 `Researcher` / `Coder` + 同一 `AgentRunner` 工具循环 | 同一 |
| 工具集 | `default_registry`（fake 浏览器按 `pages` 伺服原文） | 同一 |
| 质量轴 | `eval/quality.py::DeterministicReviewer` | 同一 |
| 判分 | `task_success = 执行完成 && 确定性质量轴通过 && 引用全部可核验且每个必引来源 URL 已核验` | 同一 |
| 模型 / base_url | 同一配置（qwen-plus / DashScope 兼容端点），逐臂记录 | 同一配置 |
| `tool_protocol` | `native`（生产默认，两臂相同；不再是本轮变量） | `native` |
| `max_steps` / `budget_tokens` | 24 / 120 000 | 同一 |
| `browser_max_content_chars` / `tool_result_max_chars` | 30 000 / 8 000 | 同一 |
| `review_max_rounds` | 2 | 同一 |
| temperature | 未暴露（`openai_compat` 不发送该字段，两臂同一默认值） | 同一 |

**两臂共用同一份步骤函数**，因此提示词、动作序列、重试、工具回访完全一致；若两臂出现
tokens/steps 差异，只能来自 LLM 返回 usage 的非确定性，需在报告中如实说明。

## 3. 任务集、采样与运行条件

| 项 | 值 |
|---|---|
| 任务集 | 24 个真实任务（12 dev `t01–t12` + 12 holdout `x01–x12`，与 `--cross-task` 相同，不改题、不改关键词） |
| 轮次 | `R = 2`，每任务每臂每轮一次：24 × 2 × 2 = **96 次运行** |
| 臂顺序 | 每个（轮次, 任务）内两臂顺序由固定种子 `20261216` 随机化并记入 `pairOrder`；配对按（任务, 轮次） |
| 任务并行 | `task_parallelism = 2`（任务内两臂串行紧随） |
| 异常处理 | 单次运行异常记为 `taskSuccess=false`、`qualityStatus=not_evaluated`、`runError` 写明类型；计入分母不剔除 |

## 4. 终点与统计检验（α = 0.05，双侧）

### 4.1 主终点：`task_success`（二进制，确定性判据）

分析单位 = 任务（n=24）。任务 t：`p_arm(t) = 该臂 2 轮中 task_success 为真的比例`，
`d_t = p_langgraph(t) − p_custom(t)`。

| 检验 | 规则 |
|---|---|
| 主检验：任务级配对符号翻转置换 | 统计量 = `mean(d_t)`；n=24 > 14，用种子 `20261215`（沿用既有统计种子）50,000 次 Monte Carlo 符号翻转；差异全 0 时置换退化、p=1。 |
| 交叉核对：任务级精确符号检验 | 数 `d_t>0` 与 `d_t<0`（平局剔除），双侧精确二项 p。 |
| 效应量与区间 | `mean(d_t)`；任务级 bootstrap 95% CI（10,000 次，种子 `20261215`）。 |
| 敏感性：精确 McNemar | 48 个（任务, 轮次）配对的双侧精确二项 p，只作敏感性。 |

判定：主检验 `p < 0.05` → 「观察到显著差异（方向、效应量、CI）」；否则 → 「未观察到显著差异」。
**不写**「A 优于 B」「更好」「显著提升」。

### 4.2 等价性（仅在主检验不显著时报告）

边际 ±15pp；任务级不一致率（任一轮 `task_success` 两臂不同）的 Clopper–Pearson 精确 95% 单侧上界
`U < 0.15` → 「在 ±15pp 边际内等价成立」，否则「等价未确立」。等价成立 ≠ 两臂相同。

### 4.3 次要终点

| 指标 | 检验 | 多重性 |
|---|---|---|
| `tokens` | 任务级配对符号翻转置换（同上）+ bootstrap 95% CI | 与 `steps` 组成 2 项检验族，Holm 校正 |
| `steps` | 同上 | 同上 |
| `wall_s` | 只报中位差与 bootstrap 95% CI，不做显著性检验 | 不进入检验族 |

`citationsVerified/citationsTotal`、`judgeMean`、`reviewRounds` 只做描述性汇总；`judge` 不参与任何检验或结论。

### 4.4 分划分报告

主分析用全部 24 任务；`dev`（n=12）与 `holdout`（n=12）各重复 4.1–4.2 的同类检验，标注「探索性亚组」，
不作多重性校正、不单独下结论。

## 5. 结论措辞规则

必须同时带：任务集（24 = 12 dev + 12 holdout）、轮次（2 轮）、条件（同模型/同工具/同输入/同预算、
确定性质量轴）、变量（编排实现 `custom` vs `langgraph`）。禁止「A 优于 B」「更好」「显著提升」
「证明等价」；不得把 tokens/steps 的显著差异写成质量差异。

## 6. 停止规则与偏差

- 只跑这一批（96 次运行），看完结果不追加轮次、不增删任务、不改检验。
- 任何执行偏差（重试、缺轮、并发调整、依赖版本变化）写入报告 `deviations` 字段与文末「偏差」节。
- `langgraph` 版本不属于项目原锁文件依赖：本轮使用在 AgentWorkbench venv 中安装的 `langgraph 1.3.3`
  （`langchain-core 1.9.5`、`langgraph-checkpoint 4.4.0`），逐臂记录在报告的 `conditions` 中。

## 7. 执行记录

### 7.1 状态与环境

- 完成时间：2026-12-16 17:11（本地）；运行 96 次（24 任务 × 2 轮 × 2 臂），耗时约 62 分钟，
  `runErrors=[]`、`deviations=[]`，与预注册一致，未追加轮次、未改检验。
- 原始记录：`artifacts/langgraph-compare-20261216-160906-770004/comparison.json`
  （现场，含 `runs` 96 条逐次明细、`stats`、`conditions`、`conclusion.wording`）；
  可入库副本 `docs/eval-runs/compare-langgraph-20261216T091101Z-qwen-plus.json`。
  控制台摘要 `logs/langgraph-compare-20261216.log`（大量调试行为 researcher 流式事件）。
- 锁定条件与两臂：`tool_protocol=native`、模型 `qwen-plus`、`browser_mode=playwright`、
  `task_parallelism=2`、`max_steps=24`、`budget_tokens=120000`、`review_max_rounds=2`、
  `temperature` 未暴露；两臂都记录 `langgraph_version=1.3.3`（对比实现侧运行时版本）。
  共享 `agents/supervisor_ops.py`；唯一变量是 `Supervisor`（命令式）vs `LangGraphSupervisor`（StateGraph）。

### 7.2 主终点与次终点

| 指标 | custom | langgraph | 差 / 检验 |
|---|---|---|---|
| `taskSuccess`（全样本 48 次/臂） | 47/48 | 47/48 | 任务级均值差 0.0000；置换 p=1.0000；bootstrap CI [0,0] |
| `taskSuccess`（dev / holdout） | 23/24 · 24/24 | 23/24 · 24/24 | 失败点相同（t04 第 2 轮，见下） |
| 精确符号检验（24 任务） | — | — | 0 胜 / 0 负 / 24 平，p=1.0 |
| 精确 McNemar（48 配对，敏感性） | — | — | 两臂都过 47、都败 1，b=c=0，p=1.0 |
| 等价性（任务级不一致率上界） | — | — | 0/24 不一致；CP 95% 上界 11.7% < 15pp → **等价成立** |
| `tokens`（48 次均值） | 12 626.3 | 11 817.6 | langgraph −808.7/次；置换 p=0.0326，Holm **p=0.0651 不显著**；CI [−1526.0, −160.9] |
| `steps`（48 次均值） | 5.00 | 4.98 | −0.02；置换 p=1.0，Holm p=1.0；CI [−0.42, 0.38] |
| `wall_s`（48 次均值） | 73.24 | 61.40 | −11.84s，CI [−36.21, +2.30]，仅描述 |
| 引用回访 / `judgeMean`（描述） | 116/116 · 0.9062 | 111/111 · 0.9896 | 回访率均 100%；judge 不参与任何推断 |

### 7.3 观察与保留判定

- **结论（按预注册模板原样）**：24 个真实任务（12 dev + 12 holdout）· 2 轮 · 2 臂，同模型/同工具/
  同输入/同预算，`task_success` 为确定性判据，变量为编排实现（custom=命令式 Supervisor，
  langgraph=StateGraph）。任务级配对符号翻转置换检验 p=1.0000（α=0.05），**未观察到显著差异**
  （均值差 +0.0000，95% CI [+0.0000, +0.0000]）；任务级不一致率 95% 上界 11.7%，
  **±15pp 边际内等价成立**。`tokens` 置换 p=0.0326、Holm p=0.0651（校正后不显著）；
  `steps` 不显著；`wall_s` 仅描述；judge 不参与推断。结论只适用于本任务集与本次运行。
- **唯一失败点（两臂同一题同一轮）**：t04（dev，API.md/ARCHITECTURE.md 的事件与 SSE 结构）第 2 轮。
  custom 臂 644.69s 后报告为空、`completed=false`、`qualityStatus=not_evaluated`；
  langgraph 臂报告有标题与部分结论，但因未覆盖全部子任务被确定性质量轴判 `failed`、
  `completed=true`。两臂都没有 `runError`（不是崩溃），计入分母未剔除。
  这题也解释了 wall_s 的巨大 CI（custom 最大值 644.69s，langgraph 最大 95.05s）。
- **观察到的差异（不当成结论）**：judgeMean 在 langgraph 臂更高（0.9896 vs 0.9062），
  但 judge 只作参考、且同任务两轮的 judge 本身有波动（t01 两臂 0.5 vs 1.0），
  不能据此说"图实现质量更好"。`tokens` 原始 p=0.0326 看起来有利，Holm 校正后不显著，
  因此**不写"更省成本"**；若要证实成本差异，需要重新预注册更大样本。
- **保留判定**：按预注册回退规则——未观察到质量显著差异、成本差异经校正不显著，
  **不替换**生产命令式 `Supervisor`；LangGraph 实现作为可回滚对照保留在仓库，
  取舍分析见 `docs/02-design/langgraph-adoption.md`。没有因为"用了框架"就把它切进主链路。

### 7.4 边界

- 零不一致时 bootstrap CI 退化为 [0,0]，不确定性由 CP 上界 11.7% 表达；±15pp 是宽边际，
  等价成立不等于两臂逐次相同。24 任务全部来自本仓库文档/源码，输入离线伺服；
  不外推到公网任务或其他任务族。
- `langgraph` 版本 1.3.3 不在原锁文件内；升级版本后本结论失效，需重跑对照。
- 本图未接 LangGraph checkpointer、未把 worker 工具循环/审批门控搬进图；
  这些取舍在 `docs/02-design/langgraph-adoption.md` §2–§3 说明，不由本对照背书。
