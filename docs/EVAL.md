# 评测口径（EVAL）

> 本文是 AgentWorkbench 评测的单一事实源。回答三个问题：现在有哪几档评测、每档能得出什么结论、
> 哪些说法是禁止的。

## 1. 四档评测，等级不同

| 档位 | 入口 | 输入 | 结论范围 |
|---|---|---|---|
| **冒烟（smoke）** | `python -m agent_workbench.eval` | 5 个手写 fixture 网页（`eval/golden.py`） | 只证明「调度 → 抓取 → 评审 → 引用回访」链路通 |
| **真模型冒烟** | `python -m agent_workbench.eval --nightly` | 同上 5 个 fixture + 真模型 + INJ-05 | 只证明真模型能走通这条链路，仍是冒烟 |
| **真实任务对照** | `python -m agent_workbench.eval --compare` | 12 个真实任务，输入是仓库文档原文（sha256 留档） | 质量轴为确定性判据；可对 `task_success` 差异下**限定范围**的同条件结论，不做统计显著性/泛化声明，不做通过/失败 |
| **跨任务验证（统计推断）** | `python -m agent_workbench.eval --cross-task [--rounds R]` | 24 个真实任务（12 dev + 12 holdout）× R 轮 × 2 臂 = 96 次（默认 R=2） | 按预注册计划做配对置换检验、bootstrap CI 与 ±15pp 边际的等价性判断；可下统计检验结论，仍不做通过/失败、不外推到本任务集之外 |

冒烟集的 `golden.py::SMOKE_ONLY = True` 是机器可读的等级声明。任何报告引用冒烟分数，
必须同时标注「冒烟，不代表模型能力」。

## 2. 为什么冒烟集不能当效果结论

那 5 个页面是为评测手写的（`_TRENDS_PAGE` 等常量），句子长度、结构、主题都与真实网页不同；
任务答案的关键词直接写在页面里，检索难度接近零。它适合回答「管线还在吗」，
不适合回答「这版比上版好吗」。历史上把它当门禁是合理的（防回归），
把它当效果证据是错的——这条口径在此固定。

## 3. 真实任务对照的设计

### 3.1 任务与输入

12 个任务（`eval/compare.py::REAL_TASKS`），覆盖架构、安全、配置、接口、评测、路线图、
文档体系、沙箱、测试约定、部署、可观测性、已知限制十二个主题。每个任务的输入是
仓库内真实文档的**原文**：逐字读取后仅加 HTML 外壳（`<pre>` 包裹），不改一个字符；
`source_meta` 记录路径、URL、sha256 与字符数，测试 `test_pages_contain_the_source_verbatim`
强制这一点。

### 3.2 锁定的条件

| 条件 | 值 | 说明 |
|---|---|---|
| 变量 | `tool_protocol`（`native` / `json`） | 两臂唯一不同处 |
| 模型 / base_url | 同一配置 | 报告 `conditions` 逐臂记录 |
| 工具集 | `default_registry`，浏览器按 `pages` 伺服 | 两臂同一 registry 构造路径 |
| 输入 | 同 12 份原文，sha256 一致 | 见 `inputs` |
| `max_steps` | 24 | `LOCKED` |
| `budget_tokens` | 120 000 | `LOCKED` |
| `browser_max_content_chars` | 30 000 | `LOCKED` |
| 质量轴 | `DeterministicReviewer`：必答要素关键词 / 必引来源摘录与 URL / 报告含标题 | `LOCKED["quality_axis"]` |
| judge | 同一 `LLMJudge` 与同一 `RUBRIC`，**只作低可信交叉参考，不参与 `task_success`/门禁** | `LOCKED["judge_rubric"]`、`LOCKED["judge_role"]` |
| temperature | **未暴露** | `openai_compat` 不发送该字段，两臂取同一默认值；报告如实写「未暴露」，不写「已设为 0」 |

### 3.3 结论措辞

`WORDING` 固定为：

> 同条件对照结论（限定范围）：n=12 单轮、同模型/同工具/同输入/同预算；`task_success` 的执行、质量、引用
> 三项均为确定性判据（质量轴已由同源 Reviewer 换成机械判据），不依赖同源 judge。结论只适用于本任务集
> 与本次运行，n=12 单轮不支持统计显著性或跨任务泛化。

这段措辞只约束 `--compare`（12 任务单轮）。统计推断走 `--cross-task`，它有独立生成的措辞
（见 §3.5），两者记录不得混引：不能拿 `--cross-task` 的 p 值去给 `--compare` 的单轮结果加显著性，
也不能把 `--compare` 的 12/12 说成跨任务验证。

对照**不产出通过/失败**，`--compare` 退出码恒为 0（无密钥/配置不满足时为 2）。
禁止说法：「A 优于 B」「协议 B 更好」「显著提升」「可泛化到其他任务」。
允许说法：「在本次 12 个任务、单轮、同条件下，两臂 `task_success` 均为 12/12，未观察到差异；
`task_success` 三项均为确定性判据，不依赖同源 judge」——必须同时带上集/轮次/条件限定。

### 3.4 两轮结果对照（口径变化如何改变结论）

| 轮次 | 质量轴 | native `taskSuccess` | json `taskSuccess` | 可下的结论 |
|---|---|---|---|---|
| 2026-12-14 | 同源 LLM `Reviewer` | 8/12 | 11/12 | 只能写「观察到差异」，且 `judgeMean` 反向（0.8333 vs 0.7500） |
| 2026-12-15 | `DeterministicReviewer` | 12/12 | 12/12 | 同条件对照结论：本次两臂 `task_success` **无差异**；引用回访均 100% |
| 2026-12-17 | `DeterministicReviewer` | 12/12 | 12/12 | 复测结论同上：两臂 `task_success` 无差异；tokens 183161 vs 194587（+6.2%），steps 58 vs 70，引用回访 100% |
| 2026-12-18 | `DeterministicReviewer` | 10/12 | 4/12 | 换模型 `deepseek-chat`（`api.deepseek.com/v1`）单轮：native 明显高于 json；两臂 `runErrors` 为空，`replans=0`（`replanMaxRounds=0`），见下方记录 |

2026-12-15 轮记录：`docs/eval-runs/compare-20261215T030210Z-qwen-plus.json`（现场
`artifacts/compare-20261215-103010-317661/`，耗时 32m03s，24 次运行，`runErrors` 两臂为空）。

2026-12-17 轮记录：`docs/eval-runs/compare-20261217T102426Z-qwen-plus.json`（现场
`artifacts/compare-20261217-182426-189171/`，DashScope `qwen-plus`，耗时约 34 分钟，24 次运行，
`runErrors` 两臂为空）。两臂 `task_success` 12/12、`qualityPassed` 12/12、引用回访 100%
（native 36/36 = json 31/31）；过程量：tokens 183161 vs 194587（+11 426，+6.2%）、steps 58 vs 70（+12）、
任务墙钟合计 799.27 s vs 831.35 s（+32.08 s）；`judgeMean` 0.9167 vs 0.9167（仅参考）。

- `taskSuccess` 两臂 12/12、`qualityPassed` 12/12、引用回访 native 36/36 = json 32/32 = 100%。
- 差异只在过程量：tokens native 182 724 vs json 196 201（json +13 477，+7.4%）；steps 58 vs 77（+19）；
  wall 820.8s vs 746.49s（json −74.31s）。单轮墙钟受网络与并发影响，只记录不作结论。
- `reviewRounds`：native `t04`、`t07` 第一轮确定性判据未通过、按缺口意见修订后第二轮通过；json 全部 1 轮通过。
  这是确定性判据确实在起作用、且反馈可执行的证据。
- `judgeMean`：native 1.0 vs json 0.9167（仅参考）。json `t01` judge 给 0.0：其理由是报告自述
  `docs/ARCHITECTURE.md` 未能获取（`FileNotFoundError`）。核查 trace：该 URL 的 `browser.fetch_page`
  实际成功返回页面正文，任务引用回访也 2/2 通过；报告却写了「文件缺失」，属于报告自相矛盾。
  **确定性质量轴放行了这份报告**，因为它只查必答关键词 / 必引来源摘录与 URL / 标题——这是 §6 第 6 条
  「只判契约要素、不判语义正确性」的实测反例，如实留档。
- **结论变化**：首轮 8/12 vs 11/12 的差距来自同源 LLM Reviewer 的主观 `approved`；换成确定性判据后
  两臂均 12/12。旧差异不能读成「确定性质量」的差异，也不能用于支持「哪一臂更好」；新口径结论仅是
  「本次 12 任务、单轮、同条件下两臂在 `task_success` 上未观察到差异」。

2026-12-18 轮记录：`docs/eval-runs/compare-20261218T102420Z-deepseek-chat.json`（现场
`artifacts/compare-20261218-180420-479794/`），模型 `deepseek-chat`（`https://api.deepseek.com/v1`，
与 12-15/12-17 的 `qwen-plus` 不同，不可与其直接横比），单轮 24 次运行，两臂 `runErrors` 为空；
`replanMaxRounds=0`（受限重规划默认关闭，报告已接入 `summaries.*.replans` / `perTask.*.replans` 字段）。
- 汇总：native `taskSuccess` 10/12（`qualityPassed` 10/12，tokens 604 463，steps 22，墙钟 162.58 s）、
  json 4/12（`qualityPassed` 4/12，tokens 136 777，steps 25，墙钟 193.45 s）；`judgeMean` 0.8333 vs 0.5（仅参考）。
- 差值（json − native）：`taskSuccessRate` -0.5、`tokens` -467 686、`steps` +3、`wallS` +30.87；
  结论按 `WORDING` 只写「本次 12 任务、单轮、同条件下观察到 native 臂 task_success 更高」，
  不外推到其它模型/任务集，也不写成「native 协议更好」。
- 与 12-15/12-17 同模型（qwen-plus）轮次两臂均 12/12 的差异提示：`json` 协议对模型能力更敏感；
  该判断来自跨模型单轮观察，样本不足以做显著性结论，仅如实留档。

### 3.5 跨任务验证与统计推断（2026-12-15，`--cross-task`）

`--compare` 的 n=12 单轮被明确限定为「不支持统计显著性」。补法是**先预注册、再运行**的
`--cross-task`（`eval/cross_task.py` + `eval/cross_tasks.py` + `eval/stats.py`）：

- **预注册**：`docs/eval-runs/protocol-cross-task-20261215.md` 在运行前写定假设、终点、检验、
  等价边际与判定规则；看完结果不追加轮次、不增删任务、不改检验。实际执行 `deviations=[]`。
- **任务集 24 个真实任务**：原 12 个 `dev`（`compare.py::REAL_TASKS`，t01–t12）+ 新增 12 个
  `holdout`（`cross_tasks.py::HOLDOUT_TASKS`，x01–x12，来自 `CHANGELOG.md`、`docs/EVAL.md`、
  `docs/AUDIT.md`、`docs/ROADMAP.md` 与 `src/agent_workbench/**` 源码原文）；留出任务此前未参与
  任何对照，输入仍逐字原文 + sha256 留档。
- **采样**：24 任务 × 2 轮 × 2 臂 = 96 次运行；每个（轮次, 任务）内两臂顺序由种子 `20261215`
  随机化并记录 `pairOrder`；`task_parallelism=2`（任务级并发，两臂同条件）；其余条件与
  `--compare` 相同（确定性质量轴、同一模型/工具/输入/预算/步数上限）。单次异常记为失败计入分母。
- **主检验（`task_success`）**：任务级配对符号翻转置换（n=24，50,000 次 Monte Carlo，
  种子 `20261215`；n≤14 时精确枚举）+ 精确符号检验交叉核对 + 任务级整群 bootstrap 95% CI；
  精确 McNemar（48 配对）只作敏感性（同任务两轮可能相关）。
- **等价性**：任务级不一致率（2 轮中任一轮两臂 `task_success` 不同）的 Clopper-Pearson
  95% 单侧上界 < 15pp 边际。预注册边际 15pp 的理由：n=24、零不一致时上界为 11.7%，
  10pp 边际在该样本量下即使零不一致也不可能通过。
- **次要终点**：`tokens` / `steps` 任务级置换 + Holm 校正；`wall_s` 只报中位差与 CI、不做检验。
- **judge**：`judgeMean` 只描述，不参与任何检验或结论。探索性亚组 dev / holdout 用同类检验但
  不单独下结论。

**结果**（`docs/eval-runs/compare-cross-20261215T041758Z-qwen-plus.json`；现场
`artifacts/cross-20261215-111941-719790/`；96 次运行，58m19s，`runErrors=0`）：

| 指标 | native | json | 差 / 检验 |
|---|---|---|---|
| `taskSuccess`（全样本 48 次/臂） | 46/48 | 46/48 | 任务级均值差 0.0000；置换 p=1.0000 |
| `taskSuccess`（dev / holdout） | 24/24 · 22/24 | 24/24 · 22/24 | 两臂失败点相同（x07 r1、x08 r2） |
| 精确符号检验（n=24 任务） | — | — | 0 胜 / 0 负 / 24 平，p=1.0 |
| 精确 McNemar（48 配对，敏感性） | — | — | b=0、c=0、两臂都过 46、都败 2，p=1.0 |
| 等价性（任务级不一致率上界） | — | — | 0/24 不一致任务；CP 上界 11.7% < 15pp → 等价成立 |
| `tokens`（48 次均值） | 11 809.8 | 13 986.6 | +2 176.7（95% CI [731.1, 3933.2]）；置换 p=0.0081，Holm p=0.0081（显著，json 更多） |
| `steps`（48 次均值） | 5.25 | 6.19 | +0.94（95% CI [0.42, 1.48]）；置换 p=0.0025，Holm p=0.0050（显著，json 更多） |
| `wall_s`（48 次均值） | 63.41 | 62.23 | -1.2s（95% CI [-5.9, +3.1]），仅描述 |
| 引用回访（描述） | 109/109 | 112/112 | 均 100% |
| `judgeMean`（描述） | 0.9479 | 0.9583 | 不参与推断 |

- **结论（按预注册模板）**：24 个真实任务（12 dev + 12 holdout）· 2 轮 · 2 臂，同模型/同工具/
  同输入/同预算，`task_success` 为确定性判据；任务级配对符号翻转置换检验 p=1.0000（α=0.05），
  **未观察到显著差异**；任务级不一致率 95% 上界 11.7%，**±15pp 边际内等价成立**；
  `tokens`、`steps` 经 Holm 校正后显著高于 native（json 成本更高）；`wall_s` 仅描述；
  judge 不参与推断。结论只适用于本任务集与本次运行。
- **失败点**：两臂各 2 个失败且位置相同——x07 第 1 轮两臂报告缺字面关键词 `loopback`
  （内容讲了回环但未出现该英文串，第 2 轮两臂均通过）；x08 第 2 轮两臂模型把来源 URL 截成
  `https://aw-eval.local/src/a` 导致抓取失败、0 引用（质量轴与 judge 均判失败，第 1 轮两臂均通过）。
  计入分母未剔除；同时暴露机械关键词判据对同义表述偏严。
- **探索性亚组（不作单独结论）**：dev 与 holdout 的任务级成功率差均为 0；但 n=12 时零不一致
  的 CP 上界为 22.1% > 15pp → **亚组等价未确立**。tokens/steps 的差异主要来自 dev
  （tokens +3640、steps +1.25，Holm p=0.035），holdout 不显著（Holm p=0.3125）。
- **读法限制**：零不一致时任务级 bootstrap CI 退化为 [0,0]，不能读成「零不确定性」；
  不确定性由不一致率 CP 上界（11.7%）表达。±15pp 是宽边际，等价成立不等于两臂相同；
  `wall_s` 受任务级并发与网络影响；结论不外推到公网或其他任务族。`--cross-task` 的并发
  （`task_parallelism=2`）与 `--compare` 串行不同，两次的 wall 不可横比。

### 3.6 编排实现对照：命令式 Supervisor vs LangGraph（2026-12-16，`--langgraph-compare`）

§3.5 的变量是工具协议（`native` vs `json`）；这一档的变量是**编排实现**本身：
`custom = Supervisor`（命令式循环）vs `langgraph = LangGraphSupervisor`（真实 `StateGraph`，7 节点 + 评审条件边）。
两套实现共用 `agents/supervisor_ops.py` 的语义步骤，worker / 工具 / 判分完全不动，
因此模型的调用序列在语义层可比，而不是换了一个框架同时换了一批条件。

- **预注册**：`docs/eval-runs/protocol-langgraph-20261216.md` 在跑之前写定终点、检验、边际与措辞规则。
  实际 24 任务（12 dev + 12 holdout）× 2 轮 × 2 臂 = 96 次运行，`runErrors=[]`、`deviations=[]`，
  `task_parallelism=2`、`tool_protocol=native`、`langgraph 1.3.3`，耗时约 62 分钟。
- **主终点**：任务级配对符号翻转置换（50,000 次 MC，种子 20261215）+ 精确符号/McNemar 交叉核对；
  等价边际 ±15pp（任务级不一致率 CP 上界）。次终点 tokens/steps 置换 + Holm；wallS 仅描述。
- **结果**（`docs/eval-runs/compare-langgraph-20261216T091101Z-qwen-plus.json`）：

| 指标 | custom | langgraph | 差 / 检验 |
|---|---|---|---|
| `taskSuccess`（48 次/臂） | 47/48 | 47/48 | 均值差 0.0000；置换 p=1.0000 |
| `taskSuccess`（dev / holdout） | 23/24 · 24/24 | 23/24 · 24/24 | 同一失败点 t04 第 2 轮 |
| 精确符号 / McNemar | — | — | 0 胜 0 负 24 平，p=1.0；b=c=0，p=1.0 |
| 等价性 | — | — | 0/24 不一致；CP 上界 11.7% < 15pp → 等价成立 |
| `tokens`（均值） | 12 626.3 | 11 817.6 | −808.7；置换 p=0.0326，Holm p=0.0651（不显著） |
| `steps`（均值） | 5.00 | 4.98 | −0.02；Holm p=1.0 |
| `wall_s`（均值） | 73.24 | 61.40 | −11.84s，CI [−36.21, +2.30]，仅描述 |
| `judgeMean`（描述） | 0.9062 | 0.9896 | 不参与推断 |

- **结论（限定范围）**：24 个真实任务 · 2 轮 · 2 臂，同模型/同工具/同输入/同预算，`task_success` 为
  确定性判据，变量为编排实现；主检验 p=1.0000，**未观察到显著差异**；±15pp 边际内**等价成立**。
  tokens 原始 p 显著但 Holm 校正后不显著，不写成"更省"；judge 只描述。结论不外推到公网或其他任务族。
- **失败点**：两臂都在 t04（dev，事件与 SSE 结构）第 2 轮失败：custom 空报告、
  `completed=false`、`qualityStatus=not_evaluated`（wall 644.69s）；langgraph 报告有结构但漏子任务，
  `qualityStatus=failed`。都无 `runError`，计入分母。也因此 wall_s 的 CI 很宽。
- **保留判定**：**不替换**生产 `Supervisor`；LangGraph 对照作为可回滚实现保留，
  状态管理 / interrupt / 可观测的取舍见 `docs/02-design/langgraph-adoption.md`。
  本图未接 checkpointer、未搬 worker 工具循环，不被本对照背书。

## 4. 同源 judge 的处理

### 4.1 现状（2026-12-15 起）

- **评测链路质量轴已确定性化**：`eval/runner.py::run_case` 的质量评审用
  `eval/quality.py::DeterministicReviewer`，不再调用同源 LLM `Reviewer`。
  判据只有三条：必答要素关键词齐全、必引来源有抓取摘录且 URL 保留在报告中、报告含 Markdown 标题；
  失败时把缺口写入 `comments` 交给 Supervisor 修订（最多 `review_max_rounds` 轮）。
- `task_success = 执行完成 && 确定性质量轴通过 && 引用全部可核验且每个必引来源 URL 已被核验`，
  **三项全部机械判据**，同源 judge 不参与。
- 生产运行时（非 eval 链路）仍使用 `agents/reviewer.py::Reviewer`（LLM 评审）；本次只改评测口径，
  不外推为「产品 Reviewer 已确定性化」。

### 4.2 仍存在的同源 judge

`LLMJudge` 仍由同一模型（复用 `build_provider`）打分，每任务跑一次，但**只作低可信交叉参考**，
报告字段是 `judgeMean` / `judgeReasons`，不参与 `task_success` 与任何门禁。

**禁止**只引用 `judgeMean` 下结论。实测反例（2026-12-14，`artifacts/compare-20261214-202413-650064`）：
`t07` 的 judge 给出 0.0，理由写「经核查，INDEX.md 仅含占位文本 `Welcome to aw-eval docs…`」——
实际该页是 3825 字符的真实文档，`scripts/probe_fetch.py` 可直接复现。**judge 会编造它没有抓取到的证据**。

### 4.3 口径（读结论时按可信度加权）

| 类别 | 指标 | 可信度 |
|---|---|---|
| 确定性 | 引用回访 `citationsVerified/citationsTotal`、`completed`、确定性质量轴（`qualityStatus`/`reviewRounds`）、`taskSuccess` | 高（机械判据） |
| 同源评审 | `judgeMean`、`judgeReasons` | 低（仅作交叉参考，不参与结论） |

## 5. 原始记录

- 对照现场：`artifacts/compare-<时间戳>/comparison.json`（含锁定条件、每任务两臂明细、
  judge 理由、token/步数/墙钟、运行异常），`logs/compare-<时间戳>.log` 为当次 stdout。
  注意 `artifacts/` 与 `logs/` 都在 `.gitignore` 里——现场记录不随代码走。
- 可入库副本：每次对照另存一份到 `docs/eval-runs/compare-<UTC>-<model>.json`（首轮
  `compare-20261214T130700Z-qwen-plus.json`；确定性质量轴轮 `compare-20261215T030210Z-qwen-plus.json`；
  跨任务验证轮 `compare-cross-20261215T041758Z-qwen-plus.json`），
  保证「原始记录」可追溯。
- 跨任务验证记录含 `runs`（96 条逐次原始记录：成功/失败、质量轴、引用、judge、tokens/steps/wall、
  `pairOrder`、`runError`）、`stats`（主检验/符号检验/McNemar/等价性/次要终点/探索性亚组）、
  `conclusion.wording` 与 `deviations`；预注册计划在 `docs/eval-runs/protocol-cross-task-20261215.md`。
- 实现对照轮现场 `artifacts/langgraph-compare-<时间戳>/comparison.json`，可入库副本
  `docs/eval-runs/compare-langgraph-20261216T091101Z-qwen-plus.json`（96 条 runs + stats + `conditions`
  含两臂类名与 langgraph 版本）；预注册 `docs/eval-runs/protocol-langgraph-20261216.md`。
- 单个任务异常不中断整批：记为 `completed=false`、`quality=not_evaluated`、
  `runError` 写明异常类型，计入失败而不是从样本里剔除（剔除会让成功率虚高）。
- 报告新增确定性质量轴字段：`perTask[*][arm].qualityStatus` / `reviewRounds`、顶层 `qualityReasons`；
  `locked.quality_axis` / `locked.judge_role` 固定记录质量轴与 judge 角色。

## 6. 已知限制（如实留档）

1. **语料同域**：12 个任务全部读本仓库文档，结论是「本仓库文档上的 Agent 表现」，
   不能外推到公开互联网；公网抓取鲁棒性由 `--nightly` 的 playwright 模式与 INJ-05 单独覆盖。
2. **输入是离线伺服**：页面由进程内 HTTP 外壳提供，同一份内容永远相同；这保证「同输入」，
   但也意味着不测网络抖动、反爬、动态渲染。
3. **`--compare` 仍是 n=12、单轮、无重复采样**：不做统计推断，数值差异仍可能是采样噪声；
   确定性判据去掉的是「同源评审」这一层，不是样本量限制。统计推断走 `--cross-task`
   （24 任务 × 2 轮，预注册，见 §3.5）：已做配对置换、bootstrap CI 与等价性判断，但边界仍在——
   任务同域（全部来自本仓库文档/源码）、每格仅 2 轮、等价边际宽（±15pp）、零不一致时
   bootstrap CI 退化为 [0,0]（须用不一致率 CP 上界）、亚组仅探索性。两种模式的记录不得混引。
4. **judge 同源仅作参考**：见 §4.2；`judgeMean` 不得作为结论依据。
5. **任务集只有 12 个**，覆盖 12 个主题而非 12 个难度档；没有难度分层。
6. **确定性质量轴只判契约要素，不判语义正确性**：必答关键词、来源摘录与 URL、标题都是机械判据，
   一份满足三项但事实错误的报告仍会 `qualityStatus=passed`；它解决的是「去同源」，不是「全面质量评估」。
   关键词与 URL 存在被「凑齐」的残余空间（例如罗列关键词），读结论时仍需结合 `citationsVerified`。
7. **只改评测链路**：生产 `Reviewer` 仍是同源 LLM 评审，对照结论不能外推为产品运行时的质量评审能力。
8. **跨任务对照的并发与代价**：`--cross-task` 以 `task_parallelism=2` 运行（`--compare` 为串行），
   `wall_s` 只描述、不与 `--compare` 横比；`tokens`/`steps` 的显著差异是成本差异，不是质量差异。
   机械关键词判据对同义表述偏严（x07 第 1 轮两臂均因缺字面 `loopback` 失败），是确定性质量轴
   已知边界的又一实测例。

## 7. 变更记录

| 日期 | 变更 | 证据 |
|---|---|---|
| 2026-12-14 | 建立三档口径；冒烟集显式声明 `SMOKE_ONLY`；新增 12 真实任务两臂对照骨架与 `ComparisonRefused`（无密钥/回放模式拒绝出结果） | `backend/tests/test_eval_compare.py`（11 项） |
| 2026-12-14 | 跑完首轮真实任务对照（12×2，qwen-plus，42m56s）：native `8/12`、json `11/12`；`judgeMean` 反向（0.8333 vs 0.7500）；实测到 judge 编造页面内容 | `artifacts/compare-20261214-202413-650064/comparison.json`、`logs/compare-<ts>.log`、`scripts/probe_fetch.py` |
| 2026-12-15 | 评测质量轴确定性化：`eval/quality.py::DeterministicReviewer` 替换同源 Reviewer；`task_success` 三项全机械判据；必引来源 URL 必须被核验；措辞升级为「同条件对照结论（限定范围）」 | `backend/tests/test_eval_quality.py`（14 项）、`test_eval_compare.py` |
| 2026-12-15 | 确定性质量轴重跑对照（12×2，qwen-plus，32m03s）：native `12/12`、json `12/12`，`task_success` 无差异；引用回访 36/36、32/32；tokens 182 724 vs 196 201；native 2 个任务需第 2 轮评审修订；json `t01` 报告自相矛盾却被机械判据放行（§3.4） | `docs/eval-runs/compare-20261215T030210Z-qwen-plus.json`、`logs/compare-det-<ts>.log`、`backend/tests` 全量 404 passed / 1 skipped |
| 2026-12-15 | 新增预注册跨任务验证 `--cross-task`（`eval/cross_task.py` + `cross_tasks.py` + `stats.py`）：24 真实任务（12 dev + 12 holdout）× 2 轮 × 2 臂，实测 96 次运行 58m19s、`runErrors=0`；主检验 p=1.0000 未观察到显著差异，0/24 不一致任务 → ±15pp 边际内等价成立（CP 上界 11.7%）；tokens/steps 经 Holm 校正显著更高（json 成本高）；`deviations=[]` | `docs/eval-runs/protocol-cross-task-20261215.md`、`docs/eval-runs/compare-cross-20261215T041758Z-qwen-plus.json`、`backend/tests/test_eval_stats.py`（11 项）+ `test_eval_cross_task.py`（12 项），全量 427 passed / 1 skipped |
