# ADR：AgentWorkbench 评测状态口径变更（双轴状态）

> 类型：架构决策记录（ADR）｜决策日期：2026-12-14（P0-1）｜S5 文档核对补齐：2026-12-16
> 证据：《AI Agent 工程质量最终方案 S1》§1、`docs/AUDIT.md` FUNC/QUAL 相关条目、`docs/EVAL.md`、`docs/ROADMAP.md`。

## 1. 背景与问题

早期实现在达到最大评审轮次后仍进入完成逻辑，只在报告前加 `REVIEW NOT PASSED` 字样，
把「流程跑完」（execution）和「质量合格」（quality）混成一个状态。后果：评审未通过的任务也被记为
`task_success=true`，直接污染所有对照实验的成功率基线；历史数据无法区分「跑完但没过」与「真正通过」。

## 2. 决策

拆成**双轴状态**，而不是把 `QUALITY_FAILED` 塞进执行状态枚举：

```text
execution_status : RUNNING | COMPLETED | FAILED | CANCELLED
quality_status   : NOT_EVALUATED | PASSED | FAILED | NEEDS_HUMAN_REVIEW
```

- 评审通过：`execution=COMPLETED, quality=PASSED`
- 达到最大轮次仍未通过：`execution=COMPLETED, quality=FAILED`
- 需人工介入：`quality=NEEDS_HUMAN_REVIEW`

**评测口径固定为**：`task_success = execution==COMPLETED && quality==PASSED && (citation_ok if 任务要求引用)`。
终态事件、`/result` API、评测控制台、前端质量徽标全部同步双轴；历史数据迁移把旧 `COMPLETED` 且报告带
`REVIEW NOT PASSED` 的记录显式回填 `quality=FAILED`，其余不可比较的记录标记隔离，不写「口径已变更」了事。
`task_success` 与 `quality_status` 全链路同步，golden 由 fixture 降级为冒烟，真实任务集用于任何效果结论。

## 3. 放弃了什么 / 为什么

- **放弃单状态枚举**：把 `QUALITY_FAILED` 塞进 `execution_status` 会制造组合爆炸，且无法表达
  「流程跑完了但质量不合格」——这正是污染成功率的根因。拆双轴后执行状态与质量状态正交，
  代价是所有读状态的地方都要改（终态事件、API、评测、前端徽标），迁移成本已付。
- **放弃旧的 golden fixture 充数**：5 个硬编码 fixture 只验 pipeline，不用于效果结论，降级为冒烟。
- **放弃同源 judge 单独定论**：judge 只描述，不参与任何显著性检验或结论。

## 4. 实测结论与边界

S1 已修复并留下回归用例（「评审失败 → quality=FAILED」断言），全链路与历史数据回填完成；
S3 把质量轴改为确定性判据后重跑对照（原 8/12 vs 11/12 变为两臂 12/12，见《S3》§9）；
S4 的 24×2×2 LangGraph 对照与 backend 全量 436 passed / 1 skipped 均在此口径上。

**边界**：对照结论只在 24 个本仓库任务上成立；`judge` 不参与推断；fixture 只用于冒烟、不用于效果结论；
中断/检查点深度由 DocQA 闭环验证，本图未接 checkpointer（见 `langgraph-adoption.md`）。
README/ROADMAP 曾残留「FUNC-04 收尾中」与「P0/P1/P2 全部完成」冲突，S5 已对齐为「均已关闭」。

## 5. 文件时录

`docs/EVAL.md` §3.6、`docs/ROADMAP.md` FUNC-04 条目、`docs/ROADMAP.md` 当前状态、`README.md` 当前状态段。
