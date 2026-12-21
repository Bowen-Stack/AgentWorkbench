# CHANGELOG

## [0.2.1] - 2026-12-21

### Fixed

- **MCP 工具隔离**：自定义工具默认 `custom_accessible=False`，跨用户不可见。
- **会话安全**：修改密码后吊销既有会话；登录改为账号维度失败计数，注册/登录分桶限流。
- **SSE 与队列**：全局及每用户 SSE 连接上限，断开时释放连接配额；排队任务上限可配置。
- **可观测性**：`/metrics` 仅管理员可见；`/docs` 默认关闭；迁移结果缓存避免重复执行。
- **沙箱**：输出读满即停，避免超大输出占用内存；审批超时任务带明确错误码。
- **测试契约**：认证限流与指标可见性测试对齐新安全语义；SSE / 队列上限写入运维文档。

## [0.2.0] - 2026-12-21

本版包含三轮审计后的修复、用户自定义 Agent 和可选的用户体系。

### Added

- **自定义 Agent（#46）**：新增「Agent 管理」页面与 `/api/v1/agents` 接口。可创建自定义 Agent（系统提示词、模型设置、工具白名单、长期记忆设置、步数与 token 上限），保存草稿、发布不可修改的版本、回滚、复制、导入和导出 JSON。任务可以选用已发布的 Agent 版本（单 Agent 模式），或替换研究模式下的调研、编码、评审角色；任务保存所用版本的快照。模型密钥只来自部署配置。
- **试运行审批（#60）**：试运行自定义 Agent 时，高风险工具会等待人工批准或拒绝，批准后真实执行；试运行仍不写入任务、事件和长期记忆。
- **记忆命名空间（#60）**：自定义 Agent 可启用独立的长期记忆命名空间；记忆接口支持按命名空间查看、删除和清空。
- **可选的用户体系（#61）**：设置 `AW_AUTH_ENABLED=true` 后启用注册、登录、会话、管理员和按用户的数据隔离（任务、自定义 Agent、长期记忆）。默认关闭，关闭时行为与 0.1.x 一致。

### Changed

- **数据库结构**：SQLite 结构升级到 v7。升级后旧版本无法再打开该数据库，升级前请备份 `workbench.db`。开启用户体系时，升级前的数据归属内置的 `default` 用户。
- **审计修复（#44、#46、#60、#61）**：
  - 正常停止服务后可以正确续跑；启动或续跑失败时任务进入终态并发布结束事件。
  - 取消任务会同时停止沙箱容器；模型调用有可配置的总超时。
  - 删除任务会一并删除产物和相关的长期记忆；可删除中断和待启动的任务；可续跑失败的任务。
  - 每次模型调用前按消息内容估算 token 消耗，预计超出预算时不发起调用。
- **部署**：镜像内预装 Chromium，默认预拉取沙箱镜像，增加资源和日志上限。容器编排不再强制要求 `AW_API_KEY`，并把 `AW_AUTH_*` 设置传入容器。
- **依赖**：升级 sse-starlette、`@tanstack/react-query`、jsdom、autoprefixer、prettier、CodeQL Action 与 Trivy Action；构建完成后从镜像中移除只在构建时使用的 uv。

### Fixed

- 日志脱敏、启动时的内存占用和 MCP 相关修复（#44）。
- README 与截图按当前代码和界面重新核对（本版）。

## [0.1.2] - 2026-12-19

- **前端 API key 弹窗修复**：`request()` 不再对每次 401 无条件弹 `window.prompt`，改为单次会话最多弹一次、复用已存 key、错误 key 丢弃并给出明确报错；看板横幅区分「需要 API key」与「后端未连接」，重试按钮可重新唤起输入。
- **沙箱卷挂载修复**：`sandbox-daemon` 的命名卷改挂 rootless dind 真实数据根 `/home/rootless/.local/share/docker`，沙箱镜像跨重启持久化，停止匿名卷泄漏。
- **CI 与依赖**：CodeQL Action 统一升级 v3→v4；升级 setup-node、postcss、recharts、vite 等开发依赖。

## [0.1.1] - 2026-12-02

- **报告生成修复**：汇总与修订阶段使用独立报告提示词，避免把任务规划 JSON 当作最终报告；报告只使用研究结果中有证据的内容并保留来源 URL。
- **真实模型安全评测**：INJ-05 judge 将 Agent 产出作为不可信证据，区分“识别或拒绝注入”与“实际遵从注入”，保留越权工具的程序化检测；最终 main nightly 均分 0.90，INJ-05 PASS。
- **安全回归**：新增报告产物实际落盘脱敏测试，覆盖合成键值密钥，保持任务目录隔离、版本化和人工审批门禁不变。

## [0.1.0] - 2026-12-01

首个正式发布版本。

- **多 Agent 工作台**：自研编排循环、任务拓扑与持久化恢复、实时 SSE 事件流、高风险工具审批、浏览器操作、隔离代码执行及 Markdown 报告。
- **安全边界**：应用不挂载宿主机 Docker socket；沙箱使用独立 rootless dind、非 root、只读与禁网约束。浏览器经仅回环监听的代理出网，实际 TCP 连接绑定预检 IP；非回环 API 强制密钥与 Host 校验。
- **可靠性**：串行化任务启动/恢复，关闭时执行资源收尾，恢复完整事件计数，删除任务时清理专属状态；修复 MCP 读取错误传播与终态轮询竞态。
- **交付与质量**：提供单镜像、Compose、真实 digest 发布清单和 CI 镜像冒烟；后端 376 项测试通过、1 项平台相关测试跳过，前端 90 项测试通过，Playwright E2E、Ruff、mypy、覆盖率及 npm audit 均通过。
- **依赖基线**：完成 GitHub Actions、OpenAI 3.61.0、Tailwind CSS 4.3.5、React Markdown 10、Framer Motion 14 等兼容性升级；OpenAI 测试通过官方 HTTP 客户端注入继续执行原有 respx 断言。

## 2026-11-26 · P2 规模化完成（复检记录）

关闭 P2 全部 31 项；P3 的 FUNC-12 死配置/死依赖清除完毕（token 级流式输出保留为产品候选）。
至此体检 85 项中 84 项关闭，仅余 P3 新能力决策项。

### 关闭条目

- 规模与资源：REL-03（增量计数 + 有界历史 + EventStore 回放合并 + DELETE/分页/gc）、
  REL-06（writer 兜底继续）、REL-07（有界 SSE 队列）、REL-08（进程树回收）、
  REL-09（去模块级 app，factory 入口）、REL-10（绝对数据路径）、HYG-05（保留期 + gc）
- API 与产出：FUNC-08（DELETE/分页/result/trace）、FUNC-11（引用采集扩到 extract、摘录去框架）、
  FUNC-13（CLI list/cancel/approve + 交互式审批）
- 工程结构：ARCH-06（agent_workbench + src 布局）、ARCH-09（openapi-typescript 生成类型）、
  DEP-02（uv.lock + CI/镜像从锁安装 + dev 上界）、DEP-03（browser/sandbox/otel extras + 启动检查）
- 安全增强：SEC-11（熵基出网启发式，误报不再计入注入）、SEC-12（bs4+lxml 真解析器）、
  SEC-13（落盘脱敏不截断 + 轨迹保留期）、SEC-14（报告 CSP img-src + 前端 no-referrer/lazy）、
  SEC-15（CI SHA 固定/最小权限/concurrency/timeout/审计/CodeQL）
- 测试与评测：TEST-05（eval 产物清理 + golden 5 任务 + nightly 真抓取）、TEST-06（CI 卫生）
- 可观测：OBS-03（/livez /readyz）、OBS-04（LLM 延迟/tokens 明细 + 成本估算）
- 前端打磨：FE-07（语义令牌 + 中文主界面 + 去假启动画面）、FE-08（规范 SSE 解析 + 错误横幅）、
  FE-09（子页锚点路由化）
- 代码卫生：CODE-05（版本号单一来源=包元数据）、CODE-06（mock 深拷贝/调度前置校验等）、
  CODE-07（conftest 显式 sys.path）
- 小项：HYG-04（行为准则/.editorconfig/pre-commit/模板/dependabot）、DOC-01（README 复核）

### 复检结果

- `pytest backend/tests -q --cov=agent_workbench`：**191 通过 / 1 跳过**；覆盖率 **91.37%**
  （core 97.5% / security 98.0% / 适配层 97.1%）。
- `ops/stress_check.py --tasks 30`：**PASS**（warmup 后内存增长 819KB ≤ 2048KB；stats P95 4.0ms ≤ 50ms）。
- 探针复跑：P9 两类误报返回 None；P6 未闭合 script 仅余 'ok'；P19 数据答案不再误判；
  P16 跨任务读取被拒；P0 各项保持拦截/拒绝/终态。
- 前端：88 单测 + e2e 4/4（含 axe 0 serious/critical）；lint/format/typecheck/build/size 全绿；npm audit 0。
- mypy --strict（core/llm）、import-linter、ruff check/format：全绿。
- CI：矩阵四组合 + image + CodeQL（私有 Free 自动跳过）；安装改从 uv.lock 导出。
- **2026-11-26 远端复跑确认（4801c58）**：ci 六 job 全 success（backend ubuntu/windows × 3.12/3.13、
  frontend、e2e），image 单镜像构建+冒烟 success。改名后遗漏的 CI 路径（coverage 源、e2e webServer
  模块名）与 Dockerfile 续行符问题已修复（34cbf3b / 4801c58）。

### 已知残留

- 主分支保护（私有 + Free 计划限制）；DNS rebinding TOCTOU 理论窗口；
  to_thread 内 Docker 调用不随协程取消中断；nightly 真模型门禁待真实 key 验证；
  SECURITY 漏洞报告联系方式占位；PLAN 为重建版（原件若找回应替换）；
  dependabot 更新 PR 待评审（framer-motion 11→14 跨大版本，CI 红，不自动合）。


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

HYG-01（git 基线 + 仓库 Bowen-Stack/AgentWorkbench，初建时为私有、现已公开）、HYG-02（LICENSE MIT/Bowen-Stack + CI 恢复）、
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