# CHANGELOG

## 2026-11-26 · P0 止血完成（复检记录）

基线：AUDIT.md 2026-11-26 深度体检（85 项）。本阶段关闭 P0 全部 15 项 + 门禁提前项 1 项。

### 关闭条目

HYG-01（git 基线 + 私有仓库 ybw0405-study/AgentWorkbench）、HYG-02（LICENSE MIT/袁博文 + CI 恢复）、
DEP-01（vite 8.3.8 / plugin-react 6.3.0 / react-router-dom 7.18.7，npm audit 4→0）、
REL-01、REL-02、REL-04、REL-05、SEC-01、SEC-02、SEC-03、SEC-04、SEC-07、FUNC-03、FUNC-06、FUNC-09；
门禁提前：FUNC-08 的 goal 上限（32k，探针 P20）。

### 复检结果（对照 AUDIT 附录 A / 附录 B）

- `pytest backend/tests -q`：**84 通过 / 1 跳过**（基线 58/1；新增 26 个回归用例）。
- `ruff check backend`：0 错误。
- `cd frontend && npm test`：**6 通过**（Vitest 基建于本阶段建立）；`npm run typecheck`、`npm run build` 通过；`npm audit` 0。
- `python docs/audit/probes.py`：P1/P2/P3/P4/P7/P8/P8b/P13/P20 全部变为已拦截/已拒绝/到达终态；
  P11 兄弟 worker 被取消、终态后无事件；P5/P6/P9/P10/P16/P17/P19 维持基线（属 P1/P2）。
- GitHub CI：backend（含 docker 禁网用例实际执行）与 frontend（typecheck/test/build）均通过。
- 浏览器实测：看板空状态无假数据；mock research 任务全链路 18 事件 → 真实统计 100% 成功率。

### 已知残留（不阻塞 P0 出口）

- 主分支保护：私有仓库在 GitHub Free 计划下不可用分支保护/ruleset，转公开或升级后启用（HYG-01 残留）。
- CDP URL 策略存在 DNS rebinding TOCTOU 残留风险（P2 加固候选）。
- `asyncio.to_thread` 中的 Docker 调用不随协程取消中断（跑到自身超时）。
- 丢失的六份文档已按 P0 后代码重建（PLAN 为重建版，原计划书若找回应替换）。

### 门禁基线更新（ROADMAP 第 8 节）

后端测试 ≥68 通过 → 实测 84；前端"无写死遥测"守护测试已建立；npm audit 0；CI 可用。