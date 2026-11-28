# P3 · 自研 AI 智能体技术栈深挖计划

> **定位声明（2026-11-27）**
>
> 本阶段的目标不是「加功能」，而是「补深度 + 补广度」：把当前 AI 智能体应用开发岗
> **最硬核、最前沿、最会被面试拷打**的能力，以**自研、可讲原理**的方式补进
> AgentWorkbench。每一块都坚持项目一贯的纪律——协议优先、治理先于执行、单写者、
> 确定性可回放、离线可跑——**不引第三方 Agent 框架，不抄桌面另两个 Java 项目**。
>
> 本项目（AgentWorkbench）的定位是**「我懂原理」**：自研编排循环、自研 Tool 治理、
> 六层安全，证明不是调库侠。它与另两个 Java 项目形成明确分工——那两个证明
> 「企业级 + 跨栈整合」，这个证明「对 AI 智能体技术线从底层到前沿的理解深度」。

---

## 0. 现状盘点（实测，非文档声明）

代码总量 **5662 行 / 13 个模块**，质量门禁全绿（194 测试 / 91.5% 覆盖 / mypy strict /
import-linter 契约 / npm audit 0 漏洞）。

**已自研、能讲原理的资产（面试弹药）：**

| 资产 | 落点 | 面试能讲什么 |
|---|---|---|
| 自研编排循环 | `core/loop.py` AgentRunner | LLM→工具→白名单→审批→写回的步进引擎，为什么不用 LangGraph |
| 协议优先 Tool 基类 | `core/tool.py` | Tool 的 schema/risk/allowed_roles 协议化，工具治理先于执行 |
| 统一工具注册表 | `core/registry.py` | 角色-工具白名单、超时、取消、风险分级、错误码枚举 |
| 六层安全 | `security/*` | egress / url_policy / sanitize / redact，CDP 拦截重定向链 |
| 单写者事件源 | `core/bus.py` | append-only、单 writer 落盘、seq 单调、Last-Event-ID 回放 |
| 确定性可回放 | `llm/replay.py` + `eval/` | record/replay + golden set，证明 Agent 可测试而非玄学 |
| 分层契约 | `pyproject.toml` importlinter | 架构约束可 CI 执行，不是纸上规范 |

**硬空白（P3 要补的，按面试拷打强度排序）：**

| 能力 | 现状 | 面试权重 | 本计划章节 |
|---|---|---|---|
| MCP | ❌ 完全没有 | ★★★★★ 必考题 | §1 |
| Skill（技能） | ❌ 无此概念 | ★★★★ 前沿差异化 | §2 |
| Prompt 工程体系 | ⚠️ 硬编码字符串 | ★★★★ 版本化/评测 | §3 |
| 流式输出（token 级） | ⚠️ 每步才发事件 | ★★★ | §4 |
| 多模型 Provider | ⚠️ 仅 OpenAI 兼容 + Mock | ★★★ | §5 |
| Agent 记忆 / 检索 | ⚠️ 仅 ContextProjector | ★★★ | §6 |

---

## 1. 第一条战线：MCP 接入（最高优先级，最硬核）

### 1.1 为什么是 MCP

MCP（Model Context Protocol）是当前 AI 智能体的**事实标准协议**（Anthropic 提出，
OpenAI/Google 跟进），被称作「AI 的 USB-C」。面试必问：MCP 是什么、
`tools/resources/prompts` 三层、`sampling` 反向调用、`stdio` 与 HTTP transport 的区别。

**关键洞察：MCP 是「协议」不是「框架」。** 自己实现 MCP 客户端 = 从 JSON-RPC 消息
格式开始手写，天然就是「懂原理」的证明，且不引 `mcp` SDK，完全符合本项目
「自研」定位。

### 1.2 设计要点

- **分层**：`JSON-RPC 消息层 → transport（stdio / HTTP）→ MCP 能力层（tools/resources/prompts）→ sampling 反向调用`。
- **接入现有治理**：MCP 工具被包装成 `Tool` 子类（适配 `core/tool.py` 的协议），
  注册进 `ToolRegistry` 后**自动继承** L3 审批 / L4 出网 / L5 白名单 / L6 沙箱，零额外治理代码。
- **能力映射**：
  - `tools` → 动态生成 `MCPTool`（`args_model` 从 MCP 的 JSON Schema 动态构建）
  - `resources` → 只读上下文注入（进入 ContextProjector，不成为可调用副作用）
  - `prompts` → 作为 prompt 模板源（与 §3 Prompt 体系打通）
  - `sampling` → 反向调用：MCP server 反过来请求本地 LLM（体现「协议双向」理解）

### 1.3 落地步骤（每步可独立验收）

| 步骤 | 内容 | 新增/改动文件 | 验收标准 |
|---|---|---|---|
| 1.1 | JSON-RPC 2.0 消息编解码（请求/响应/通知/错误码，含 `id` 关联） | `src/agent_workbench/mcp/rpc.py` | 单测覆盖消息序列化、错误码、并发 id 关联 |
| 1.2 | transport 抽象：`stdio`（子进程管道 + 换行分帧）与 `streamable-http`（SSE） | `src/agent_workbench/mcp/transport.py` | 单测用假进程/假 server 验证两种 transport |
| 1.3 | 协议生命周期：`initialize` 握手、能力协商、`tools/list`、`tools/call` | `src/agent_workbench/mcp/client.py` | 单测验证握手、能力字段解析 |
| 1.4 | MCP 工具 → `Tool` 适配器（JSON Schema → pydantic `args_model`） | `src/agent_workbench/mcp/tool.py` | 单测验证 schema 转换、参数校验 |
| 1.5 | `resources/prompts` 读取 + `sampling` 反向调用 | `src/agent_workbench/mcp/`（扩展） | 单测覆盖资源读取、sampling 回调 |
| 1.6 | 接入 `ToolRegistry` + 六层安全（L3/L4/L5/L6） | 改动 `core/registry.py`、`config.py` | 集成测试：第三方 MCP server 工具走完整治理链 |
| 1.7 | 离线回放：MCP server 调用纳入 record/replay | 改动 `llm/replay.py` | golden set 新增 MCP 用例，离线可跑 |
| 1.8 | 文档 + ADR | `docs/ARCHITECTURE.md` 追加 ADR | 说明「为什么自研协议层而非引 SDK」 |

### 1.4 面试能讲什么

- MCP 协议的本质：为什么是「AI 的 USB-C」、`tools/resources/prompts` 三层各解决什么、
  `sampling` 为什么体现协议的双向性。
- 为什么自研协议层：SDK 隐藏了 transport 和消息语义，自研才能讲清 `stdio` 换行分帧、
  SSE 流、`initialize` 能力协商这些底层。
- 治理如何贯穿：第三方工具进来后如何自动落入你的六层安全，而非「裸奔接入」。

---

## 2. 第二条战线：Skill 体系（最前沿，最显差异化）

### 2.1 什么是 Skill，为什么能拉开差距

Skill（技能）是当前 AI 智能体最前沿的概念：**Skill = 可动态加载的领域能力包**
（`prompt + 工具 + 知识/流程`）。它与 Tool 的本质区别：

- **Tool** = 原子动作（「搜索网页」「写文件」），无状态、短生命周期。
- **Skill** = 组合能力（「做竞品分析」「生成 PPT 大纲」），内含 prompt 模板、
  多步流程、领域知识，可插拔、可版本化。

**这个区别本身就是高频面试题**，而大多数项目只有 Tool 没有 Skill。你实现它，
就站在了技术前沿。

### 2.2 设计要点

- **Skill 清单文件**：一个 Skill = 一个目录（`prompt.md` + `skill.yaml` 元数据 +
  可选工具声明 + 可选知识文件）。
- **动态加载**：`SkillRegistry` 扫描 Skill 目录，按需注入 Agent 的 system prompt 与
  可用工具，实现「按任务动态装配能力」。
- **与现有架构对齐**：
  - Skill 声明的工具 → 复用 `ToolRegistry`（不另起炉灶）
  - Skill 的 prompt → 走 §3 的 Prompt 体系（版本化、可评测）
  - Skill 加载时机 → 挂在 `AgentRunner` 步进引擎的入口，按 supervisor 的决策装配

### 2.3 落地步骤

| 步骤 | 内容 | 新增/改动文件 | 验收标准 |
|---|---|---|---|
| 2.1 | Skill 清单协议（`skill.yaml` + `prompt.md` 结构定义） | `src/agent_workbench/skill/model.py` | 单测验证清单解析、校验 |
| 2.2 | `SkillRegistry`：扫描/加载/版本管理 | `src/agent_workbench/skill/registry.py` | 单测验证扫描、去重、版本选择 |
| 2.3 | Skill → Agent 装配：按任务动态注入 prompt + 工具 | 改动 `agents/context.py`、`core/loop.py` | 集成测试：加载 Skill 后 Agent 具备新能力 |
| 2.4 | 内置 2-3 个示例 Skill（如「技术调研」「代码审查」） | `skills/` 目录 | 示例 Skill 跑通端到端 |
| 2.5 | Skill 与 Tool 的治理区分（Skill 级风险、审批） | 改动 `core/registry.py` | 单测验证 Skill 级白名单 |
| 2.6 | 文档 + ADR | `docs/` | 讲清 Skill vs Tool 的边界 |

### 2.4 面试能讲什么

- Skill vs Tool 的本质区别（原子 vs 组合、无状态 vs 有状态能力包）。
- 为什么需要「动态装配」：通用 Agent 的局限，Skill 如何让 Agent 按需获得领域能力。
- 版本化能力包如何落地（清单协议 + 注册表 + 评测闭环）。

### 2.5 实施记录（2026-11-27 已完成）

**实际落地与计划的一处收敛**：计划里 Skill 是「`skill.yaml` + `prompt.md`」双文件，
实现时收敛为**单文件 `SKILL.md`（YAML frontmatter + Markdown 正文）**——这是当前业界
主流约定（Claude Code / Cursor 等一致），且自研 frontmatter 解析器（不引 PyYAML）更能
体现「懂协议格式底层」。

| 模块 | 职责 |
|---|---|
| `skill/model.py` | Skill 协议模型（name/description/prompt/tools/trigger/version） |
| `skill/loader.py` | 自研 YAML frontmatter 解析 + fail-closed 加载 |
| `skill/registry.py` | 统一加载/去重/关联工具名管理 |
| `skill/runtime.py` | 知识注入 system prompt + 关联工具注册（正交于 AgentRunner） |

关键设计：Skill 关联工具是**名字引用**而非内联实现，工具本体仍由 builtin/MCP 注册，
天然复用六层安全；缺失工具跳过（能力降级）而非硬失败。已补 ADR-0012。

---

## 3. 第三条战线：Prompt 工程 + 评测体系（最工程化，最稳）

### 3.1 为什么需要

现在 `agents/prompts.py` 是硬编码字符串，改 prompt 没有版本、没有回归、
没有证据说明「改得更好了」。这套体系补上后，你能证明 prompt 改动是**可评测的工程**
而非玄学，这直接呼应你已有的 golden set 评测。

### 3.2 设计要点

- **Prompt 模板化 + 版本化**：prompt 从代码抽离为版本化资源（含变更历史）。
- **变量注入**：模板变量（任务目标、角色、Skill 知识）在装配时注入，而非拼接字符串。
- **评测闭环**：复用 `eval/golden.py`，为 prompt 建立回归评测——改 prompt 必须跑
  golden set 证明「不退化」。
- **与 §1 MCP prompts、§2 Skill prompt 打通**：三处的 prompt 统一走这套体系。

### 3.3 落地步骤

| 步骤 | 内容 | 新增/改动文件 | 验收标准 |
|---|---|---|---|
| 3.1 | Prompt 模板引擎（变量注入、转义、版本元数据） | `src/agent_workbench/prompt/engine.py` | 单测覆盖注入、转义、版本 |
| 3.2 | Prompt 注册表 + 版本管理 | `src/agent_workbench/prompt/registry.py` | 单测验证版本选择、变更历史 |
| 3.3 | 迁移现有 `prompts.py` 硬编码 → 模板资源 | 改动 `agents/prompts.py`、`agents/context.py` | 现有 194 测试不回归 |
| 3.4 | Prompt 评测：golden set 回归 + A/B 对比 | 改动 `eval/` | 新增 prompt 回归评测用例 |
| 3.5 | 文档 + ADR | `docs/` | 讲清 prompt 版本化与评测闭环 |

### 3.4 面试能讲什么

- 为什么 prompt 要版本化、可评测（改 prompt 如何证明「更好」而非「玄学」）。
- prompt 模板注入 vs 字符串拼接的工程差异（转义、注入安全、可追溯）。
- 如何把 prompt 评测纳入 CI（golden set 回归）。

### 3.5 实施记录（2026-11-27 已完成）

**实际落地与计划的两处收敛**：
1. 计划里的 `engine.py` 合并进 `template.py`（`PromptTemplate` 承担注入 + 版本元数据，
   职责单一无需拆分）。
2. 迁移策略采用「**引用不复制**」——`PromptRegistry` 直接引用现有
   `agents/prompts.py` 的文案作为 v1，而非复制一份，从根源避免文案漂移；现有调用方
   零改动，向后兼容。

| 模块 | 职责 |
|---|---|
| `prompt/template.py` | PromptTemplate：正则精确替换 `{var}`（排除内嵌 JSON 字面量）+ fail-closed 变量校验 |
| `prompt/registry.py` | PromptRegistry：角色 → 版本 → 模板；v1 引用现有文案，新版本追加不覆盖 |
| `prompt/eval.py` | 版本快照 `snapshot` + 对比 `diff`（candidate vs baseline 的 delta 与 verdict） |

**关键设计（面试弹药）**：
- 模板用**正则精确替换 `{var}` 而非 `str.format`**——prompt 里常内嵌 JSON 示例
  （如 `{"subtasks": [...]}`），`str.format` 会把其中的 `{` 当格式化符报错；正则只动
  真正的 `{identifier}` 占位符。
- **版本缺失 fail-closed**（抛 KeyError，绝不静默回退到其他版本）——评测时「拿错版本」
  是最危险的隐性错误。
- **诚实区分两层评测**：离线（MockProvider 脚本化）对比验证的是「版本切换后链路仍跑通」
  的**回归**；在线（真模型）对比才是 prompt 质量的**可信证据**。已补 ADR-0013。

---

## 4. 第四条战线：token 级流式输出

### 4.1 为什么

现在 `AgentRunner` 每步结束才发一次 `AGENT_STEP` 事件，前端看不到生成过程。
token 级流式是「AI 应用体验」的基本功，ROADMAP 已标为 P3 候选。

### 4.2 设计要点

- **协议扩展**：在 `LLMResponse` 之上增加流式接口（`generate_stream`），
  通过 `MessageBus` 发 `TOKEN` / `STREAM_CHUNK` 事件。
- **单写者不变**：流式 chunk 仍走唯一 writer 落盘，保持 append-only 与确定性回放。
- **SSE 前端**：前端 `sse-starlette` 已有，token 事件实时推送到 UI。

### 4.3 落地步骤

| 步骤 | 内容 | 新增/改动文件 | 验收标准 |
|---|---|---|---|
| 4.1 | `generate_stream` 接口 + 流式事件类型 | 改动 `llm/provider.py`、`core/models.py` | 单测覆盖流式 chunk 分帧 |
| 4.2 | AgentRunner 接入流式（不破坏非流式回退） | 改动 `core/loop.py` | 现有测试不回归 |
| 4.3 | token 事件落盘 + 回放 | 改动 `core/bus.py`、`llm/replay.py` | 流式可回放 |
| 4.4 | 前端实时渲染 | 改动 `frontend/` | 手动验证流式显示 |

### 4.4 面试能讲什么

- 流式输出的协议设计（chunk 事件、seq 单调、可回放）。
- 流式与单写者事件源的兼容（如何不破坏 append-only）。

### 4.5 实施记录（2026-11-28 已完成）

**实际落地与计划的一处收敛**：计划里「流式 chunk 落盘 + 回放」暗示每个 chunk 都进 trace，
实现时收敛为——`agent.stream` 事件本身走既有 MessageBus（自动 append-only 落盘、seq 单调、
可经 EventStore 回放），**无需为流式单独加一套落盘/回放机制**。流式与「单写者」的兼容
不是「新增一条特殊通道」，而是「复用同一条事件总线」。

| 模块 | 职责 |
|---|---|
| `core/models.py` | 新增 `StreamChunk`（delta/tokens/done）+ `EventType.AGENT_STREAM` |
| `llm/provider.py` | `generate_stream` 抽象接口，默认回退到 `generate`（非流式 provider 零改动） |
| `llm/openai_compat.py` | 真流式：`stream=True`，delta 即时回调 + 工具调用增量按 index 累积 |
| `llm/mock.py` | 模拟流式：脚本响应按字符切块，离线可跑 |
| `core/loop.py` | `AgentRunner._generate`：chunk 经 `bus.publish(AGENT_STREAM)` 推前端，累计成完整 response，后续工具调用/记账不变 |

**关键设计（面试弹药）**：
- **不「每 token 一个事件」**——那会打爆 seq 单调、订阅队列与 trace 体积。正确姿势是
  「增量 delta 事件 + 流结束 done 事件」，既实时可见，又不破坏 append-only 与确定性回放。
- **回退即兼容**：`generate_stream` 默认实现调用 `generate` 后发一个内容 chunk + 一个 done
  chunk，所以 record/replay、MockProvider、任何第三方 provider 都自动走流式路径而无需改代码。
- **前端聚合渲染**：连续的 `agent.stream` 事件聚合为一个「正在生成」文本块（带光标），
  而非每条 delta 独立成行淹没列表。

已补 ADR-0014，`docs/API.md` 事件目录新增 `agent.stream`。

---

## 5. 第五条战线：多模型 Provider

### 5.1 为什么

现在只有 OpenAI 兼容 + Mock。补 Anthropic、开源模型（Ollama/vLLM）等，
体现「provider 抽象」的工程能力——统一协议模型，上层只见 `LLMProvider`。

### 5.2 设计要点

- 保持 `core/models.py` 协议层不变，新增 provider 适配器（Anthropic 的消息格式、
  工具调用格式与 OpenAI 不同，适配器负责转换）。
- 工具调用双通道（function-calling / JSON 通道）已有基础，扩到新 provider。

### 5.3 落地步骤

| 步骤 | 内容 | 新增文件 | 验收标准 |
|---|---|---|---|
| 5.1 | Anthropic provider 适配器 | `llm/anthropic.py` | 单测（respx mock）覆盖消息/工具格式转换 |
| 5.2 | Ollama/OpenAI 兼容复用 | `llm/ollama.py` | 单测覆盖本地模型 |
| 5.3 | provider 工厂路由 | 改动 `llm/factory.py` | 单测覆盖路由 |

### 5.4 面试能讲什么

- provider 抽象的价值（协议层与 SDK 解耦，上层零改动切换模型）。
- 不同 provider 的消息/工具调用格式差异如何被适配器抹平。

### 5.5 实施记录（已完成，2026-11-28）

- **Anthropic 适配器**（`llm/anthropic.py`）：自研 httpx 适配器，**不引 anthropic SDK**。
  三处结构性差异被抹平：① `system` 独立顶层字段（非 message）② 工具调用 =
  `tool_use`/`tool_result` content block（非独立 `tool_calls` 数组）③ 工具 schema 字段
  `parameters` → `input_schema`。流式解析 Anthropic SSE 事件（`content_block_delta` 文本
  增量 + `input_json_delta` 工具参数分片累积），与 OpenAI 流式同样产出 `StreamChunk`。
- **Ollama 复用**：Ollama 走 OpenAI 兼容协议，无需新适配器——仅 `llm_provider="ollama"`
  + 本地 base_url（`http://localhost:11434/v1`），工厂直接复用 `OpenAICompatibleProvider`。
- **工厂路由**（`llm/factory.py`）：按 `llm_provider`（`openai`/`anthropic`/`ollama`）分派；
  anthropic 未配 base_url 时回填官方端点 `https://api.anthropic.com`。
- **回归**：`test_anthropic.py`（7 个，respx mock 覆盖消息/工具/流式/错误）、
  `test_factory.py`（4 个路由）、`test_config.py` 增补 provider 校验用例。全量 322 passed。

---

## 6. 第六条战线：Agent 记忆 / 上下文工程

### 6.1 为什么

现在只有 `ContextProjector`（角色视图裁剪），没有长期记忆、跨任务检索。
补「记忆分层」体现上下文工程的深度：工作记忆 / 短期 / 长期 + 检索增强。

### 6.2 设计要点

- **记忆分层**：当前 State（工作记忆）→ SQLite 任务历史（短期）→ 向量检索（长期）。
- **轻量检索**：不引重型向量库，用 SQLite + 内置相似度（或可选 `pgvector` 扩展），
  保持离线可跑。
- **与 ContextProjector 打通**：检索到的相关历史在装配时注入角色视图。

### 6.3 落地步骤

| 步骤 | 内容 | 新增/改动文件 | 验收标准 |
|---|---|---|---|
| 6.1 | 记忆模型（分层定义） | `memory/longterm.py` | 单测覆盖存取 |
| 6.2 | 检索接口 + 轻量相似度 | `memory/retrieval.py` | 单测覆盖检索 |
| 6.3 | 注入 ContextProjector | 改动 `agents/context.py` | 集成测试：相关历史进入上下文 |

### 6.4 面试能讲什么

- 记忆分层（工作/短期/长期）与上下文窗口管理。
- 检索增强如何与角色视图裁剪结合，避免上下文爆炸。

### 6.5 实施记录（已完成，2026-11-28）

- **记忆模型**（`memory/longterm.py`）：`MemoryItem`（跨任务条目：content / task_id / agent /
  tags）+ `LongTermMemory`（独立 SQLite 表 `memory_items`，WAL + busy_timeout，零新依赖）。
  分层定位：工作记忆=State、短期=tasks 表、长期=本表。
- **轻量检索**（`memory/retrieval.py`）：字符 n-gram Jaccard 相似度排序，不引向量库。
  检索接口 `retrieve(items, query, limit, threshold, key)` 签名稳定，实现可平滑替换为
  embedding + 向量库而不影响上层；`recall` 提供「从存储读全部 + 检索 top-k」便捷入口。
- **注入 ContextProjector 链路**（`agents/supervisor.py`）：规划前 `_inject_memories` 检索
  相关历史记忆注入 supervisor 视图（`frame_untrusted` 包裹，与工具结果同级防注入）；定稿后
  `_persist_memory` 把「任务标题 + 结论摘要（截断 200 字符）」沉淀为长期记忆。Supervisor 增加
  可选 `longterm_memory` 参数（默认 None，离线/旧调用零开销）。
- **装配**（`api/container.py` + `service.py`）：`LongTermMemory` 用独立库文件
  `artifacts/longterm_memory.db`（不与任务仓库 schema 混用），传给 Supervisor。
- **回归**：`test_longterm_memory.py`（7 个：存取/删除/相似度/排序/阈值/recall）、
  `test_workflow.py` 增补注入 + 沉淀两个集成测试。全量 331 passed。

---

## 7. 推荐执行顺序与节奏

**严格一次挖透一块，挖透再挖下一块**（这是 P0→P2 已证明有效的纪律，也是
「经得起拷打」的来源）。

```
第 1 步  §1 MCP 接入        ← 最硬核、最风口、必考题，优先
第 2 步  §2 Skill 体系      ← 最前沿、最显差异化
第 3 步  §3 Prompt 工程     ← 最工程化、最稳，且能立刻复用现有 golden set
第 4 步  §4 流式输出        ← 体验基本功
第 5 步  §5 多模型 Provider ← 广度补齐
第 6 步  §6 Agent 记忆      ← 深度补齐
```

**依赖关系**：§3 是 §1（MCP prompts）和 §2（Skill prompt）的基础，但 §1 的核心
（tools + transport）不依赖 §3，可先行。若想尽快见效，§1 的 1.1~1.4（MCP 工具接入）
与 §3（Prompt 工程）可并行。

---

## 8. 全局纪律（贯穿所有战线）

1. **协议优先**：新能力先定协议模型（pydantic），再写实现——延续 `core/models.py` 的做法。
2. **治理先于执行**：任何新工具/能力接入，先过白名单/审批/出网，不裸奔。
3. **单写者不变**：流式、MCP、Skill 的所有事件走 `MessageBus`，保持 append-only。
4. **离线可跑不变**：MockProvider + record/replay 覆盖每个新能力，不引重型外部依赖。
5. **每步配回归**：新增能力必须带单测/集成测试/golden set，延续「每项配回归用例」纪律。
6. **文档同步**：每个战线收尾补 ADR + 更新 ARCHITECTURE.md，保持文档与代码一致。
7. **不引第三方 Agent 框架**：MCP 自研协议层、Skill 自研、Prompt 自研——这是本项目
   的差异化底线，面试的「我懂原理」就靠这个。

---

## 9. 待你拍板的决策点

计划已细化到「改哪个文件」的粒度，开工前只需你确认一件事：

> **P3 先从 §1 MCP 接入这条战线开工吗？**（这是推荐顺序，也符合「最硬核最风口」）

若你有不同优先级（比如想先做 §2 Skill 或 §3 Prompt 工程这种「更快见效」的），告诉我，
我按你的顺序重排。确认后，我会从选定战线的第一步开始落地，并严格按
「每步配回归 + 文档同步」执行。
