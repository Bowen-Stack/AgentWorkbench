# LangGraph 对照实现的取舍（S4 §6.3 / §8.2）

> 本文只记录**已经写进代码并跑过测试**的实现边界。是否保留由同条件对照结果决定，
> 结论写入 `docs/eval-runs/protocol-langgraph-20261216.md` §7 与 `docs/EVAL.md` §3.6；
> 本文不预先替结果说话。

## 1. 做了什么

- 新增 `src/agent_workbench/agents/langgraph_supervisor.py`：用真实 `langgraph.graph.StateGraph`
  表达 Supervisor 编排层，7 个节点：`begin → plan → dispatch → aggregate → review →
  (revise → review | finalize) → END`；`review` 后走条件边，评审通过或达到
  `review_max_rounds` 收口，否则回到 `revise`。
- 把两套编排共用的语义步骤抽到 `agents/supervisor_ops.py`（规划重试、派发后汇总、修订、
  引用回访、记忆注入/持久化、统一失败收尾）。自研 `Supervisor` 改为委托这些原语，
  **命令式基线保留、行为不变**；两臂唯一变量是"编排驱动"：
  `for`/`while` 循环 vs StateGraph 节点与条件边。
- `eval/runner.py::run_case` 增加 `supervisor_cls` 注入点；`eval/langgraph_compare.py`
  复用 S3 的 `cross_task` 统计函数与主检验流程，跑 24 个真实任务 × 2 轮 × 2 臂。

## 2. 状态管理取舍

| 维度 | 自研 `Supervisor` | `LangGraphSupervisor` |
|---|---|---|
| 控制流表示 | Python 命令式循环，读代码顺序即执行顺序 | 显式节点/边，评审回路在图上可见 |
| 状态载体 | 只有业务 `State` | `SupervisorGraphState`：`state` 是共享业务状态，`draft/review_round/approved/comments` 是图内纯数据 |
| 单测可验证性 | 通过事件序列验证 | 可额外断言 `graph.get_graph().nodes` 拓扑与节点跳转 |
| 失败收尾 | `RunContext.guard` | 同样在 `run()` 外包 `ctx.guard`，没把错误语义搬进图 |

实测等价性：`backend/tests/test_langgraph_supervisor.py` 三个用例分别验证
"完整研究链 / 评审修订回路 / 失败路径"的 **State 签名、事件序列、provider 请求序列**一致，
并断言图节点拓扑存在。语义等价是"同一份 ops + 同一边界"的结果，不是靠调参凑出来的。

代价：多了一层 `TypedDict` 状态与图对象，节点间传数据要显式 return 字典；
本项目的编排层只有 7 个节点、一个回路，图的表达力优势有限——真正收益要在评审回路被频繁
改写、或要可视化/断点调试时才显现。

## 3. 中断（interrupt）与检查点的边界

- **没有**把 `ApprovalGate` 改成本图的 `interrupt()`：审批发生在 worker 的工具循环内部，
  语义是 Future + 超时；把它改成节点边界 interrupt 要重写 `AgentRunner`，属于另一个改动面，
  也会让对照变量不再唯一。两臂的审批门控完全相同。
- **没有**给本图接 LangGraph checkpointer：项目已有自己的 `CheckpointStore`（`_save` 调用），
  双写会制造两个真相。图的重入是"一次 `ainvoke` 跑完编排层"，不宣称节点级可恢复。
- 相对地，DocQA 的 Agentic RAG 闭环确实用了 LangGraph `interrupt`（人工复核不足证据），
  那是另一条链路、另一个项目，不因为都叫 LangGraph 就混为一谈。

## 4. 可观测性取舍

- 事件总线、trace、token 计量、质量轴、判分都留在项目自己的实现里；图节点不单独发一套
  LangGraph 事件。好处是同一评测口径可以直接对比；代价是图的执行轨迹在项目管理界面上
  不会自动呈现为节点时间线，只能靠 `get_graph()` 拓扑 + 既有事件序列还原。
- `supervisor_ops` 是两臂共享的语义层，任何改动都会同时影响两臂——这正是对照有效的条件，
  但也意味着它必须像产品代码一样被测试，而不是"实验胶水"。

## 5. 保留/回退规则（预注册）

- 预注册文档：`docs/eval-runs/protocol-langgraph-20261216.md`（结果未见前写定）。
- 主终点：24 任务级 `task_success` 配对符号翻转置换检验；等价性用不一致率 CP 上界 < 15pp。
  次终点：`tokens` / `steps` 置换 + Holm；`wall_s` 只描述。dev/holdout 仅探索性亚组。
- 结果若"未观察到差异且成本不低"→ 不替换生产 `Supervisor`，对照实现作为可回滚的选择留在仓库；
  若有明确收益→ 再单独立项切换，并在同一评测口径下复测。任何结论不得写成"证明等价"或
  "LangGraph 更好"，因为样本、任务域与等价边际都有边界。
