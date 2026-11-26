# CHANGELOG

## 2026-11-26 · P1 夯实完成（复检记录）

关闭 P1 全部 38 项（轨道 F/C/A/B/D/E/G/H/I/J）。决策点 D1 拍板：单机单用户（ADR-0009）。

### 关闭条目

- F 质量门禁：CODE-01/02/03/04、TEST-01/02/03/04（ruff 扩展规则族 0 违规、format 进 CI、
  mypy --strict core/llm、pytest-cov 分模块门禁、respx 适配层/CLI 测试、前端 ESLint/Prettier/Vitest/e2e、
  CI 矩阵 ubuntu/windows × 3.12/3.13、asyncio.Event 取代测试轮询）
- C 架构收口：ARCH-01/03/04/05/07/08（import-linter 分层契约、RunContext、按 agent 记账、
  ToolErrorCode、ToolContext 注入 task_id、Provider lifespan 生命周期）
- A 数据流：FUNC-01/02/05（Researcher 数据产物 + Coder 视图、depends_on 拓扑派发、评审记录与引用回访）
- B 持久化：ARCH-02/FUNC-04（TaskService/AppContainer、SQLite WAL tasks/events + schema 版本、
  interrupted + resume 不重跑已完成子任务）
- D 安全收口：SEC-05/06/08/09/10（任务内 artifact 可见性、报告版本化、容器加固 + CI digest 固定、
  非回环强制 API key + TrustedHost、agent 间不可信框架 INJ-06）
- E 韧性：FUNC-07/10（超时/退避重试、围栏容错 + 回喂、json 通道结构校验、审批超时策略与点击反馈）
- G 前端：FE-01~06（AA 对比度 + focus-visible、自托管字体、死代码清理、事件索引 + 窗口化 + 终态停轮询、
  错误边界 + 404、懒加载图表 + 体积预算）
- H 可观测：OBS-01/02（OTLP 可选导出 + /metrics、request-id 与 task_id 日志绑定）
- I 交付：HYG-03（多阶段 Dockerfile 单镜像 + compose + Makefile + .nvmrc + image CI 工作流）
- J 定位：POS-01/02/03（README/首页文案与真实能力对齐、三件事表述、D1 拍板）

### 复检结果

- `pytest backend/tests -q --cov=app`：**140 通过 / 1 跳过**；覆盖率 **91.71%**
  （core ≈97%、security ≥95%、适配层 ≥97%；CI 安装 chromium 后浏览器安全用例实际执行）。
- `mypy --strict backend/app/core backend/app/llm`：0 错误；`lint-imports`：契约 KEPT；
  `ruff check/format --check`：0 违规。
- 前端：62 单测 + 1 e2e 冒烟通过；lint/format/typecheck/build 全绿；npm audit 0；
  首屏 JS ~305→227 kB，最大分块 481 kB（预算脚本进 CI）。
- 探针复跑：P0 各项保持已拦截/已拒绝/到达终态；P16 跨任务读取被拒绝（工具需执行上下文）；
  P19 数据答案不再被误判为工具调用。口径说明：P5 探针用扁平计划（无 depends_on）故仍并行派发，
  带依赖计划的交接由 test_dataflow 断言；P10/P17 探针直调模型层/resolve_safe，修复落在
  reviewer/plan 解析路径与 write_report 约束层（对应回归用例已进 CI）。
- CI：矩阵四组合 + image 单镜像冒烟（修复：CI 安装 chromium、Windows 跳过 Linux 容器用例、
  镜像内 dist 候选路径解析）。

### 已知残留（转入 P2）

REL-03 内存/统计全量扫描、REL-06/07 落盘与 SSE 资源、SEC-11~15、DEP-02/03 锁文件与 extras、
ARCH-06/09 包改名与前端类型生成、FUNC-08/11/13 API 与 CLI 补全、TEST-05/06、OBS-03/04、
FE-07~09、CODE-05~07、REL-08/09/10、HYG-04/05、DOC-01 复核。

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