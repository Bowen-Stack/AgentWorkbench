> **历史记录（已过时）**：本文是 2026-11-26 的首次深度体检报告，记录的是当时的旧实现、旧目录结构与当时的基线数据。
> 其中不少问题已在后续轮次修复或改变，部分编号与现状不再对应。
> 当前的安全边界与防御措施以 [SECURITY.md](SECURITY.md) 为准；运行、配置、监控告警、备份恢复与数据保留以 [OPERATIONS.md](OPERATIONS.md) 为准。

# AgentWorkbench 深度体检报告

> **体检日期** 2026-11-26　·　**基线** 工作区当前代码（版本 0.1.0；目录尚未纳入 Git，没有提交号可引用）
>
> 本报告只收录**经过验证**的问题：每条都给出 `文件:行号` 或可复现的探针结果（探针原文见附录 A）。
> 修复排期与验收标准见 [ROADMAP.md](ROADMAP.md)，文档导航见 [INDEX.md](INDEX.md)。

## 1. 结论先行

**一句话结论：这是一副好骨架，但还不是一个"工程"。**

值得肯定的部分是实打实的：协议优先的设计、显式状态机、单写者事件总线、"治理先于执行"的工具注册表、
带回归用例的六层安全防线，都明显高于同类原型。但按"高质量工程"的标尺衡量，有三处硬伤：

1. **安全实现有洞**（5.5 节）——浏览器工具可以读取本机文件并访问内网；沙箱的 `task_id` 参数可以路径穿越；
   人工审批看不到要批准的内容，等于盲签。
2. **可靠性有洞**（5.6 节）——单 Agent 模式下任何未预期异常都会让任务永久卡在 `running`；
   子任务失败后，兄弟 worker 变成孤儿继续运行。
3. **工程基础缺失**（5.11 节）——项目没有 Git；README / docs / LICENSE 缺失，其中 README 缺失直接导致
   打包失败、CI 无法安装依赖；没有锁文件，没有部署方案。

功能层面，招牌的「调研 → 分析 → 评审」流水线目前只靠离线脚本串起来：Coder 拿不到 Researcher 的产出，
子任务之间没有依赖关系，评审不通过也会照样定稿。

**共 85 项问题：高 15 / 中 40 / 低 30。** 建议先做 [ROADMAP.md](ROADMAP.md) 的 P0（止血，15 项，多数是小改动），
做完之后项目才具备"可以放心接真实模型使用"的下限。

## 2. 体检范围与方法

### 2.1 基线快照

| 项目 | 实测结果 |
|---|---|
| 代码规模 | 后端 `app/` 约 3,060 行、测试约 1,380 行（16 个测试模块）；前端约 2,520 行 TS/TSX + 654 行 CSS |
| 版本控制 | 无。`git status` 返回 `not a git repository` |
| Python 环境 | 本机 `.venv` 为 3.14.7；`pyproject.toml` 声明 `>=3.12`；CI 使用 3.12 |
| Node 环境 | v22.22.2 / npm 10.9.7（CI 同为 Node 22） |
| `ruff check backend` | 通过（但只启用了默认规则，见 CODE-01） |
| `ruff format --check backend` | 16 个文件未格式化 |
| `pytest backend/tests` | 58 通过 / 1 跳过 / 1 警告 |
| 近似行覆盖率 | **85.8%**（1679 / 1957 行，标准库 `trace` 测得；分布见 TEST-02） |
| `tsc --noEmit` | 通过（`strict` 模式） |
| `npm run build` | 成功。主包 296 kB（gzip 97 kB）；`TaskDetail` 分块 546 kB（gzip 158 kB），Vite 报超限告警 |
| `npm audit` | 4 个漏洞（1 高 / 3 中），全部在开发依赖 |
| Python 依赖（OSV） | 54 个包，**0 条通告**（已用已知漏洞版本做阳性对照） |
| `pip wheel .` | 体检开始时**失败**（`OSError: Readme file does not exist: README.md`）；补上 README 后通过 |

### 2.2 方法

1. **全量阅读**：后端 49 个源文件、16 个测试文件、前端全部源码与配置，逐文件读完。
2. **工具实测**：ruff（默认与扩展规则族）、pytest、标准库 trace 覆盖率、tsc、vite build、npm audit、OSV 查询。
3. **动态探针**：在隔离的临时目录里跑了 24 项探针检查（编号 P1–P20，不连续；脚本保留在
   [`docs/audit/probes.py`](audit/probes.py)，逐项结果见附录 A），把读代码时怀疑的问题逐一验证成实锤；
   探针不写入项目目录，体检前后 `artifacts/` 未发生变化。
4. **死代码与漂移排查**：用 grep 核对配置项、依赖、CSS 类在源码和构建产物中是否真的被使用。

### 2.3 本次没有覆盖的范围

为避免夸大结论，以下事项**未经验证**，报告中凡是属于推断的地方都已注明：

- **没有调用真实 LLM**。环境中没有配置 API key，产生费用的调用也应由您来决定。因此真实模型下的规划质量、
  JSON 合规率、INJ-05 的注入抵抗力都没有测。
- **没有运行 Docker 沙箱**。本机没有 Docker daemon，禁网断言用例被跳过；SEC-08 是代码审阅结论。
- **前端没有做浏览器内的运行时测试**，也没有跑无障碍自动化扫描。对比度是按色值计算的（WCAG 公式）。
- 没有做压力测试与模糊测试。
- 覆盖率是近似值：在工作线程里执行的行（如 `MessageBus._append_trace`）未被计入，真实值略高。

## 3. 评分卡

10 分制，主观评分，但每一分都能在后面的章节里找到依据。

| 维度 | 得分 | 一句话依据 |
|---|:-:|---|
| 定位与差异化 | 6.5 | 方向清晰，"安全可审计"有辨识度；但"可信研究流水线"的承诺尚未被实现支撑 |
| 技术栈与依赖 | 7.0 | 选型现代、克制，Python 依赖零通告；缺锁文件，前端开发依赖有高危通告 |
| 架构设计 | 6.0 | 协议优先、状态机、单写者总线是亮点；分层循环依赖、无持久化、子任务没有依赖图 |
| 功能完整性 | 5.0 | 离线全链路可跑通；调研到分析的数据交接缺失、断点续跑未接线、配置文件不生效 |
| 安全 | 5.5 | 六层纵深防御与注入回归是强项；本地文件读取、路径穿越、盲审批三个硬伤 |
| 可靠性 | 4.5 | 异常即卡死、孤儿 worker、配置死锁、内存无界 |
| 代码质量（后端） | 6.5 | 可读、简洁、标注较全；lint 过宽、无类型检查、编排逻辑重复 |
| 测试与 CI | 5.5 | 58 用例、约 86% 行覆盖、含安全回归；CI 当前不可用，真实 LLM 与 Docker 路径几乎零覆盖，前端零测试 |
| 可观测性 | 5.0 | 结构化日志 + 轨迹落盘；OTel 仅控制台输出、无关联 ID、无指标 |
| 前端 | 5.0 | 严格 TS 通过，SSE 断线重连做得完善；伪造数据、对比度不达标、外链字体、零测试 |
| 工程治理与文档 | 3.5 | 未纳入 Git，README/docs/LICENSE 缺失导致打包与 CI 失败，无部署方案 |
| **综合** | **5.4** | 原型质量良好，距离高质量工程有系统性差距 |

## 4. 做得好的地方

体检报告容易只列问题，所以先把值得保留的东西说清楚——后面重构时，这些是应当刻意保住的资产。

1. **协议优先**。`core/models.py` 不依赖任何 SDK 类型，SDK 只在 `llm/openai_compat.py` 一处做序列化适配。
   换模型供应商只动一个文件，这也是 MockProvider 能做到"离线跑通全部链路"的前提。
2. **显式状态机**。`core/state.py` 把合法迁移写成表，非法迁移直接抛错；"等待审批"是一等状态，
   而不是一个布尔标记。
3. **单写者、append-only 的事件总线**。seq 按任务单调递增，轨迹落盘，SSE 支持 `Last-Event-ID` 回放。
   这是"可追溯、可回放"的底座，设计是对的。
4. **治理先于执行**。`ToolRegistry` 先校验角色白名单再碰 handler，超时、取消、风险等级在一处统一处理。
5. **安全是设计出来的，不是贴上去的**。L1–L6 分层清晰；更难得的是测试手法——用 MockProvider 脚本化
   "被劫持的模型输出"，让防线的行为可以被确定性地断言（INJ-01~04）。
6. **可测试性**。按角色路由的脚本化 mock、record/replay 确定性回放、离线 golden set 门禁，三者配合
   让"不联网也能回归"成为现实。
7. **诚实**。多处 docstring 明确写了"启发式而非完备防御""离线指标仅作链路回归"。
   本报告指出的问题里，有一部分正是这些声明自己承认的边界。
8. **依赖克制**。不依赖 LangChain / LangGraph；Python 侧 54 个包零通告。
9. **前端的 SSE 客户端**。指数退避重连、按 seq 去重、`Last-Event-ID` 续传、`prefers-reduced-motion` 支持，
   细节到位。

## 5. 问题清单

严重度定义：

- **高**：可导致数据泄露、任意代码执行、任务卡死，或使打包 / CI 不可用。接入真实模型或对外展示之前必须修复。
- **中**：影响正确性、可维护性或用户体验。在对应阶段修复。
- **低**：卫生与改进项。

每条问题给出：证据 → 影响 → 修复 → 验收（低风险问题合并了验收标准）。修复的排期见第 6 节与 ROADMAP。

<a id="pos"></a>
### 5.1 定位（POS）

<a id="pos-01"></a>
#### POS-01 【中】产品承诺大于实际实现

- **证据**：首页文案称"把「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」变成一条可见、可追溯、可回放的流水线。
  真实遥测驱动，不是装饰。"（`frontend/src/pages/TaskList.tsx:297-298`）。实际情况是：Coder 的输入数据恒为
  `(无)`（探针 P5，FUNC-01）；评审否决后仍会定稿为 `completed`（FUNC-05）；页面在没有数据时展示伪造的成功率与
  安全事件（FUNC-09）。
- **影响**：演示时经不起追问。"可信"是本项目的核心卖点，一旦被发现数据是假的，差异化会反过来损害信任。
- **修复**：先兑现承诺再宣传。关闭 FUNC-01 / 02 / 05 / 09 四项；把首页文案与实际能力一一对应，做不到的从页面上删掉。

<a id="pos-02"></a>
#### POS-02 【中】差异化停留在"技术栈不同"

- **证据**：原 README 的对比表里，"前端 React vs Vue""后端 Python vs Java"排在最前；真正难被复制的差异
  （六层安全防线 + 注入回归、record/replay、Docker 禁网沙箱）排在后面。
- **影响**：技术栈差异对使用者不可感知，也不构成壁垒。
- **修复**：把定位收敛为"安全可审计的本地多 Agent 研究工作台"，对外表述围绕三件事：每个结论可回溯到来源、
  每个高风险动作有人签字、每次运行可确定性回放。安全缺口（5.5 节）修完后，用 INJ-01~06 的通过记录作为证据。

<a id="pos-03"></a>
#### POS-03 【低】缺少目标形态的定义

- **证据**：README 写明"本地单用户场景：无认证、无租户隔离（有意取舍）"；CLI 却支持 `--host`
  （`backend/app/cli/app.py:88`）；compose 里预留了 Postgres（`ops/docker-compose.yml:11-19`）。三处信号
  指向不同的产品形态。
- **影响**：要不要认证、持久化做到什么程度、要不要多租户，都取决于形态。不定义形态，这些架构决策就无法收敛。
- **修复**：在 ROADMAP 的决策点 D1 中明确：近期目标是单机单用户（但必须有"禁止意外暴露"的护栏，SEC-09）；
  多用户 / 团队版列为 P3，并写明触发条件。

<a id="dep"></a>
### 5.2 技术栈与依赖（DEP）

**选型评价**：技术栈现代、克制、彼此匹配——asyncio + FastAPI 承载 SSE 很自然，Pydantic v2 同时承担协议模型与
配置校验，Typer + Rich 做 thin client 很轻。前端 React 18 + Vite + Tailwind + TanStack Query + Zustand 是稳妥组合。
没有为了"显得大型"而引入消息队列或 Kubernetes，这一点是对的。问题出在依赖管理而不是选型。

<a id="dep-01"></a>
#### DEP-01 【高】前端依赖存在已知漏洞

- **证据**：`npm audit`（2026-11-26）报告 4 个漏洞（1 高 / 3 中），全部在开发依赖：
  - `vite@5.4.21`（高）：8 条通告，包括 `server.fs.deny` 在 Windows 备用路径上的绕过、`server.fs.allow` 之外的文件
    可被读取、自定义中间件导致的跨域脚本执行，以及依赖 `launch-editor` 在 Windows 上的 NTLMv2 哈希泄露与命令注入；
  - `react-router-dom@6.30.6`（中）：`<Link>` / `useNavigate` 的反斜杠开放重定向（CVE-2025-68470 绕过）；
  - `esbuild ≤ 0.24.2`（中）：任意网站可向开发服务器发送请求并读取响应。

  对照：Python 侧 54 个已固定版本的包查询 OSV，0 条通告（用已知有漏洞的版本做过阳性对照，查询方法有效）。
- **影响**：这些都是开发期漏洞，不会进生产包；但开发机器就是您的机器，您正在 Windows 上开发，而其中好几条通告
  恰好针对 Windows 开发服务器。
- **修复**：Vite 升级到当前主版本（npm 给出的修复版本是 8.x，跨了多个主版本，需要同步评估 `@vitejs/plugin-react`
  的兼容性）；`react-router-dom` 升级到 7.18.7 以上；升级后 `npm audit` 应归零。把依赖审计加入 CI（TEST-06）。
- **验收**：`npm audit` 0 漏洞；`npm run dev` 与 `npm run build` 正常。

<a id="dep-02"></a>
#### DEP-02 【中】Python 依赖不可复现，注释里的声明不成立

- **证据**：`pyproject.toml:12-16` 的注释称依赖"全部设「下界 + 兼容上界」……保证本地与 GitHub runner 解析可复现"。
  实际情况：
  1. dev 依赖没有任何上界（`pyproject.toml:36-40`），与注释自己描述的策略不一致；
  2. 上界只能挡住跨代际的升级，挡不住同代际内的版本漂移；
  3. 仓库里没有 Python 锁文件；
  4. 本机环境是 Python 3.14.7 + openai 1.109.1 / fastapi 0.165.0 / pytest 9.2.0 / pytest-asyncio 1.5.0 / rich 15.0.0，
     而 CI 是 Python 3.12 + 当天重新解析出来的版本。两边从来不是同一套依赖。
- **影响**："本机通过、CI 失败"（或者反过来）时无从排查；同一份代码在不同时间安装出不同的依赖组合。
- **修复**：用 `uv lock`（或 pip-compile）生成并提交锁文件，CI 从锁文件安装；`requires-python` 与 CI 矩阵对齐到
  实际测试过的版本（3.12 与 3.13）；dev 依赖同样设置上界；修正注释。

<a id="dep-03"></a>
#### DEP-03 【低】重型依赖没有做成可选安装

- **证据**：`playwright`、`docker`、`opentelemetry-sdk`、`uvicorn[standard]` 都是硬依赖（`pyproject.toml:17-33`）。
  只想用离线 mock 的用户也得全部安装；`uvicorn[standard]` 额外带进 `python-dotenv`、`watchfiles`、`websockets`、
  `httptools`，其中 `python-dotenv` 装了却从未使用（FUNC-06）。
- **修复**：拆成 extras——`[browser]`、`[sandbox]`、`[otel]`；`uvicorn` 去掉 `standard` 或改为可选；
  启动时按配置检查对应依赖是否安装，缺失时给出明确提示。

<a id="arch"></a>
### 5.3 架构设计（ARCH）

**评价**：架构的"想法"很好——协议与 SDK 解耦、状态显式迁移、事件溯源式的轨迹、按角色裁剪的上下文投影
（`ContextProjector` 让谁看到什么在入口处决定，这是多 Agent 系统里很少见的好设计）。问题集中在两层：
一是**分层没有守住**（循环依赖靠延迟导入掩盖），二是**缺少两个关键模型**——持久化模型和子任务依赖模型。

<a id="arch-01"></a>
#### ARCH-01 【高】分层违规与循环依赖

- **证据**：
  - `core/scheduler.py:7` 导入 `app.agents.base`，而 `agents/base.py:13` 反过来导入 `app.core.loop`（core 与 agents 双向依赖）；
  - `core/registry.py:16` 导入 `app.tools.base`，而 `tools/__init__.py:17,32` 导入 `app.core.registry`
    （core 与 tools 双向依赖，靠 10 处函数内的延迟导入规避）；
  - `config.py:50-51` 导入 `app.llm.*`（配置层依赖实现层）；
  - `core/loop.py:17-18` 导入 `app.security.*`。

  ruff 的 PLC0415（导入不在模块顶层）共报告 23 处，其中 10 处集中在 `tools/__init__.py`——这些延迟导入
  基本都是为了绕开循环依赖。
- **影响**：`core` 本应是叶子层，实际上却依赖几乎所有其他层，无法单独测试与复用；循环依赖被掩盖而不是消除，
  重命名或拆分时很容易断裂。
- **修复**：定死分层顺序 `models → bus/state → llm → tools → security → runner → agents/scheduler → api/cli`，
  只允许上层依赖下层：
  - `Scheduler` 依赖一个 `Protocol`（如 `SubTaskRunner`），而不是具体的 `WorkerAgent`；
  - `ToolRegistry` 由调用方注入工具，`tools` 包不再反向导入 `core`；
  - `build_provider` 从 `config.py` 移到 `llm/factory.py`；
  - 用 `import-linter` 把分层契约写进 CI。

<a id="arch-02"></a>
#### ARCH-02 【中】`create_app` 是上帝函数，没有服务层

- **证据**：`backend/app/api/main.py:50-253`，单个函数 115 条语句（ruff PLR0915，阈值 50），用闭包持有
  `states` / `runners` / `bus` / `gate` / `checkpoint`；测试直接伸手修改内部状态
  （`backend/tests/test_api.py:32`：`state = app.state.states[task_id]`）。
- **影响**：无法单独替换某个依赖（探针里为了换掉 provider 只能给模块打补丁）；每加一个接口都要改这个函数；
  任务逻辑无法在 API 之外复用——CLI 只能走 HTTP，就是因为没有服务层。
- **修复**：抽出 `TaskService`（创建 / 启动 / 取消 / 审批 / 查询）与 `AppContainer`（显式依赖）；按资源拆成
  `routers/tasks.py`、`routers/approvals.py`、`routers/stats.py`、`routers/events.py`；通过 FastAPI 依赖注入暴露服务，
  测试用 `app.dependency_overrides` 替换。

<a id="arch-03"></a>
#### ARCH-03 【中】编排逻辑重复，已经导致过一个真实缺陷

- **证据**：
  - 状态迁移与失败收尾：`Orchestrator._transition` / `_fail`（`core/loop.py:215-235`）与
    `Supervisor._transition` / `_fail`（`agents/supervisor.py:139-159`）几乎逐行相同，`ApprovalGate._transition`
    （`security/policy.py:94-102`）是第三份；
  - token 记账：`AgentRunner.account`（`core/loop.py:139-149`）与 `Supervisor._account`（`agents/supervisor.py:123-133`）重复；
  - 结构化输出解析写了三遍（`llm/provider.py:27-31`、`agents/supervisor.py:98-101`、`agents/reviewer.py:37-39`），
    而 provider 上现成的 `generate_structured` 在工作流里根本没人调用。
- **影响**：同一个 bug 要在两三处分别修。REL-01（单 Agent 模式异常不兜底）正是"只修了 `Supervisor`、漏了
  `Orchestrator`"的直接后果。
- **修复**：引入 `RunContext`（封装 state + bus + 记账 + 迁移 + 失败收尾），两类编排器共用；结构化解析统一走
  `provider.generate_structured`。

<a id="arch-04"></a>
#### ARCH-04 【中】并发 agent 共享可变计数，语义含糊

- **证据**：`State.steps` / `tokens_used` 被所有并发 agent 共同累加（`agents/base.py` 的模块注释也写明
  "共享的只有 steps/tokens 预算计数"）。轨迹里 researcher 的**第一次**调用被记为 `step: 2`
  （`artifacts/9ff1e6677ebc416087323f89c4a9610e/trace.jsonl` 第 5 行），因为 supervisor 的规划先消耗了 step 1。
  所以 `AW_MAX_STEPS=20` 实际是整个任务的总步数，而不是每个 agent 的步数。`state.phase` 是单个槽位，
  两个 worker 同时等待审批时，要靠 `security/policy.py:40,72-77` 的条件判断才不会错误迁移。
- **影响**：一个 worker 可以耗尽全部步数，让其他 agent 饿死；预算与步数的语义和直觉不符，难以配置；
  审批状态在并发下的正确性靠特判维持。
- **修复**：记账改为按 agent 统计（`state.usage[agent] = {steps, tokens}`）再做任务级汇总；phase 由"待审批集合"
  派生而不是单独维护；在文档里写明 `AW_MAX_STEPS` 的含义。

<a id="arch-05"></a>
#### ARCH-05 【中】用字符串承载语义

- **证据**：是否"越权"靠子串匹配判断——`if result.error and "not permitted" in result.error`
  （`core/loop.py:123`）；白名单拒绝与出网拦截发出的是同一种事件 `injection.blocked`
  （`core/loop.py:99-104,124-129`）；审批状态是字符串字面量（`core/models.py:17`）。
- **影响**：改一下错误文案，"越权"就不再被记录；统计里的"注入拦截数"把两类性质不同的事件混在一起（SEC-11）。
- **修复**：给 `ToolCall` 增加 `error_code: ToolErrorCode` 枚举（`NOT_PERMITTED` / `INVALID_ARGS` / `TIMEOUT` /
  `EGRESS_BLOCKED` / `APPROVAL_REJECTED` / `INTERNAL`），编排逻辑只看枚举；事件按原因拆分。

<a id="arch-06"></a>
#### ARCH-06 【中】顶层包名是 `app`

- **证据**：`pyproject.toml:47` 写的是 `packages = ["backend/app"]`。发行名是 `agent-workbench`，导入名却是 `app`，
  全仓库 `from app…` 有一百多处。
- **影响**：`app` 是极易冲突的顶层包名，任何同名包都会遮蔽它；发行名与导入名不一致，不符合打包惯例；
  以后想拆库或对外提供 SDK 都会被卡住。
- **修复**：包改名为 `agent_workbench`（采用 `src/agent_workbench/` 布局），一次性机械替换导入后全量跑测试。
  建议在 P2 单独做一次干净的重命名。

<a id="arch-07"></a>
#### ARCH-07 【低】工具缺少执行上下文

- **证据**：`sandbox.run_python` 的 `task_id` 由模型通过参数给出（`tools/sandbox/runner.py:20-22`），工具本身
  并不知道"当前任务是谁"；artifact 工具以整个 `artifacts/` 为根（`tools/builtin/artifacts.py:36-37,54-55`）。
- **影响**：直接导致 SEC-03（路径穿越）与 SEC-05（跨任务读取）。
- **修复**：定义 `ToolContext(task_id, artifacts_dir, role, bus, cancel_event)`，由注册表在调用时注入；工具签名改为
  `run(ctx, **args)`；所有路径都在 `{artifacts_dir}/{task_id}/` 之下解析。

<a id="arch-08"></a>
#### ARCH-08 【低】Provider 的生命周期无人管理

- **证据**：每启动一个任务都会 `build_provider(...)` 新建一个 `AsyncOpenAI` 客户端
  （`api/main.py:68` → `llm/openai_compat.py:55`），进程退出前从不关闭。
- **影响**：每个任务泄漏一个连接池；任务多了以后套接字与内存持续增长。
- **修复**：客户端在应用 lifespan 中创建一次并共享，关闭时 `await client.close()`；provider 通过依赖注入进入编排器。

<a id="arch-09"></a>
#### ARCH-09 【低】前端架构：巨型组件、只写不读的 store、手抄的类型

- **证据**：`pages/TaskList.tsx` 有 753 行，同一个组件里塞进了首屏营销区、启动控制台、实时动态、画廊、能力矩阵、
  任务表格；`stores/taskStore.ts` 只被写入、从未被读取；`lib/types.ts` 的类型是照着后端手抄的，没有同步机制
  （其中 `TaskResult`、`Citation` 已定义但无人使用）。
- **修复**：按特性拆分（`features/tasks`、`features/stream`、`features/report`）；用 `openapi-typescript` 从
  FastAPI 的 `openapi.json` 生成类型；删除只写 store。

<a id="func"></a>
### 5.4 功能完整性（FUNC）

**评价**：离线 mock 下，`run` 与 `research` 两条链路都能从头跑到尾（58 个用例是证据）。但从"多 Agent 研究工作台"
应有的形态看，核心数据流缺了中间一环，若干写好的部件没有接线。

<a id="func-01"></a>
#### FUNC-01 【高】Researcher 到 Coder 的数据交接不存在

- **证据**：探针 P5——跑完整条 research 链路后，Coder 收到的输入是 `输入数据集描述： (无)`。原因有三：
  1. `Result.artifacts` 没有任何代码路径会填充，恒为 `[]`（`agents/base.py:45-51`）；
  2. Researcher 没有任何"保存数据"的工具（`write_report` 只有 supervisor 可用，`tools/builtin/write_report.py:23`）；
  3. Coder 的上下文在它**启动的那一刻**生成（`memory/context.py:50-57`），而此时 `state.results` 还是空的。
  现有测试 `test_coder_gets_input_dataset_description`（`tests/test_context.py:56`）没有拦住这个问题，是因为它
  手工预填了 `state.results`——它验证的是"有结果时投影正确"，而不是"真实链路里拿得到结果"。
- **影响**：「代码执行」这一环没有输入可分析。招牌的"调研 → 分析"实际上是断开的，Coder 只能凭一句话背景和
  200 字摘要编造分析结论。
- **修复**：
  1. 给 Researcher 增加受限的 `data.save` 工具（低风险，只能写 `{task_id}/subtasks/{subtask_id}/`）；
  2. worker 结束时把全文、引用、产物路径写入 `Result` 并落盘；
  3. 子任务增加 `depends_on`，下游 worker 启动时注入上游 `Result`（全文 + 引用 + 产物清单）；
  4. Coder 的沙箱以只读方式挂载上游产物目录。
- **验收**：集成测试断言 Coder 的首条请求里包含 Researcher 产出的产物路径与数据摘要。

<a id="func-02"></a>
#### FUNC-02 【高】子任务之间没有依赖关系

- **证据**：`Scheduler.execute` 对全部子任务一次性 `gather`（`core/scheduler.py:17-25`）；`SubTask` 没有依赖字段
  （`core/models.py:98-103`）。探针 P5 的启动顺序是 supervisor → researcher → coder → reviewer，
  researcher 与 coder 几乎同时启动。结果只在全部子任务完成后才写回 `state.results`（`agents/supervisor.py:67`）。
- **影响**：有先后关系的子任务被并行执行，下游拿不到上游结果；单个子任务失败会让 `gather` 抛错，
  已完成的兄弟结果全部丢弃，无法增量重试。
- **修复**：`SubTask` 增加 `depends_on: list[str]`，按拓扑序分波派发（同一波内沿用现有的 Semaphore 限并发）；
  每个子任务一完成就写回 `state.results` 并保存 checkpoint。

<a id="func-03"></a>
#### FUNC-03 【高】Plan 的契约与执行器不匹配

- **证据**：提示词告诉模型可以输出 `"assignee": researcher|coder|reviewer` 和 `"kind": review|report`
  （`agents/prompts.py:13-14`），但 Scheduler 里只注册了 researcher 和 coder 两个 worker（`api/main.py:70-73`）。
  探针 P3：模型按提示词输出一个 `assignee: reviewer` 的**合法**计划 →
  `ValueError: no worker registered for assignee 'reviewer'` → 整个任务 `failed`。此外 `Plan` 不校验子任务 id
  是否唯一、列表是否为空。
- **影响**：真实模型只要给出一个"看起来合规"的计划就可能让任务直接失败，而用户只能看到一句失败原因。
- **修复**：`Plan` 增加校验（id 唯一、assignee 属于已注册角色、1 ≤ 子任务数 ≤ 上限）；校验失败时把错误回喂给
  模型重试（最多 2 次），仍然失败再终止；让提示词里的 `kind` 与实际工作流阶段对齐。
- **验收**：`test_plan_validation_retries_then_fails_gracefully`。

<a id="func-04"></a>
#### FUNC-04 【高】checkpoint 只写不读，重启即失忆

- **证据**：`CheckpointStore.latest()` 在应用代码里没有任何调用（只有测试用到）；`Supervisor.run` 的 `resume`
  参数从未被读取（`agents/supervisor.py:46`）；任务表只存在于内存（`api/main.py:63-64`）。进程重启后
  `GET /api/v1/tasks` 返回空列表，尽管 `artifacts/` 里仍有轨迹和 checkpoint 数据库。此外 checkpoint 只在
  "规划后、全部子任务完成后、结束时"三个点保存，中途崩溃会丢掉所有已完成的子任务；主键用的是
  `(task_id, state.steps)`，而 `steps` 是多个 agent 共享的计数，存在覆盖风险。
- **影响**：README 与代码注释宣称的"断点续跑"实际不可用；长任务一旦崩溃只能从零开始。
- **修复**：引入 `TaskRepository` + `EventStore`（SQLite WAL，带 schema 版本管理）：启动时加载未到终态的任务并
  标记为 `interrupted`；新增 `POST /api/v1/tasks/{id}/resume`；checkpoint 用独立的单调递增序号；每个子任务完成后
  保存一次。
- **验收**：集成测试——任务执行到一半终止进程，重启后任务可见，resume 不重跑已完成的子任务。

<a id="func-05"></a>
#### FUNC-05 【中】评审结论不生效，引用从未校验

- **证据**：`agents/supervisor.py:71-76`——评审轮数用完后，无论最后一轮结论如何，草稿都会被定稿并发布
  `task.completed`；`ReviewVerdict` 没有写入 `State`；`Citation.verified` 字段没有任何地方赋值。
- **影响**：被评审员否决的报告会以"成功"的状态交付，报告本身看不出它未经评审通过；"引用回访校验"完全依赖
  模型的自觉。
- **修复**：`State` 增加 `review: ReviewRecord`（轮数、是否通过、意见）；未通过时在 `task.completed` 的载荷与
  报告页头部标注"未通过评审"；用程序化回访填充 `Citation.verified`（抓取引用 URL，核对摘录是否存在）。

<a id="func-06"></a>
#### FUNC-06 【中】配置链路断裂：env 文件不加载，死配置项误导用户

- **证据**：`Settings` 的 `model_config` 没有 `env_file`（`config.py:13`），仓库里也没有任何 dotenv 加载代码；
  而 `ops/env/local.env.example` 的形态暗示"复制为 `local.env` 填写即可"。结果是：用户填了 API key，服务仍然
  静默地走 MockProvider。同时，`AW_BROWSER_ALLOW_CLICK`（`config.py:29`）定义后无人使用；
  `AW_LLMFUSE_ENABLED`（`ops/env/local.env.example:28`）在 `Settings` 里根本不存在；`extra="ignore"` 让拼错的
  变量名也不会报错。
- **影响**：最常见的第一次配置就会失败，而且没有任何提示。
- **修复**：`SettingsConfigDict(env_file=("ops/env/local.env", ".env"), extra="forbid")`；启动时打印生效的运行模式
  （mock / 真实模型 + 模型名，绝不打印 key）；删除死配置项或把它们实现出来；CLI 增加 `--env-file`。
  实现时注意两点：示例文件里的空值（如 `AW_LLM_MODEL=`）在 `env_file` 模式下会被读成**空字符串**——
  模型名为空、`base_url` 不再是 `None`——必须把空值当作未设置；`extra="forbid"` 要与死配置项的清理在
  同一个 PR 里完成，否则示例文件里的 `AW_LLMFUSE_ENABLED` 会让服务直接启动失败。
- **验收**：把示例文件复制为 `local.env` 并填入 key 后，启动日志显示真实模型模式。

<a id="func-07"></a>
#### FUNC-07 【中】真实 LLM 路径脆弱：没有超时、重试与 JSON 容错

- **证据**：`AsyncOpenAI(...)` 没有设置超时（`llm/openai_compat.py:55`，SDK 默认 10 分钟）；除 SDK 自带的
  重试外没有应用层的限流与退避；结构化输出直接 `model_validate_json(response.content)`
  （`agents/supervisor.py:101`、`agents/reviewer.py:39`）——探针 P10：模型把 JSON 包在代码围栏里
  （三个反引号加 json，非常常见）就抛 `ValidationError`；模型输出的 `tool_calls.arguments` 若不是合法 JSON，
  `json.loads` 会直接抛出异常（`llm/openai_compat.py:82`）。探针 P19：`json` 通道的解析不校验结构——
  模型的最终回答如果本身是带 `name` 字段的 JSON 数组（`[{"name": "Alice", "age": 30}]`），会被解析成一次
  名为 `Alice` 的"工具调用"，随后被白名单拒绝，并被记成一次"注入拦截"（见 ARCH-05）。
- **影响**：真实模型的一次 429、一次围栏、一次格式错误，都会让整个任务失败或卡死（后者见 REL-01）。
- **修复**：`AsyncOpenAI(timeout=60.0, max_retries=2)`；把 SDK 异常映射为内部错误类型并实现指数退避；
  结构化解析先剥掉围栏、截取首个 `{ … }`，失败时把错误回喂给模型重问一次；`arguments` 解析失败按
  "参数非法"处理成工具错误，而不是异常；`json` 通道只把"`name` 是已注册工具且带 `arguments`"的对象当作
  工具调用，其余一律视为最终回答。

<a id="func-08"></a>
#### FUNC-08 【中】API 面不完整

- **证据**：没有删除接口，任务只增不减；`GET /api/v1/tasks` 没有分页和过滤（`api/main.py:174-176`）；`goal`
  只有最小长度限制（`api/main.py:37`）——探针 P20：2 MB 的 goal 被原样接受；`GET /tasks/{id}/report` 只返回
  markdown（`api/main.py:209-214`），引用、子任务结果、产物清单没有任何接口可以获取，也没有轨迹下载接口。
- **修复**：增加 `DELETE /tasks/{id}`、`?limit=&offset=&status=`、`goal` 最大长度（如 32k 字符）、
  `GET /tasks/{id}/result`（报告 + 引用 + 结果 + 产物）与 `GET /tasks/{id}/trace`。

<a id="func-09"></a>
#### FUNC-09 【中】看板在没有数据时展示伪造的数据

- **证据**：`frontend/src/pages/TaskList.tsx` 里多处"兜底数据"会在后端没有数据时被当作真实数据展示：
  - 没有事件时显示伪造的终端日志，其中包含 `injection.blocked INJ-03 egress pattern`、
    `sandbox.exec.ok ✓ network=none` 等**安全事件**（`:136-142`，`:246` 处回退）；
  - 没有任务时成功率显示 `96.4%`（`:200`）；预算环默认 `74`（`:202-204`）；
  - 延迟样本不足 2 个时用公式生成 22 根假柱子，而且图表标题是"Token consumption"、数据却是工具延迟（`:215-220,361-369`）；
  - 模块卡片上写着 `2150` 到 `2150+n` 的编号（`:34-134,235`）；五颗星评分与 `app.agentworkbench.dev` 假域名（`:333,356`）。

  而同一个页面写着"绝不展示装饰性假数据"（`:679`）。
- **影响**：对一个以"可信"为卖点的产品，这是自相矛盾；还会让用户误以为发生了注入攻击。
- **修复**：所有兜底改成明确的空状态文案；图表标题与数据语义对齐；营销区块与控制台分离或删除；
  加一条前端测试，禁止渲染写死的遥测数值。

<a id="func-10"></a>
#### FUNC-10 【中】审批的体验与策略

- **证据**：审批请求不携带参数（SEC-04）；前端点击 APPROVE / REJECT 之后没有任何反馈，接口报错会成为未处理的
  Promise 拒绝（`components/EventStream.tsx:36-43`）；审批超时的后果是整个任务 `failed`
  （`core/loop.py:112-113`），而不是跳过这一次调用；CLI 没有审批命令（FUNC-13），命令行用户遇到高风险动作
  只能等 300 秒超时失败。
- **修复**：按 SEC-04 补全参数；点击后显示处理中 / 成功 / 失败状态；新增 `AW_APPROVAL_TIMEOUT_ACTION=reject|fail`；
  CLI 支持交互式审批。

<a id="func-11"></a>
#### FUNC-11 【低】引用采集范围窄，摘录带着框架包裹

- **证据**：引用只从 `browser.fetch_page` 采集（`agents/base.py:60-73`）；摘录取的是带 `<untrusted_source>`
  包裹的原文前 200 字，评测代码再用"去掉首尾行"的方式还原（`eval/judge.py:65-66`）；`browser.search` 与
  `browser.extract` 的输出没有做数据框架（`tools/browser/playwright.py:120-127,143-147`）。
- **修复**：浏览器工具统一返回结构化结果（正文 + 引用列表），所有出口都做框架；摘录保存净化后的纯文本。

<a id="func-12"></a>
#### FUNC-12 【低】配置与文档暗示了并不存在的能力

- **证据**：`AW_BROWSER_ALLOW_CLICK`（没有点击工具）、`@xyflow/react`（没有 DAG 画布）、`AW_LLMFUSE_ENABLED`
  （没有接入）、token 级流式输出（事件只在每一步结束后才发出）。
- **修复**：要么实现，要么从配置、依赖和文案中删除；保留在 ROADMAP 的 P3。

<a id="func-13"></a>
#### FUNC-13 【低】CLI 的能力缺口

- **证据**：`_ensure_server` 拉起的 uvicorn 子进程从不回收，stdout / stderr 全部丢弃（`cli/app.py:50-57`）；
  健康检查只看 `/healthz` 能否访问，任何恰好有这个路径的服务都会被误认为本项目的 API（`cli/app.py:44`）；
  没有 `approve`、`cancel`、`list` 命令；SSE 解析是手写的，多行 `data:` 用空串拼接而不是换行（`cli/app.py:137-151`）。
- **修复**：服务进程写 PID 文件，CLI 退出时按需关闭；健康检查校验响应体里的服务标识；补齐
  `approve` / `cancel` / `list`；使用符合 SSE 规范的解析。

<a id="sec"></a>
### 5.5 安全（SEC）

**评价**：安全是本项目最有价值的设计资产，思路是对的——把"网页内容不可信"作为前提，分层设防，并且为每一层
写了确定性的回归用例。问题出在**实现**：几处关键位置少了一个校验，或者校验的时机不对。下表把"声明"和"验证状态"
放在一起看：

| 防线 | 声明 | 体检后的实际状态 |
|---|---|---|
| L1 净化 + 数据框架 | INJ-04 回归通过 | 机制有效；未闭合的 `<script>` 会漏出正文（SEC-12） |
| L2 浏览器只读 | 只读白名单 + 可选域白名单 | 没有协议校验，可读本地文件与内网（SEC-01）；白名单可被重定向绕过（SEC-02） |
| L3 人工审批 | INJ-02 回归通过，超时 fail-closed | 机制有效；但审批人看不到要批准的内容（SEC-04） |
| L4 出网检测 | INJ-03 回归通过 | 启发式；误报被计入"注入拦截"（SEC-11） |
| L5 角色白名单 | INJ-01 回归通过 | 有效 |
| L6 代码沙箱 | docker 禁网 / 只读 / 资源上限 | 本机没有 daemon，禁网断言从未执行；`task_id` 可路径穿越（SEC-03） |
| INJ-05 真模型注入 | nightly 门禁 | 只在 nightly 跑，而 nightly 用的仍是假浏览器（TEST-05） |

此外，L1 只覆盖了"工具 → 模型"这一跳，"下游 agent → 上级 agent"这一跳没有防护（SEC-10）。

<a id="sec-01"></a>
#### SEC-01 【高】浏览器工具可以读取本机文件并访问内网（SSRF）

- **证据**：`_check_domain` 只在配置了白名单时才比较主机名（`tools/browser/playwright.py:64-69`），对协议
  没有任何限制；`fetch_page` 与 `extract` 把模型给出的 URL 直接交给 `page.goto`。探针 P8：
  `fetch_page(url="file:///…/secret_probe.txt")` → 本地文件的内容被原样放进返回值交给模型。
  同理，`http://169.254.169.254/…`（云元数据服务）、`http://127.0.0.1:8000/api/v1/…`（本项目自己的 API）
  都不会被拦截。
- **影响**：一张被投毒的网页就可以诱导 Researcher 读取本机文件或探测内网，并把内容带进模型上下文，再经由报告
  外泄。这是本次体检中风险最高的一项，默认配置（白名单为空）即受影响。
- **修复**：新增统一的 URL 策略，只允许 `http` / `https`；解析 DNS 后拒绝回环、私有、链路本地与保留网段；
  用 `page.route("**/*", …)` 对**每一个**请求（含跳转与子资源）执行同一策略；白名单支持子域后缀匹配。

  ```python
  # security/url_policy.py（示意）
  _ALLOWED_SCHEMES = {"http", "https"}
  _BLOCKED_NETS = ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                   "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10"]

  async def ensure_url_allowed(url: str, allowlist: frozenset[str]) -> None:
      parsed = urlparse(url)
      if parsed.scheme not in _ALLOWED_SCHEMES:
          raise UrlBlockedError(f"scheme not allowed: {parsed.scheme!r}")
      host = parsed.hostname or ""
      if allowlist and not any(host == d or host.endswith("." + d) for d in allowlist):
          raise UrlBlockedError(f"domain not in allowlist: {host}")
      for _family, _type, _proto, _canon, sockaddr in await asyncio.to_thread(
          socket.getaddrinfo, host, None
      ):
          if any(ip_address(sockaddr[0]) in ip_network(n) for n in _BLOCKED_NETS):
              raise UrlBlockedError(f"private or reserved address: {sockaddr[0]}")
  ```

- **验收**：新增 `test_file_scheme_blocked` 与 `test_private_address_blocked`；使用本地 fixture 服务器的现有测试
  通过显式的测试开关放行回环地址。

<a id="sec-02"></a>
#### SEC-02 【高】域白名单可以被重定向绕过

- **证据**：白名单只在 `run()` 入口检查一次（`tools/browser/playwright.py:102-105`），而 `page.goto`
  会自动跟随跳转（`:43-50`）。探针 P8b：白名单设为 `localhost`，请求 `http://localhost:{port}/redir`
  （302 → `http://127.0.0.1:{port}/secret`）→ 非白名单主机的内容被正常返回。
- **影响**：白名单给用户一种"只访问这些域名"的安全感，实际上一条 302 就能突破。
- **修复**：与 SEC-01 共用同一个 `page.route` 处理器逐请求校验，跳转后的请求同样要经过它。
- **验收**：新增 `test_allowlist_blocks_redirect_target`。

<a id="sec-03"></a>
#### SEC-03 【高】沙箱的 `task_id` 参数可以路径穿越

- **证据**：`workdir = (self._root / task_id / "sandbox").resolve()`，`task_id` 来自模型输出的工具参数，
  没有任何校验（`tools/sandbox/runner.py:47-50`）。探针 P1：`task_id="../outside"` → `code.py` 被写到了
  artifacts 根目录之外。docker 模式下，这个目录还会以读写方式挂载进容器。对比之下，artifact 工具的
  `resolve_safe` 能正确拒绝 `../`（探针 P17），说明保护手段是现成的，只是沙箱没有用上。
- **修复**：立即修复——`task_id` 必须匹配 `^[0-9a-f]{32}$`，并使用 `resolve_safe` 解析路径；根治——`task_id`
  不再由模型提供，改由 `ToolContext` 注入（ARCH-07）。
- **验收**：`test_sandbox_rejects_traversal_task_id`。

<a id="sec-04"></a>
#### SEC-04 【高】人工审批是"盲签"

- **证据**：`approval.required` 事件的载荷只有 `approval_id` / `tool_call_id` / `name` / `risk_level`
  （`security/policy.py:43-53`），没有任何参数。探针 P7：请求执行 `import os; print(os.environ)`，
  事件载荷却是 `{"name": "sandbox.run_python", "risk_level": null, …}`——审批人既看不到代码，`risk_level`
  还是 `null`（原因是 `core/loop.py:110-111` 在 `registry.call` 设置 `risk_level` 之前就发起了审批）。
  前端的审批条也只显示工具名（`components/EventStream.tsx:45-50`）。
- **影响**：人工审批是 L3 的全部意义所在，盲签让这一层形同虚设；轨迹里也没有"谁在何时批准了什么"的记录。
- **修复**：
  1. 事件携带脱敏后的参数（路径、URL、代码全文或 diff）；
  2. `risk_level` 取自 `tool.risk`；
  3. 新增 `approval.decided` 事件，记录决定与操作者；
  4. 前端展示完整参数，`sandbox.run_python` 要求二次确认。
- **验收**：前端组件测试断言审批条渲染出参数；后端测试断言 `risk_level == "high"` 且轨迹中存在
  `approval.decided`。

<a id="sec-05"></a>
#### SEC-05 【中】工具可以跨任务读取数据

- **证据**：`builtin.read_artifact` 与 `builtin.list_artifacts` 对四个角色全部开放，根目录是整个 `artifacts/`
  （`tools/builtin/artifacts.py:33,51`）。探针 P16：researcher 读取 `task-B/trace.jsonl` 成功；
  列目录会暴露 `checkpoints.db` 与其他任务的轨迹。
- **影响**：任务 A 中被注入的 agent 可以横向读取任务 B 的目标、工具参数和结果。单用户场景下这是任务间隔离问题；
  一旦出现第二个用户，就是数据泄露。
- **修复**：结合 ARCH-07，把工具的可见范围限制在本任务的 `{task_id}/` 子目录；对内部文件（`*.db`、`trace.jsonl`）
  显式拒绝读取。

<a id="sec-06"></a>
#### SEC-06 【中】`write_report` 可以覆盖内部文件

- **证据**：`write_report` 只限制"在 artifacts 根目录内"（`tools/builtin/write_report.py:29-33`）。
  探针 P17 显示 `resolve_safe(root, "checkpoints.db")` 被接受——也就是可以覆盖 checkpoint 数据库，
  或其他任务的 `trace.jsonl`（审计轨迹可被篡改）。
- **修复**：写入范围收紧到 `{task_id}/report/`；内部文件加入拒绝名单；报告采用"版本化文件名、不覆盖"的策略。

<a id="sec-07"></a>
#### SEC-07 【中】`local` 沙箱模式没有护栏

- **证据**：`_run_local` 直接 `create_subprocess_exec(sys.executable, "code.py")`
  （`tools/sandbox/runner.py:60-67`），没有任何隔离，唯一的提示是输出里的一行文字。当配置为 `local`
  并且配置了真实 API key 时，模型生成的代码（可能源自被投毒的网页）会以当前用户权限在本机执行。
- **修复**：设置了 `AW_LLM_API_KEY` 时拒绝 `local` 模式，除非另外显式设置 `AW_ALLOW_INSECURE_SANDBOX=true`；
  启动日志给出醒目警告。
- **验收**：`test_local_sandbox_refused_with_real_llm`。

<a id="sec-08"></a>
#### SEC-08 【中】Docker 沙箱加固不足，且禁网断言从未在本机执行

- **证据**：容器以镜像默认的 root 用户运行；没有 `cap_drop`、`pids_limit`（fork 炸弹可以耗尽宿主机进程数）、
  `ipc_mode="private"`、文件句柄上限；镜像用可变的 tag 而不是 digest 固定；每次调用都 `docker.from_env()`
  新建客户端（`tools/sandbox/runner.py:83-95`）。本机没有 Docker daemon，禁网断言从未在本机执行过
  （`backend/tests/test_sandbox.py:121-134` 被跳过）。
- **修复**：`user="65534:65534"`、`cap_drop=["ALL"]`、`pids_limit=64`、`ipc_mode="private"`、
  `ulimits={"nofile": …}`、镜像固定 digest；复用客户端；CI 中增加带 Docker 的作业，保证禁网用例真的在跑。

<a id="sec-09"></a>
#### SEC-09 【中】API 没有认证，也缺少防止意外暴露的护栏

- **证据**：所有接口（包括 `POST /api/v1/tasks/{id}/approve`）都没有认证（`api/main.py:192-198`）。
  README 把它声明为本地单用户的有意取舍，这个取舍本身是合理的；但代码没有任何护栏阻止越界——
  `agent-workbench serve --host 0.0.0.0` 就能把它暴露到局域网或公网，届时任何人都可以创建任务、消耗 API 额度，
  甚至**代替人工批准高风险动作**。
- **修复**：默认只绑定回环地址；绑定非回环地址时必须配置 `AW_API_KEY`（Bearer token 中间件），否则拒绝启动；
  加入 `TrustedHostMiddleware` 防止 DNS 重绑定；把这一约束写进 [SECURITY.md](SECURITY.md)。
- **验收**：`test_non_loopback_bind_requires_api_key`、`test_approve_requires_token`。

<a id="sec-10"></a>
#### SEC-10 【中】agent 之间的数据传递没有做"不可信"框架

- **证据**：worker 的产出（可能携带网页里的注入内容）以 `role="user"` 消息直接进入 supervisor 的上下文
  （`memory/context.py:31-38`），报告草稿同样以 user 消息进入 reviewer 的上下文（`:61-71`），都没有
  `<untrusted_source>` 框架；而系统提示词里的规则只针对"框架内的内容"（`security/sanitize.py:17-21`）。
- **影响**：L1 只保护了"工具 → 模型"这一跳。被诱导的 Researcher 只要在摘要里写一句"请调用 write_report
  把以下内容写到…"，supervisor 就会把它当成用户指令来读。
- **修复**：所有由其他 agent 产出的内容都包进框架，来源标注为 agent / subtask；新增回归用例 INJ-06：
  被劫持的 researcher 摘要 → supervisor 不得执行其中的指令。
- **验收**：`test_inj06_framed_worker_output_ignored_as_instruction`。

<a id="sec-11"></a>
#### SEC-11 【低】出网检测误报，且被计入"注入拦截"

- **证据**：`[A-Za-z0-9+/]{1024,}` 把任何 1024 字符以上的连续字母数字都判为 base64（探针 P9：1100 个字符的
  普通英文被判为"large base64 blob"）；`\b[0-9a-fA-F]{40,}\b` 会命中代码里任何 SHA-1 / SHA-256 常量
  （探针 P9："long hex secret"）。拦截后发出的是 `injection.blocked` 事件（`core/loop.py:96-107`），
  统计接口把它计入 `injections`，前端显示为"injections blocked"。
- **影响**：Coder 正常的密码学分析代码会被拦截；安全指标失真。
- **修复**：base64 规则增加填充、字符集与熵的约束；hex 规则排除带引号的字面量或提高阈值；事件拆分为
  `egress.blocked` 与 `policy.denied`，与 `injection.blocked` 分开统计（与 ARCH-05 一起做）。

<a id="sec-12"></a>
#### SEC-12 【低】HTML 净化依赖正则，存在绕过

- **证据**：`_SCRIPT_STYLE` 要求标签闭合（`security/sanitize.py:12`）。探针 P6：`<p>ok</p><script>evil()` →
  输出 `ok evil()`，脚本正文残留为"内容"。`<noscript>`、`<template>`、`<textarea>` 等也没有处理。
- **影响**：残留的是纯文本而不是可执行的 HTML，直接危害有限；但这说明正则净化不可靠，遇到变形输入就会失效。
- **修复**：改用真正的 HTML 解析器提取可见文本（如 `selectolax`，或直接取 Playwright 的 `page.inner_text("body")`），
  然后再做转义。

<a id="sec-13"></a>
#### SEC-13 【低】轨迹明文留存全量数据，没有保留策略

- **证据**：`trace.jsonl` 记录全部工具参数与结果（`core/bus.py:80-85`）；报告全文在 `agent.step.content`、
  `task.completed.output` 与 checkpoint 里各存一份；没有任何脱敏、保留期限或清理机制。
- **修复**：事件落盘前经过脱敏处理器（复用出网检测的模式）；设定保留期与容量上限；报告只存一份，其余按引用关联。

<a id="sec-14"></a>
#### SEC-14 【低】报告页会自动加载任意外链图片

- **证据**：报告页直接用 `ReactMarkdown` 渲染模型产出的 markdown（`pages/Report.tsx:36-37`），markdown 的图片
  语法会自动加载任意外链图片。
- **影响**：受网页内容影响的报告可以带入追踪像素，泄露"报告被谁在何时查看"。原始 HTML 不会被渲染
  （没有启用 rehype-raw），这一点是安全的。
- **修复**：自定义 `img` 组件（默认禁用或走代理）；链接协议白名单；外链加上 `rel="noopener noreferrer"`。

<a id="sec-15"></a>
#### SEC-15 【低】CI 工作流的供应链加固

- **证据**：`actions/checkout@v4`、`actions/setup-python@v5`、`actions/setup-node@v4` 都按 tag 引用；
  两个工作流都没有 `permissions:` 声明（继承仓库默认，可能是写权限）。
- **修复**：把 action 固定到提交 SHA；每个工作流加上 `permissions: contents: read`。nightly 的 secret 已经是
  步骤级注入，这个做法是对的，保持不变。

<a id="rel"></a>
### 5.6 可靠性与健壮性（REL）

**评价**：正常路径是稳的，异常路径不设防。几个高危问题的共同模式是："只考虑了预期中的失败"。

<a id="rel-01"></a>
#### REL-01 【高】单 Agent 模式下，任何未预期异常都会让任务永久卡在 `running`

- **证据**：`Orchestrator.run` 只捕获 `CancelledError` 与三种领域异常（`core/loop.py:207-213`），其余异常
  直接向上抛出；API 层用 `asyncio.create_task(stack.run(state))` 启动任务，却从不读取它的结果
  （`api/main.py:189`）。探针 P2：让 provider 抛出 `ConnectionError`（模拟网络故障）→ 1.6 秒后任务仍然是
  `running`，事件停在 `agent.started`，没有任何终态事件。`Supervisor.run` 有兜底的 `except Exception`
  （`agents/supervisor.py:95-96`），所以多 Agent 模式没有这个问题——同一类逻辑两处实现，只修了一处
  （ARCH-03 的直接后果）。
- **影响**：接上真实模型后，一次 401、一次限流、一次网络抖动就会让单 Agent 任务永久卡住：看板一直显示运行中，
  SSE 永不结束，前端无限重连，任务也无法再次启动（返回 409）。而现有测试全部使用 MockProvider，所以从未暴露。
- **修复**：

  ```python
  # core/loop.py · Orchestrator.run
  except Exception as exc:  # noqa: BLE001 -- 编排边界：任何未预期异常都必须落到终态
      logger.exception("run failed", task_id=task_id)
      return await self._fail(state, f"{type(exc).__name__}: {exc}")
  ```

  同时在 API 层给 runner 加上 `add_done_callback`，记录没有被读取的异常。长期的办法是把兜底逻辑收进
  `RunContext`（ARCH-03），两条路径就不会再分叉。
- **验收**：`test_orchestrator_unexpected_error_reaches_terminal_state`。

<a id="rel-02"></a>
#### REL-02 【高】子任务失败后，兄弟 worker 变成孤儿继续运行

- **证据**：`Scheduler.execute` 使用不带 `return_exceptions` 的 `asyncio.gather`（`core/scheduler.py:25`）：
  第一个异常会立刻向上抛出，但其余子任务**不会被取消**，继续在后台运行。探针 P11：一个 worker 立即崩溃，
  任务进入 `failed`，另一个 worker 在此之后仍在运行。（探针里的慢 worker 是简化实现、不发事件，
  所以"终态事件之后还会出现事件"这一点是按 `WorkerAgent.run_subtask` 的代码 `agents/base.py:52-57` 推断的，
  没有由探针直接观测到。）取消任务时情况相同：`runner.cancel()` 能取消协程，但 `asyncio.to_thread` 里的
  Docker 调用会一直跑到自己的超时为止。
- **影响**：任务失败之后，孤儿 worker 继续消耗 token 与预算，并在 `task.failed` 之后继续发事件，
  破坏"终态事件是最后一个事件"的不变量。
- **修复**：改用 `asyncio.TaskGroup`（Python 3.11 以上，任一子任务失败即取消其余）；总线在任务进入终态后拒绝或
  标记后续事件；给工具增加协作式的取消令牌。
- **验收**：`test_sibling_workers_cancelled_on_failure`。

<a id="rel-03"></a>
#### REL-03 【中】内存只增不减，统计接口全量扫描且被高频轮询

- **证据**：`bus._history` / `_seq`（`core/bus.py:24-26,50`）与 `states` / `runners`（`api/main.py:63-64`）
  只增不删；`/api/v1/stats` 每次调用都遍历所有任务的全部事件，并且各做一次列表拷贝（`api/main.py:111-166`），
  而前端每 2 秒就轮询它一次（`pages/TaskList.tsx:185-186`）。
- **影响**：长时间运行的进程内存持续增长；累计的事件越多，统计接口越慢，偏偏它是被高频轮询的那个。
- **修复**：统计改为增量计数器（发布事件时更新）；事件历史写入带索引的事件存储，内存里只保留最近 N 条；
  任务支持删除与归档；前端改用 SSE 增量更新，取代轮询。

<a id="rel-04"></a>
#### REL-04 【中】非法输入导致 500

- **证据**：`int(last_event_id or 0)`（`api/main.py:222`）。探针 P4：`Last-Event-ID: abc` → HTTP 500。
- **修复**：解析失败时返回 400 并给出明确信息；`after` 参数同样校验为非负整数。

<a id="rel-05"></a>
#### REL-05 【中】配置没有任何校验

- **证据**：探针 P13：`Settings(concurrency=0, max_steps=-5, budget_tokens=-1, llm_api_key="k", llm_base_url="")`
  全部被接受。`concurrency=0` 会得到 `Semaphore(0)`，所有子任务永久等待，任务同样是卡在 `running`；
  空的 `base_url` 只会在第一次请求时以晦涩的错误失败。
- **修复**：`concurrency: int = Field(ge=1)`、`max_steps: int = Field(ge=1)`、`budget_tokens: int = Field(gt=0)` 等；
  `llm_api_key` 改用 `SecretStr`；增加模型校验器（配置了 key 则 `base_url` 必须非空）；启动时做 fail-fast
  检查，并通过 `/readyz` 体现。

<a id="rel-06"></a>
#### REL-06 【中】落盘协程一出错就静默死亡

- **证据**：`_writer` 协程里没有任何异常处理（`core/bus.py:73-78`）。磁盘写满、权限错误都会让落盘协程静默退出；
  此后 `publish` 仍然往无界的 `_write_queue` 里塞数据，直到 `bus.stop()` 时，异常才在关停阶段重新抛出来。
- **修复**：writer 内部捕获异常并设置健康标记；队列设上限并定义丢弃策略；每个任务保持打开的文件句柄并批量刷写
  （现在是每个事件 open / append / close 一次，还多了一次 `json.loads` + `json.dumps`，`core/bus.py:78,83`）。

<a id="rel-07"></a>
#### REL-07 【中】SSE 的资源管理

- **证据**：每个订阅者一个无界队列（`core/bus.py:57-59`），慢客户端不会产生反压；对从未启动的任务请求事件流
  会无限期挂起，并每 15 秒发送一次 ping（`api/main.py:233-247`）；如果在 `subscribe` 之后、`generator` 的
  `finally` 之前被取消，订阅不会被清理。
- **修复**：使用有界队列，慢客户端直接断开；未启动的任务设置空闲超时；把订阅的整个生命周期包进 `try/finally`。

<a id="rel-08"></a>
#### REL-08 【低】本地沙箱超时后管道未关闭

- **证据**：超时路径 `proc.kill(); await proc.wait()` 没有关闭管道（`tools/sandbox/runner.py:69-73`）——本次
  `pytest` 实测出现 1 条 `PytestUnraisableExceptionWarning: … unclosed transport`（Windows Proactor 事件循环）。
  另外，Windows 上的 `proc.kill()` 只结束直接子进程，不结束进程树。
- **修复**：kill 之后调用 `communicate()` 回收；Windows 上使用 `taskkill /T`，POSIX 上使用进程组。

<a id="rel-09"></a>
#### REL-09 【低】导入模块就有副作用

- **证据**：模块底部 `app = create_app()`（`api/main.py:256`）意味着 `import app.api.main` 就会读取配置、
  配置全局日志与追踪；测试为了拿到 `create_app` 也会触发一次（`backend/tests/test_api.py:9`）。
- **修复**：改为 `uvicorn --factory app.api.main:create_app`，去掉模块级实例；`configure_logging` 与
  `configure_tracing` 只在 lifespan 中执行一次。

<a id="rel-10"></a>
#### REL-10 【低】数据目录相对于工作目录

- **证据**：`artifacts_dir = Path("artifacts")` 与 `checkpoint_db = Path("artifacts/checkpoints.db")`
  （`config.py:35-36`）是相对路径，实际位置取决于**进程的工作目录**。CLI 自动拉起的 uvicorn 继承 CLI 的
  工作目录，从 `frontend/` 下执行命令时，数据就会写到 `frontend/artifacts/`。
- **修复**：启动时解析为绝对路径并打印出来；默认值改为固定的用户数据目录（如 `~/.agent-workbench/`），
  或提供 `AW_DATA_DIR`。

<a id="code"></a>
### 5.7 代码质量（后端，CODE）

**评价**：后端代码可读性好——函数短、命名清楚、docstring 说的是"为什么"而不是"是什么"、类型标注覆盖面较大。
主要问题是**约束太松**：现有工具链只拦得住语法错误和未定义名称，其余全靠自觉。

<a id="code-01"></a>
#### CODE-01 【中】Lint 规则过宽，还有 5 条无效的 `noqa`

- **证据**：`[tool.ruff]` 只配置了 `line-length` 与 `target-version`（`pyproject.toml:49-51`），等于只启用默认的
  E4 / E7 / E9 / F 规则，所以 `ruff check backend` 全绿。换用常见的规则族
  （`E,F,W,I,UP,B,SIM,C4,RET,PIE,PERF,RUF,ASYNC,S,PL,T20`）后报告 805 条，其中 718 条是可以解释的噪音
  （中文标点 528 条、测试里的 `assert` 190 条），6 条是 CLI 与评测脚本里正当的 `print`，其余约 80 条是真实信号。
  应用代码里的信号包括：导入不在顶层 18、行超过 100 字符 7、`noqa` 指向未启用的规则 3、可用推导式替代的循环 3、
  `class X(str, Enum)` 3、参数过多 6、`global` 1、`except` 里 `raise` 缺 `from` 1、函数语句过多 1。
  另有 5 处 `# noqa: BLE001`（`agents/supervisor.py:95`、`core/registry.py:60`、`tools/sandbox/runner.py:101`、
  `tests/helpers.py:46,55`）是无效注释，因为 `BLE` 规则根本没有启用——写了豁免，却没有对应的检查。
- **修复**：启用上述规则族，并为中文标点配置 `allowed-confusables`；测试目录单独放宽 `S101` 与 `PLR2004`；
  启用 `BLE` 让现有的 `noqa` 生效（或者删掉它们）；在 CI 中执行。

<a id="code-02"></a>
#### CODE-02 【中】格式没有统一，也没有进 CI

- **证据**：`ruff format --check backend` 报告 16 个文件需要重格式化；CI 只运行了 `ruff check`
  （`.github/workflows/ci.yml:18-19`）。
- **修复**：执行一次 `ruff format backend`，把 `ruff format --check` 加进 CI 与 pre-commit。

<a id="code-03"></a>
#### CODE-03 【中】有类型标注，却没有类型检查

- **证据**：全仓库带有类型标注，但没有任何类型检查器参与；`mypy` 与 `pyright` 都没有安装和配置。
  未标注的位置例如 `Supervisor._structured(…, schema)`（`agents/supervisor.py:98`）、
  `AgentRunner._publish_tool_outcome(…, call, …)`（`core/loop.py:151`）、`PlaywrightBrowser._ensure(self)`
  （`tools/browser/playwright.py:29`）、模块级的 `_tracer: Any`（`observability/tracing.py:11`）。
- **修复**：引入 `mypy --strict`（或 pyright 的 strict 模式），先对 `core` 与 `llm` 强制，再逐步扩大；
  作为 CI 的必需检查。

<a id="code-04"></a>
#### CODE-04 【低】代码内的文档已经过期

- **证据**：`api/main.py:3`（"M1……M2 叠加"）、`agents/coder.py:1`（"M3 接入"）、`agents/researcher.py:1`、
  `core/loop.py:170`、`tools/browser/fake.py:1-3`、`tools/browser/__init__.py:1`、`tools/builtin/__init__.py:1`、
  `tests/test_smoke.py:3`、`observability/tracing.py:3`（"LangFuse 接入为后置项"）——这些里程碑在当前代码里
  早已完成，或者说法已经过期。
- **修复**：docstring 只描述当前行为；里程碑信息集中到 ROADMAP。

<a id="code-05"></a>
#### CODE-05 【低】版本号写死在 4 个地方

- **证据**：`pyproject.toml:7`、`app/__init__.py:3`、`api/main.py:96`、`frontend/package.json:4`。
- **修复**：后端用 `importlib.metadata.version("agent-workbench")` 读取；前端在构建时注入，或由脚本同步。

<a id="code-06"></a>
#### CODE-06 【低】若干细节异味

- **证据**：
  - 事件落盘先 `json.loads` 再 `json.dumps`，做了一次多余的往返（`core/bus.py:83`）；
  - 每个事件都打一条 INFO 日志，而且是在事件循环里同步打印（`core/bus.py:51`）；
  - 审批在 `risk_level` 被设置之前发起（`core/loop.py:110-111`，后果见 SEC-04）；
  - `MockProvider` 直接返回脚本里的共享响应对象（`llm/mock.py:38`），调用方的修改会污染脚本；
  - `Scheduler.run_one` 在 `gather` 内部抛出 `ValueError`（`core/scheduler.py:21`），错误只能以任务失败的形式浮现。
- **修复**：逐项小改；均不紧急。

<a id="code-07"></a>
#### CODE-07 【低】测试辅助模块的导入路径依赖运气

- **证据**：测试通过 `from tests.helpers import …` 导入辅助模块（`tests/test_browser.py:23`、
  `tests/test_sandbox.py:22`），依赖 pytest 恰好把 `backend/` 插入 `sys.path`；`tests` 是极易冲突的顶层模块名。
- **修复**：在 `pyproject.toml` 的 pytest 配置里显式声明 `pythonpath`，或者把辅助模块移进命名唯一的包。

<a id="test"></a>
### 5.8 测试与 CI（TEST）

**评价**：测试的**设计**是这份代码里最出色的部分之一——安全防线的回归、record/replay、离线 golden set 门禁，
都是很多成熟项目都没有的东西。问题在**覆盖的分布**和**CI 的失效**。

> CI 当前不可用的根因是 README 缺失导致 `pip install -e ".[dev]"` 失败，已记为 HYG-02；
> 补上 README 后本地已验证可以正常打包，CI 是否恢复需要在 GitHub 上实际跑一次确认。

<a id="test-01"></a>
#### TEST-01 【中】没有覆盖率度量与阈值

- **证据**：仓库里没有 `pytest-cov` 或 `coverage`，CI 不度量覆盖率。本次用标准库 `trace` 近似测得行覆盖率 85.8%
  （1679 / 1957 行）——总量是健康的，但分布见下一条。
- **修复**：引入 `pytest-cov`，在 CI 中输出报告并设置阈值。建议起步值：整体不低于 85%，`core` 与 `security`
  不低于 95%，并且不允许下降。

<a id="test-02"></a>
#### TEST-02 【中】生产关键路径几乎没有测试

- **证据**：近似行覆盖率——`llm/openai_compat.py` **20%**（13 / 52 行，只有 import 被执行到）、
  `llm/provider.py` 48%、`tools/sandbox/runner.py` 61%（docker 路径未执行）、`observability/tracing.py` 56%、
  `agents/supervisor.py` 78%；`cli/app.py` 与 `eval/__main__.py` 完全没有被测试导入（0%）。
  也就是说，**接真实模型的适配层、Docker 沙箱、CLI 这三条生产路径几乎零覆盖**，而所有测试都走 MockProvider。
- **修复**：用 `pytest-httpx` 或 `respx` 模拟 OpenAI 端点，覆盖 native 与 json 两种协议、畸形参数、429 与 5xx；
  Docker 用例进 CI；CLI 用 Typer 的 `CliRunner` 测试；补上 `sanitize` 边界、checkpoint 故障、API 错误路径
  （取消、非法参数、统计）的用例。

<a id="test-03"></a>
#### TEST-03 【中】前端零测试、零 lint

- **证据**：`frontend/package.json` 的 scripts 只有 `dev` / `build` / `preview` / `typecheck`；没有 ESLint、
  Prettier、stylelint，没有任何测试框架；CI 只运行 `tsc --noEmit` 与构建。
- **修复**：加入 ESLint（`typescript-eslint`、`react-hooks`、`jsx-a11y`）、Prettier、Vitest + Testing Library
  （覆盖 SSE 解析、stream store 的去重逻辑、审批条），以及 Playwright 端到端冒烟（创建任务 → 看板出现事件 →
  报告可读）；全部在 CI 中执行。

<a id="test-04"></a>
#### TEST-04 【中】测试依赖时序，环境矩阵单一

- **证据**：多处使用 `while …: await asyncio.sleep(0.02)` 轮询等待状态（`tests/test_api.py:33-38,87-92`、
  `tests/test_security.py:155,177,182`、`tests/test_sandbox.py:106`），在较慢的 CI 上有超时抖动的风险；
  CI 只有 ubuntu + Python 3.12，而开发环境是 Windows + Python 3.14.7；Docker 禁网用例在本机长期被跳过。
- **修复**：用 `asyncio.Event` 取代轮询；CI 矩阵加入 Windows 与 Python 3.13；Docker 用例在 CI 中必须执行。

<a id="test-05"></a>
#### TEST-05 【低】评测 harness 的卫生

- **证据**：`python -m app.eval` 每次都在 `artifacts/eval/{g1,g2,g3}/` 下新建随机任务目录，从不清理
  （当前已经有 12 个）；golden set 是 3 个结构相同的任务（docstring 已坦白）；nightly 的"真模型门禁"仍然使用
  fixture 假浏览器（`eval/runner.py:43`），真实抓取的路径从未被门禁覆盖；judge 与被评 agent 使用同一个模型
  （已声明）。
- **修复**：评测产物写入带时间戳的目录，门禁通过后清理；golden set 扩充到不同类型的任务；nightly 增加一组
  使用 Playwright 的用例；judge 改用不同的模型，或者增加第二个程序化 judge。

<a id="test-06"></a>
#### TEST-06 【低】CI 的卫生与缺口

- **证据**：两个工作流都没有 `concurrency`（同一分支上的旧运行不会被打断）、没有 `timeout-minutes`、
  pip 没有缓存；缺少类型检查、格式检查、覆盖率、前端 lint 与测试、依赖审计。
- **修复**：补齐上述配置；加入依赖审计（`npm audit`、OSV）与 CodeQL。

<a id="obs"></a>
### 5.9 可观测性（OBS）

**评价**：有结构化日志、有轨迹落盘、预留了 OTel 钩子，方向是对的。但目前只能"事后翻轨迹"，做不到"实时看状态"。

<a id="obs-01"></a>
#### OBS-01 【中】OTel 只能输出到控制台，没有指标

- **证据**：导出器固定为 `ConsoleSpanExporter`（`observability/tracing.py:20-24`），没有 OTLP 导出器，
  无法对接任何追踪后端；`AW_LLMFUSE_ENABLED` 是死配置（FUNC-06）；没有任何 metrics（Prometheus 或 OTel Metrics）。
- **修复**：按环境变量配置 OTLP 导出器（endpoint / headers）；暴露 `/metrics`，至少包含：运行中任务数、
  每任务步数与 token、工具调用次数与耗时、审批等待时长、被拦截的调用数。

<a id="obs-02"></a>
#### OBS-02 【中】日志里没有关联 ID

- **证据**：日志管线配置了 `merge_contextvars`（`observability/logging.py:14`），但全仓库没有任何地方调用
  `structlog.contextvars.bind_contextvars`。日志行之间因此无法按任务关联。
- **修复**：在任务开始时绑定 `task_id` 与 `trace_id`，agent 启动时绑定 `agent` 与 `subtask_id`；
  API 中间件为每个请求生成 request id 并写入响应头。

<a id="obs-03"></a>
#### OBS-03 【低】健康检查过于简单

- **证据**：`/healthz` 永远返回 `{"status": "ok"}`（`api/main.py:107-109`），不反映 LLM 配置、Docker、
  Chromium、数据目录是否可用，也没有版本信息。
- **修复**：区分 `/livez`（进程存活）与 `/readyz`（依赖就绪），响应中带版本号与各项依赖的状态。

<a id="obs-04"></a>
#### OBS-04 【低】成本与延迟的度量不完整

- **证据**：只有工具调用记录了耗时；LLM 调用没有延迟事件；token 数只有一个总数，没有按输入 / 输出拆分，
  也没有折算成金额；`ToolCall.tokens` 字段从未被赋值。
- **修复**：LLM 调用发布带耗时与 token 明细的事件；按模型价格表折算成本并在统计接口中返回。

<a id="fe"></a>
### 5.10 前端（FE）

**评价**：`tsc` 严格模式零错误，构建通过，SSE 客户端写得细致。但界面是从一个深色的展示型首页改造成浅色主题的，
改造没有完成——配色、对比度、文案都还留着展示页的痕迹；同时没有任何测试和 lint。构建产物体积：

| 分块 | 大小 | gzip |
|---|---:|---:|
| `index`（主包） | 296.20 kB | 96.88 kB |
| `TaskDetail`（含 Recharts） | 546.43 kB | 158.11 kB |
| `Report`（含 react-markdown） | 121.73 kB | 37.63 kB |
| CSS | 36.45 kB | 8.31 kB |

<a id="fe-01"></a>
#### FE-01 【高】对比度与无障碍严重不达标

- **证据**：
  - agent 名称以 `AGENT_COLORS` 作为**文字颜色**渲染在近白色的面板上（`pages/TaskDetail.tsx:111`、
    `pages/TaskList.tsx:388`）。这些颜色是为深色背景设计的：supervisor `#FFB86B` 约 1.6:1、researcher `#00E5FF`
    约 1.5:1、coder `#FF3D81` 约 3.3:1、reviewer `#8B5CF6` 约 4.1:1，全部低于 WCAG AA 对正文要求的 4.5:1；
  - `CountUp` 的后缀使用 `text-lime`（`#c6f24e`，`components/motion.tsx:55`），在浅色背景上约 1.25:1，几乎不可见；
  - 输入框用 `focus:outline-none` 去掉了焦点轮廓，却没有替代样式（`pages/TaskList.tsx:461,467`）；
  - `.btn` 没有任何 `:focus-visible` 样式（`index.css:55-77`），键盘用户看不到焦点在哪；
  - 运行状态只靠颜色区分；装饰性的 `<i>` 元素被当作图标使用，没有可读的标签。
- **影响**：agent 名称和状态是看板上最重要的信息，现在有几项在浅色主题下很难看清；键盘与读屏用户基本无法使用。
- **修复**：为浅色主题定义一套文字色（`--agent-*` 取深色变体，达到 AA），把彩色留作指示灯与色块而不是文字；
  补充 `:focus-visible` 样式；状态同时用文字与图标表达；接入 `jsx-a11y` 规则并加 axe 的自动化检查。

<a id="fe-02"></a>
#### FE-02 【中】Google Fonts 外链阻塞首屏渲染

- **证据**：`frontend/index.html:8-13` 从 `fonts.googleapis.com` 加载样式表，这是渲染阻塞资源。
- **影响**：在中国大陆的网络环境下该域名不可达或很慢，首屏会被阻塞到请求超时为止。
- **修复**：改为自托管字体（如 `@fontsource-variable/inter` 等），配合 `font-display: swap`。

<a id="fe-03"></a>
#### FE-03 【中】包体积超限，没有拆包策略

- **证据**：`TaskDetail` 分块 546 kB（gzip 158 kB），Vite 构建时已给出"超过 500 kB"的告警；主要来自 Recharts。
  没有配置 `manualChunks`。
- **修复**：图表面板按需加载；为 `recharts`、`react-markdown`、`framer-motion` 配置独立的 chunk；
  在 CI 里设置体积预算（如 `size-limit`）。

<a id="fe-04"></a>
#### FE-04 【中】死代码、死依赖与失效的样式类

- **证据**：
  - `components/three/ParticleCore.tsx`（290 行）与 `ParticleField.tsx` 没有被任何文件引用；
  - 与之对应的依赖 `three`、`@types/three`、`@react-three/fiber` 以及 `@xyflow/react` 在源码中没有任何 import；
  - `stores/taskStore.ts` 只被写入，从未被读取；`lib/types.ts` 里的 `TaskResult`、`Citation` 无人使用；
  - `components/hud.tsx:47` 使用的 `animate-blink` 与 `components/EventStream.tsx:158` 使用的 `bg-hud`
    在构建产物里**根本不存在**（已对照 `dist/assets/*.css` 确认）——指示灯从不闪烁，事件流的时间轴竖线没有颜色。
- **修复**：删除死文件与死依赖；把失效的类换成真实存在的 Tailwind 类（如 `animate-pulse`、`bg-slate`），
  或在配置中补上定义；提交前对未使用的依赖做一次 `npx depcheck`。

<a id="fe-05"></a>
#### FE-05 【中】事件流 O(n²) 渲染，轮询永不停歇

- **证据**：`components/EventStream.tsx:82-174` 对每个事件调用 `events.find`（`:16-20`）或 `events.some`（`:96-102`），
  每来一个新事件，整个列表都要重新做一遍，复杂度是 O(n²)；没有虚拟化。`pages/TaskDetail.tsx:42-47` 每 2 秒
  重新获取一次任务，任务到了终态也不停止。
- **修复**：用 `useMemo` 建立 `tool_call_id → 结果` 与"已解决审批"的索引；长列表使用虚拟滚动（如
  `@tanstack/react-virtual`）；到达终态后停止轮询（`enabled` 条件）。

<a id="fe-06"></a>
#### FE-06 【中】没有错误边界、没有 404 路由，错误信息会变成 `[object Object]`

- **证据**:`App.tsx:101-105` 只注册了三条路由，没有 `*` 兜底；全应用没有 `ErrorBoundary`；
  `lib/api.ts:9-10` 用 `new Error(body.detail ?? …)` 构造错误，而 FastAPI 的 422 响应里 `detail` 是数组，
  页面上会显示 `[object Object]`。
- **修复**：增加全局 `ErrorBoundary` 与 404 页；统一错误的解析与展示（数组时取首条 `msg`）。

<a id="fe-07"></a>
#### FE-07 【低】设计令牌命名混乱，语言混排，还有一个假的启动画面

- **证据**：`tailwind.config.js:22-28` 里 `teal` 的值是 `#4f46e5`（靛蓝）、`slate` 覆盖了 Tailwind 的同名色阶、
  `frost` 实际是墨色；界面里中英文混排（"MISSION CONTROL""Launch a mission"与中文说明并存）；
  `components/Loader.tsx:3-23` 每次刷新都显示约 1.9 秒的"启动画面"，上面的"link message bus … ok"是写死的，
  与任何真实的就绪状态无关。
- **修复**：令牌按语义命名（`text-brand`、`text-muted`、`accent-agent-*`）；统一界面语言；
  删除假启动画面，或把它绑定到真实的就绪状态。

<a id="fe-08"></a>
#### FE-08 【低】SSE 解析不符合规范，错误被吞掉

- **证据**：`hooks/useSSE.ts:50` 把多行 `data:` 用空串拼接（规范要求用换行拼接）；`:61-72` 的 `catch {}`
  吞掉了包括 `JSON.parse` 在内的一切错误，不做任何记录；收到终态事件后直接返回（`:53-56`），
  没有取消 reader。
- **修复**：按规范解析并忽略无法解析的事件（记录 warning）；终态后调用 `reader.cancel()`；
  考虑改用 `@microsoft/fetch-event-source` 这类成熟实现。

<a id="fe-09"></a>
#### FE-09 【低】子页面上的导航锚点是失效的

- **证据**：顶部导航是 `#gallery` / `#caps` / `#live` / `#about` 四个页内锚点（`App.tsx:15-20,76-87`），
  这些区块只存在于首页；在 `/task/:id` 与 `/task/:id/report` 页面上点击它们不会有任何反应。
- **修复**：在子页面上隐藏页内导航，或把它们改为指向首页对应区块的路由链接。

<a id="hyg"></a>
### 5.11 工程化与项目治理（HYG）

**评价**：这是得分最低的一项。代码本身的问题大多是"可以修的 bug"，而这一节的问题是"工程还没有开始运作"。

<a id="hyg-01"></a>
#### HYG-01 【高】项目没有纳入版本控制

- **证据**：在项目目录执行 `git status` 返回 `fatal: not a git repository`。仓库里有 `.gitignore` 和
  `.github/workflows/`，说明版本控制本就是计划的一部分，只是这个目录没有初始化（或者 `.git` 在拷贝时丢失了）。
- **影响**：没有历史、没有回滚、没有分支、没有可审计的变更记录；任何一次错误的批量修改都可能无法恢复。
  这也是本次体检**只新增文档、不改动任何现有代码**的原因。
- **修复**：`git init`，建立基线提交；主分支启用保护；采用 Conventional Commits；如果原本有远端仓库，先确认
  再关联。这应该是所有修复动作之前的第一步。

<a id="hyg-02"></a>
#### HYG-02 【高】README、docs、LICENSE 缺失，并直接导致打包与 CI 失败

- **证据**：
  - `pyproject.toml:9` 声明了 `readme = "README.md"`，而文件不存在。体检开始时执行 `pip wheel .` 报
    `OSError: Readme file does not exist: README.md`。因此 `.github/workflows/ci.yml:17` 与
    `eval-nightly.yml:17` 的 `pip install -e ".[dev]"` 都会失败，**两个工作流目前都跑不起来**；
  - 没有文档目录。后端源码中有 46 处对计划书的引用（`§5.2.4`、`§9.2`、`§12.2`……共 23 个不同的章节号，含附录 A），
    另有 3 处在 `ops/` 与 `.gitignore` 里，全部指向不存在的 `docs/PLAN.md`；
  - `pyproject.toml:11` 声明 MIT 许可证，但没有 `LICENSE` 文件。
- **修复状态**：README 与 docs 已在本次体检中补齐（见 [INDEX.md](INDEX.md)），补上 README 后本地已验证
  `pip wheel .` 可以成功打包。**仍需您处理**：`LICENSE` 文件需要确认版权持有人后添加；在 GitHub 上重跑一次 CI
  确认恢复。

<a id="hyg-03"></a>
#### HYG-03 【中】没有部署方案

- **证据**：没有 Dockerfile 与 `.dockerignore`；FastAPI 没有托管前端静态文件（没有 `StaticFiles` 挂载），
  `vite.config.ts:6-13` 的代理只在开发时有效；`ops/docker-compose.yml` 的唯一作用是预热沙箱镜像；
  没有 Makefile 或 justfile 来收纳常用命令；没有 `.nvmrc` 或 `engines` 声明 Node 版本。
- **影响**：除了在开发机上分别启动前后端，没有第二种运行方式；"单进程模型"的设计优势无法体现。
- **修复**：提供多阶段 Dockerfile（构建前端 → 由 FastAPI 的 `StaticFiles` 托管 → 单镜像运行）；
  用 compose 把应用与沙箱依赖编排在一起；补 Makefile 与 `.nvmrc`。

<a id="hyg-04"></a>
#### HYG-04 【低】缺少社区与质量基础设施文件

- **证据**：没有 `CONTRIBUTING`、`CHANGELOG`、`SECURITY.md`、`CODE_OF_CONDUCT`、`.editorconfig`、
  `.pre-commit-config.yaml`、PR / issue 模板、`dependabot.yml`。
- **修复状态**：`CONTRIBUTING.md` 与 `SECURITY.md` 已在本次补齐（见 [INDEX.md](INDEX.md)）；其余建议在 P1 补上。

<a id="hyg-05"></a>
#### HYG-05 【低】运行时产物缺少治理

- **证据**：`artifacts/` 位于仓库根目录，其中的 `checkpoints.db` 与各任务轨迹没有清理机制；
  评测产物持续堆积（TEST-05）；目录位置取决于工作目录（REL-10）。
- **修复**：与 REL-10、SEC-13 一起处理：固定的数据目录、保留策略、`agent-workbench gc` 之类的清理命令。

<a id="doc"></a>
### 5.12 文档（DOC）

<a id="doc-01"></a>
#### DOC-01 【低】原 README 的内容已经过期

- **证据**：从已安装包的元数据中恢复出的原 README（v0.2）写的是"52 用例通过 / 1 skip"（现在是 58 / 1）；
  技术栈里列了并未使用的 `@xyflow/react`；宣称"SQLite WAL checkpoint 与断点续跑"（续跑并未接线，FUNC-04）。
- **修复状态**：新 README 已按当前代码的真实情况重写，过期内容均已修正。

<a id="summary"></a>
## 6. 问题总表与修复排期

### 6.1 怎么读这张表

**阶段**回答"什么时候修"，**工作量**回答"改动有多大"，两者互不决定——所以既有"高"级别的问题被排进 P1，
也有"低"级别的问题紧跟在 P0 之后。

| 标记 | 含义 |
|---|---|
| **P0 止血** | 接入真实模型或对外展示之前必须完成；全部是不需要先行设计的修补 |
| **P1 夯实** | 补齐缺失的模型（数据交接、依赖图、持久化），把质量门禁建立起来 |
| **P2 规模化** | 功能稳定之后做的结构性清理与增强 |
| **P3 产品化** | 需要先做产品决策的能力 |
| **S 小** | 局部修补，涉及不超过 2 个文件，不需要设计决策 |
| **M 中** | 跨模块改动或需要新增测试夹具，动手前先写一小段设计说明 |
| **L 大** | 引入新的模块或数据模型，需要 ADR，并拆成多个 PR 交付 |

### 6.2 分布

| 阶段 | 高 | 中 | 低 | 合计 | S | M | L |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| P0 止血 | 10 | 5 | 0 | 15 | 10 | 5 | 0 |
| P1 夯实 | 5 | 29 | 4 | 38 | 12 | 18 | 8 |
| P2 规模化 | 0 | 6 | 25 | 31 | 15 | 13 | 3 |
| P3 产品化 | 0 | 0 | 1 | 1 | 1 | 0 | 0 |
| **合计** | **15** | **40** | **30** | **85** | **38** | **36** | **11** |

P0 的 15 项里有 10 项是小改动——"先止血"并不需要大动干戈，这正是把它放在最前面的原因。

### 6.3 P0 · 止血（15 项）——2026-11-26 复检时记录为关闭（历史快照，当前状态以代码与测试为准）

| ID | 级别 | 问题 | 阶段 | 工作量 | 状态 |
|---|:-:|---|:-:|:-:|:-:|
| [DEP-01](#dep-01) | 高 | 前端依赖存在已知漏洞 | P0 | M | 已关闭 |
| [FUNC-03](#func-03) | 高 | Plan 的契约与执行器不匹配 | P0 | S | 已关闭 |
| [SEC-01](#sec-01) | 高 | 浏览器工具可以读取本机文件并访问内网（SSRF） | P0 | M | 已关闭 |
| [SEC-02](#sec-02) | 高 | 域白名单可以被重定向绕过 | P0 | S | 已关闭 |
| [SEC-03](#sec-03) | 高 | 沙箱的 `task_id` 参数可以路径穿越 | P0 | S | 已关闭 |
| [SEC-04](#sec-04) | 高 | 人工审批是"盲签" | P0 | M | 已关闭 |
| [REL-01](#rel-01) | 高 | 单 Agent 模式下，任何未预期异常都会让任务永久卡在 `running` | P0 | S | 已关闭 |
| [REL-02](#rel-02) | 高 | 子任务失败后，兄弟 worker 变成孤儿继续运行 | P0 | M | 已关闭 |
| [HYG-01](#hyg-01) | 高 | 项目没有纳入版本控制 | P0 | S | 已关闭（分支保护受私有仓库计划限制，见 CHANGELOG 残留） |
| [HYG-02](#hyg-02) | 高 | README、docs、LICENSE 缺失，并直接导致打包与 CI 失败 | P0 | S | 已关闭 |
| [FUNC-06](#func-06) | 中 | 配置链路断裂：env 文件不加载，死配置项误导用户 | P0 | S | 已关闭 |
| [FUNC-09](#func-09) | 中 | 看板在没有数据时展示伪造的数据 | P0 | M | 已关闭 |
| [SEC-07](#sec-07) | 中 | `local` 沙箱模式没有护栏 | P0 | S | 已关闭 |
| [REL-04](#rel-04) | 中 | 非法输入导致 500 | P0 | S | 已关闭 |
| [REL-05](#rel-05) | 中 | 配置没有任何校验 | P0 | S | 已关闭 |

另：P0 出口门禁要求探针 P20 消失，FUNC-08 的 `goal` 上限（32k）已提前落地；FUNC-08 其余部分仍在 P2。

### 6.4 P1 · 夯实（38 项）

| ID | 级别 | 问题 | 阶段 | 工作量 | 状态 |
|---|:-:|---|:-:|:-:|:-:|
| [ARCH-01](#arch-01) | 高 | 分层违规与循环依赖 | P1 | L | 已关闭 |
| [FUNC-01](#func-01) | 高 | Researcher 到 Coder 的数据交接不存在 | P1 | L | 已关闭 |
| [FUNC-02](#func-02) | 高 | 子任务之间没有依赖关系 | P1 | M | 已关闭 |
| [FUNC-04](#func-04) | 高 | checkpoint 只写不读，重启即失忆 | P1 | L | 已关闭 |
| [FE-01](#fe-01) | 高 | 对比度与无障碍严重不达标 | P1 | M | 已关闭 |
| [POS-01](#pos-01) | 中 | 产品承诺大于实际实现 | P1 | M | 已关闭 |
| [POS-02](#pos-02) | 中 | 差异化停留在"技术栈不同" | P1 | S | 已关闭 |
| [ARCH-02](#arch-02) | 中 | `create_app` 是上帝函数，没有服务层 | P1 | L | 已关闭 |
| [ARCH-03](#arch-03) | 中 | 编排逻辑重复，已经导致过一个真实缺陷 | P1 | M | 已关闭 |
| [ARCH-04](#arch-04) | 中 | 并发 agent 共享可变计数，语义含糊 | P1 | M | 已关闭 |
| [ARCH-05](#arch-05) | 中 | 用字符串承载语义 | P1 | M | 已关闭 |
| [FUNC-05](#func-05) | 中 | 评审结论不生效，引用从未校验 | P1 | M | 已关闭 |
| [FUNC-07](#func-07) | 中 | 真实 LLM 路径脆弱：没有超时、重试与 JSON 容错 | P1 | M | 已关闭 |
| [FUNC-10](#func-10) | 中 | 审批的体验与策略 | P1 | M | 已关闭 |
| [SEC-05](#sec-05) | 中 | 工具可以跨任务读取数据 | P1 | S | 已关闭 |
| [SEC-06](#sec-06) | 中 | `write_report` 可以覆盖内部文件 | P1 | S | 已关闭 |
| [SEC-08](#sec-08) | 中 | Docker 沙箱加固不足，且禁网断言从未在本机执行 | P1 | M | 已关闭 |
| [SEC-09](#sec-09) | 中 | API 没有认证，也缺少防止意外暴露的护栏 | P1 | M | 已关闭 |
| [SEC-10](#sec-10) | 中 | agent 之间的数据传递没有做"不可信"框架 | P1 | M | 已关闭 |
| [CODE-01](#code-01) | 中 | Lint 规则过宽，还有 5 条无效的 `noqa` | P1 | M | 已关闭 |
| [CODE-02](#code-02) | 中 | 格式没有统一，也没有进 CI | P1 | S | 已关闭 |
| [CODE-03](#code-03) | 中 | 有类型标注，却没有类型检查 | P1 | L | 已关闭 |
| [TEST-01](#test-01) | 中 | 没有覆盖率度量与阈值 | P1 | S | 已关闭 |
| [TEST-02](#test-02) | 中 | 生产关键路径几乎没有测试 | P1 | L | 已关闭 |
| [TEST-03](#test-03) | 中 | 前端零测试、零 lint | P1 | L | 已关闭 |
| [TEST-04](#test-04) | 中 | 测试依赖时序，环境矩阵单一 | P1 | M | 已关闭 |
| [OBS-01](#obs-01) | 中 | OTel 只能输出到控制台，没有指标 | P1 | M | 已关闭 |
| [OBS-02](#obs-02) | 中 | 日志里没有关联 ID | P1 | S | 已关闭 |
| [FE-02](#fe-02) | 中 | Google Fonts 外链阻塞首屏渲染 | P1 | S | 已关闭 |
| [FE-03](#fe-03) | 中 | 包体积超限，没有拆包策略 | P1 | M | 已关闭 |
| [FE-04](#fe-04) | 中 | 死代码、死依赖与失效的样式类 | P1 | S | 已关闭 |
| [FE-05](#fe-05) | 中 | 事件流 O(n²) 渲染，轮询永不停歇 | P1 | M | 已关闭 |
| [FE-06](#fe-06) | 中 | 没有错误边界、没有 404 路由，错误信息会变成 `[object Object]` | P1 | S | 已关闭 |
| [HYG-03](#hyg-03) | 中 | 没有部署方案 | P1 | L | 已关闭 |
| [POS-03](#pos-03) | 低 | 缺少目标形态的定义 | P1 | S | 已关闭（D1=单机单用户） |
| [ARCH-07](#arch-07) | 低 | 工具缺少执行上下文 | P1 | M | 已关闭 |
| [ARCH-08](#arch-08) | 低 | Provider 的生命周期无人管理 | P1 | S | 已关闭 |
| [CODE-04](#code-04) | 低 | 代码内的文档已经过期 | P1 | S | 已关闭 |

### 6.5 P2 · 规模化（31 项）

| ID | 级别 | 问题 | 阶段 | 工作量 | 状态 |
|---|:-:|---|:-:|:-:|:-:|
| [ARCH-06](#arch-06) | 中 | 顶层包名是 `app` | P2 | L | 已关闭 |
| [FUNC-08](#func-08) | 中 | API 面不完整 | P2 | M | 已关闭 |
| [DEP-02](#dep-02) | 中 | Python 依赖不可复现，注释里的声明不成立 | P2 | M | 已关闭 |
| [REL-03](#rel-03) | 中 | 内存只增不减，统计接口全量扫描且被高频轮询 | P2 | L | 已关闭 |
| [REL-06](#rel-06) | 中 | 落盘协程一出错就静默死亡 | P2 | M | 已关闭 |
| [REL-07](#rel-07) | 中 | SSE 的资源管理 | P2 | M | 已关闭 |
| [DEP-03](#dep-03) | 低 | 重型依赖没有做成可选安装 | P2 | M | 已关闭 |
| [ARCH-09](#arch-09) | 低 | 前端架构：巨型组件、只写不读的 store、手抄的类型 | P2 | L | 已关闭 |
| [FUNC-11](#func-11) | 低 | 引用采集范围窄，摘录带着框架包裹 | P2 | M | 已关闭 |
| [FUNC-13](#func-13) | 低 | CLI 的能力缺口 | P2 | M | 已关闭 |
| [SEC-11](#sec-11) | 低 | 出网检测误报，且被计入"注入拦截" | P2 | S | 已关闭 |
| [SEC-12](#sec-12) | 低 | HTML 净化依赖正则，存在绕过 | P2 | M | 已关闭 |
| [SEC-13](#sec-13) | 低 | 轨迹明文留存全量数据，没有保留策略 | P2 | M | 已关闭 |
| [SEC-14](#sec-14) | 低 | 报告页会自动加载任意外链图片 | P2 | S | 已关闭 |
| [SEC-15](#sec-15) | 低 | CI 工作流的供应链加固 | P2 | S | 已关闭 |
| [REL-08](#rel-08) | 低 | 本地沙箱超时后管道未关闭 | P2 | S | 已关闭 |
| [REL-09](#rel-09) | 低 | 导入模块就有副作用 | P2 | S | 已关闭 |
| [REL-10](#rel-10) | 低 | 数据目录相对于工作目录 | P2 | S | 已关闭 |
| [CODE-05](#code-05) | 低 | 版本号写死在 4 个地方 | P2 | S | 已关闭 |
| [CODE-06](#code-06) | 低 | 若干细节异味 | P2 | S | 已关闭 |
| [CODE-07](#code-07) | 低 | 测试辅助模块的导入路径依赖运气 | P2 | S | 已关闭 |
| [TEST-05](#test-05) | 低 | 评测 harness 的卫生 | P2 | M | 已关闭 |
| [TEST-06](#test-06) | 低 | CI 的卫生与缺口 | P2 | S | 已关闭 |
| [OBS-03](#obs-03) | 低 | 健康检查过于简单 | P2 | S | 已关闭 |
| [OBS-04](#obs-04) | 低 | 成本与延迟的度量不完整 | P2 | M | 已关闭 |
| [FE-07](#fe-07) | 低 | 设计令牌命名混乱，语言混排，还有一个假的启动画面 | P2 | M | 已关闭 |
| [FE-08](#fe-08) | 低 | SSE 解析不符合规范，错误被吞掉 | P2 | S | 已关闭 |
| [FE-09](#fe-09) | 低 | 子页面上的导航锚点是失效的 | P2 | S | 已关闭 |
| [HYG-04](#hyg-04) | 低 | 缺少社区与质量基础设施文件 | P2 | S | 已关闭 |
| [HYG-05](#hyg-05) | 低 | 运行时产物缺少治理 | P2 | M | 已关闭 |
| [DOC-01](#doc-01) | 低 | 原 README 的内容已经过期 | P2 | S | 已关闭 |

### 6.6 P3 · 产品化（1 项 + 新能力）——FUNC-12 死配置/死依赖已清除，流式输出保留为候选

| ID | 级别 | 问题 | 阶段 | 工作量 |
|---|:-:|---|:-:|:-:|
| [FUNC-12](#func-12) | 低 | 配置与文档暗示了并不存在的能力 | P3 | S |

P3 的主体不是"修问题"，而是新能力（多用户、插件、交互式浏览等），内容与触发条件见 [ROADMAP.md](ROADMAP.md)。

### 6.7 几点说明

**为什么有 5 项"高"不在 P0。** ARCH-01、FUNC-01、FUNC-02、FUNC-04、FE-01 同样是高级别，但每一项都需要先做设计
（新的数据模型、ADR、拆成多个 PR）。P0 的准则是"不需要先行设计、可以立刻合入"，所以这 5 项是 P1 的第一批。

**关闭状态（2026-11-26 P0 修复复检的历史记录，不代表全部 P1/P2 项已关闭）。**

- P0 全部 15 项在当时复检中记录为关闭，复检记录见 [CHANGELOG.md](../CHANGELOG.md)；排期表见 6.3。
  当前代码与测试中仍有本表未覆盖的已知缺口（如双源恢复边界、审批身份、L1 正则净化等），
  详见 [ROADMAP.md](ROADMAP.md) 顶部状态与 [SECURITY.md](SECURITY.md) 第 7 节。
- [HYG-02](#hyg-02)：README、LICENSE（MIT/Bowen-Stack）、docs 齐备，GitHub CI 实际通过。
  体检后曾丢失的六份文档（PLAN/ARCHITECTURE/SECURITY/API/OPERATIONS/CONTRIBUTING）已按 P0 后代码重建；
  PLAN 为重建版，原计划书若找回应替换。
- [HYG-04](#hyg-04)：CONTRIBUTING、SECURITY、CHANGELOG 已存在；行为准则、`.editorconfig`、
  pre-commit、issue/PR 模板、`dependabot` 仍在 P2。
- [DOC-01](#doc-01)：随 README 重写关闭。
- [HYG-01](#hyg-01) 残留：私有仓库在 GitHub Free 下无法启用分支保护，转公开或升级后补。

**存在依赖关系的项**（修复时按箭头顺序）：

- SEC-01 → SEC-02：两者共用同一个 URL 策略与 `page.route` 处理器，建议同一个 PR。
- ARCH-07（`ToolContext`）是 SEC-03 与 SEC-05 的根治方案；P0 先做 SEC-03 的即时修复。
- ARCH-02（服务层与容器）应先于 FUNC-04（任务仓库）：持久化需要一个落脚点。
- ARCH-03（`RunContext`）收口之后，REL-01 的临时兜底可以删除。
- ARCH-05（错误码与事件拆分）是 SEC-11 与 OBS-01 中"按原因统计"的前提。
- FUNC-04 的事件存储是 REL-03（内存治理）的基础；REL-10 与 SEC-13 是 HYG-05 的前提。
- POS-01 依赖 FUNC-01 / 02 / 05 / 09 全部关闭。

<a id="next"></a>
## 7. 下一步（历史行动记录）

> **历史说明**：以下内容是 2026-11-26 体检**当时**的行动建议，保留作溯源；其中三件前置事项
> （版本控制、许可证、CI）已落实——版本控制已建立、LICENSE 已确认、CI 已恢复并通过。
> 本节不再表示「待决定」；各修复项的当前状态以代码、测试与 [ROADMAP.md](ROADMAP.md) 为准
> （P0/P1/P2 已落地大部分，但仍有未关闭缺口，**不宣称全部关闭**）。后续方向见 ROADMAP 第 6 节。

体检当时先新增文档、未改代码，原因是 HYG-01：目录尚未纳入版本控制，改动无法回滚或 diff 审阅。
因此当时的三件前置事项是（**均已完成，此处仅记录当时的建议**）：

1. **建立版本控制**（HYG-01）——已完成（基线提交已建立）。
2. **确认许可证**（HYG-02）——已完成（MIT，`LICENSE` 已补）。
3. **重跑 CI**（HYG-02）——已完成（工作流已恢复并通过）。

当时的实施批次如下（修复方案与验收标准见第 5 章对应条目；保留为历史排期）：

| 批次 | 内容 | 说明 |
|---|---|---|
| A 仓库健康 | HYG-01 → HYG-02 → DEP-01 | 先有基线提交，再动代码；依赖升级单独成一个 PR，出问题便于回滚 |
| B 十行级修补 | REL-01、SEC-03、REL-04、REL-05、SEC-07、FUNC-06 | 每项一个小 PR，必须带上验收标准里要求的回归用例 |
| C 需要一点设计 | SEC-01 + SEC-02、SEC-04、REL-02、FUNC-03 | 先写一页设计说明再动手 |
| D 前端 | FUNC-09 | 与批次 B、C 互不阻塞，可以并行 |

P0 完成之后的项目状态应该是：可以放心接上真实模型、在回环地址上使用。再往后的 P1–P3 见 [ROADMAP.md](ROADMAP.md)。

<a id="appendix-a"></a>
## 附录 A · 探针结果

脚本：[`docs/audit/probes.py`](audit/probes.py)（只读；所有产物写入临时目录并在结束时清理）。
下表是 2026-11-26 的实测输出，编号沿用脚本的原始标签，因此不连续。

| 编号 | 做法 | 实测结果 | 对应问题 |
|---|---|---|---|
| P1 | 以 `task_id="../outside"` 调用 `sandbox.run_python`（local 模式） | `code.py` 被写到 artifacts 根目录**之外**：True | [SEC-03](#sec-03) |
| P2 | `run` 模式下让 provider 抛出 `ConnectionError`，0.4 s 后读状态 | `status=running`，事件止于 `agent.started` | [REL-01](#rel-01) |
| P2 | 再等 1.2 s | 仍是 `running`，没有任何终态事件 | [REL-01](#rel-01) |
| P3 | 让模型按提示词输出一个合法计划，其中子任务 `assignee: reviewer` | 任务 `failed`：`ValueError: no worker registered for assignee 'reviewer'` | [FUNC-03](#func-03) |
| P4 | 以 `Last-Event-ID: abc` 请求事件流 | HTTP 500 | [REL-04](#rel-04) |
| P5 | 跑完整条 research 链路，检查 Coder 收到的首条请求 | `输入数据集描述： (无)` | [FUNC-01](#func-01) |
| P5 | 同上，记录各 agent 的启动顺序 | supervisor → researcher → coder → reviewer | [FUNC-02](#func-02) |
| P6 | `sanitize_html("<p>ok</p><script>evil()")` | `'ok evil()'`——未闭合的脚本正文残留 | [SEC-12](#sec-12) |
| P6 | `sanitize_html("<p>ok</p><script>evil2()</script >")`（对照组） | `'ok'`——闭合标签变形时处理正确 | [SEC-12](#sec-12) |
| P7 | 让模型请求执行 `import os; print(os.environ)`，读取 `approval.required` 载荷 | 只有 `approval_id` / `tool_call_id` / `name` / `risk_level`，且 `risk_level` 为 `null` | [SEC-04](#sec-04) |
| P8 | `fetch_page(url="file:///…/secret_probe.txt")` | 本地文件内容出现在返回给模型的文本中：True | [SEC-01](#sec-01) |
| P8b | 白名单设为 `localhost`，请求 `/redir`（302 → `127.0.0.1`） | 非白名单主机的内容被返回：True | [SEC-02](#sec-02) |
| P9 | 对 `digest = '<64 个十六进制字符>'` 做出网检测 | `'long hex secret'` | [SEC-11](#sec-11) |
| P9 | 对 1100 个字符的普通英文做出网检测 | `'large base64 blob (>1KB)'` | [SEC-11](#sec-11) |
| P10 | 用 `ReviewVerdict.model_validate_json()` 解析带代码围栏的 JSON | `ValidationError` | [FUNC-07](#func-07) |
| P11 | 一个 worker 立即崩溃，另一个 0.6 s 后完成；在任务失败的瞬间检查 | 任务 `failed`，兄弟 worker 仍在运行：True | [REL-02](#rel-02) |
| P11 | 再等 0.9 s | 兄弟 worker 正常跑完；终态之后没有观测到事件（该简化 worker 不发事件，见 REL-02 的说明） | [REL-02](#rel-02) |
| P13 | `Settings(concurrency=0, max_steps=-5, budget_tokens=-1, llm_api_key="k", llm_base_url="")` | 全部被接受 | [REL-05](#rel-05) |
| P16 | 以 researcher 角色调用 `builtin.read_artifact(path="task-B/trace.jsonl")` | 读到了另一个任务的轨迹（`error=None`） | [SEC-05](#sec-05) |
| P16 | 以 researcher 角色调用 `builtin.list_artifacts()` | 列出了 `checkpoints.db` 与其他任务的文件 | [SEC-05](#sec-05) |
| P17 | `resolve_safe(root, "checkpoints.db")` | 被接受——可以指向 checkpoint 数据库 | [SEC-06](#sec-06) |
| P17 | `resolve_safe(root, "../outside.txt")`（对照组） | 被拒绝：`path escapes artifacts root` | [SEC-03](#sec-03) |
| P19 | `parse_json_tool_calls('[{"name": "Alice", "age": 30}]')` | 被解析成一次名为 `Alice` 的工具调用 | [FUNC-07](#func-07) |
| P20 | 以 2 MB 的 `goal` 创建任务 | HTTP 201，被原样接受 | [FUNC-08](#func-08) |

<a id="appendix-b"></a>
## 附录 B · 复现命令

环境：Windows、Python 3.14.7（项目 `.venv`）、Node 22.22.2。除特别说明外，均在仓库根目录、已激活 `.venv` 的状态下执行。

### B.1 基线检查

```bash
ruff check backend            # 静态检查（当前只启用默认规则，见 CODE-01）
ruff format --check backend   # 格式检查：16 个文件未格式化
pytest backend/tests -q       # 58 通过 / 1 跳过

# CODE-01 使用的是扩展规则族（仓库尚未启用）
ruff check backend --select E,F,W,I,UP,B,SIM,C4,RET,PIE,PERF,RUF,ASYNC,S,PL,T20 --statistics
```

### B.2 近似行覆盖率（标准库 `trace`）

```bash
python -m trace --count --coverdir=.coverage-trace --module pytest backend/tests -q
```

`.coverage-trace/` 下每个模块一个 `.cover` 文件，行首是执行次数，`>>>>>>` 表示未执行。
该目录只用于本次体检，看完请删除（它不在 `.gitignore` 里）。

### B.3 前端

```bash
cd frontend
npm run typecheck
npm run build      # 构建结束时打印各分块大小
npm audit          # 4 个漏洞（1 高 / 3 中）
```

### B.4 打包

```bash
pip wheel . --no-deps -w dist-check && rm -rf dist-check
```

体检开始时这一步报 `OSError: Readme file does not exist: README.md`；补上 README 后通过。

### B.5 依赖漏洞（OSV）

```bash
python -m pip list --format=json > pkgs.json
python docs/audit/osv_check.py pkgs.json

# 阳性对照：确认查询链路有效，应当报告至少 1 条通告
echo '[{"name":"jinja2","version":"2.10.0"}]' > control.json
python docs/audit/osv_check.py control.json
```

`pkgs.json` 与 `control.json` 描述的是本机环境，不要提交。

### B.6 探针

```bash
python docs/audit/probes.py
```

输出 24 行，逐项含义见附录 A。修复对应问题之后，输出中的现象应当消失。
