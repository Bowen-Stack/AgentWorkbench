# 安全

> 前提：**网页内容不可信**。分层设防，每层有确定性回归用例。
> 本文按当前代码现状描述；未关闭的缺口明确列出，不冒充已防御。
> 产品定位：**多 Agent 研究与评测平台**，单实例部署；支持用户自定义 Agent。默认单用户模式；可选开启用户体系与数据隔离（`AW_AUTH_ENABLED=true`），开启后任务、审批、自定义 Agent 与长期记忆按用户隔离，内置预设仍对所有用户只读可见。

## 1. 使用之前必读

- 默认配置面向**回环地址单机使用**。把 API 绑定到非回环地址时必须配置 `AW_API_KEY` 或开启 `AW_AUTH_ENABLED=true`，否则启动即拒绝（SEC-09）；即使绑定 `127.0.0.1` 由反向代理对外提供服务，也请显式配置认证。默认单用户模式下 `AW_API_KEY` 是单密钥门禁，所有访问者看到同一份任务、报告与长期记忆；需要多用户隔离时开启用户体系（密码用 `hashlib.scrypt` 加盐慢哈希，会话令牌只存 SHA-256 摘要，过期/登出/停用即失效，注册与登录接口按地址限流）。
- 配置真实 LLM key 后，模型生成的代码可能源自被投毒网页：沙箱必须用 docker 模式；
  `local` 模式在配置真实 key 时**启动即拒绝**，除非显式 `AW_ALLOW_INSECURE_SANDBOX=true`（P0 SEC-07，不建议在生产使用）。
- 人工审批是高风险动作的唯一闸门：审批条展示脱敏后的完整参数与风险等级，
  `sandbox.run_python` 需二次确认（P0 SEC-04）。**看清参数再批准。**
- 生产部署请按第 6 节基线：强制 API key、关闭模拟模式（`AW_ALLOW_MOCK=false`）、启用真实浏览器（`AW_BROWSER_MODE=playwright`）、使用 docker 沙箱并预下载/固定镜像、设置资源与日志上限并定期备份（见 [OPERATIONS.md](OPERATIONS.md) 第 6–9 节）。
- 漏洞报告：请通过 [GitHub Security Advisories](https://github.com/Bowen-Stack/AgentWorkbench/security/advisories/new) 私密提交，避免在公开 issue 中披露细节。

## 2. 威胁模型

| 威胁 | 入口 | 防线 |
|---|---|---|
| 网页投毒诱导工具滥用 | researcher 抓取的内容进入模型上下文 | L1 框架 + L5 白名单 + L3 审批 |
| SSRF / 本地文件读取 | 模型给出的 URL | L2 URL 策略（协议 + 端口 + DNS 解析后拒绝内网/保留地址）+ 固定出口代理逐请求校验 |
| 数据外泄 | 工具参数夹带上下文 | L4 出网启发式（识别密钥形态、带连字符密钥、按行折行编码数据、URL 凭据参数与高熵字符串，有误报/漏报，SEC-11）；**不识别也不掩码个人信息（PII）** |
| 恶意代码执行 | coder 沙箱 | L6 禁网容器 + 审批 |
| 跨任务横向读取 | artifact 工具 | 已收口（SEC-05）：ToolContext 注入 task_id，`resolve_safe` 限制本任务目录，trace.jsonl 与 *.db 不可读 |
| agent 间注入传递 | 外部内容及受其影响的中间产出（下游结果、计划、评审意见、修订草稿、引用、记忆、上下文压缩摘要）进入其他模型调用 | 已收口（SEC-10 / AW3-13）：这些内容统一经 `frame_model_output` 加 `<untrusted_source>` 框架并转义尖括号；系统提示词明确这些只是参考数据（INJ-06 + 第二轮注入隔离回归） |
| 内部子任务指令被误判/滥用 | Supervisor 下发给 worker 的子任务描述 | 子任务描述按内部受控指令下发（不隔离）；其安全不依赖“忽略不可信内容中的指令”，而由角色-工具白名单、高风险审批、沙箱与出网检测约束（见 2.1） |
| 未授权访问接口 | 公网/反代暴露 | 可选单 API key 或用户体系（`AW_AUTH_ENABLED=true`：会话令牌 / 绑定用户的 API key；除登录/注册/配置外 `/api/*` 与 `/metrics` 均需认证）；非回环绑定必须配置其一；先鉴权再限流（未认证请求不消耗任务限流配额，开启用户体系后按用户计数）；`AW_TRUSTED_PROXIES` 默认空、不信任代理头；探针与静态资源免认证 |
| 跨用户访问数据 | 多用户开启后的任务/事件/报告/导出/审批/Agent/记忆请求 | 归属列（`tasks.owner_id`、`agent_definitions.owner_id`）+ 服务层按认证主体过滤与校验，越权统一 404；长期记忆按 `user:<id>` 命名空间隔离；内置预设只读共享，自定义 Agent 私有；统计/指标按用户过滤（管理员全局），限流按用户计数；沙箱与浏览器仅经授权后的任务上下文运行，产物在任务目录内按归属校验 |
| 自定义 Agent 提示词试图关闭安全规则 | `/api/v1/agents` 定义/导入或任务创建时选择的自定义提示词 | 平台安全规则（`PLATFORM_AGENT_RULES`）与不可信数据规则由 `compose_custom_system_prompt` 追加在用户提示词之后；安全不依赖提示词服从：自定义 Agent 只能使用定义内显式选择的工具（`ToolRegistry` allowlist 分支），未选/越权工具在审批与执行前被拒；高风险工具仍走 `ApprovalGate`；出网检测、浏览器 URL 策略、沙箱隔离与不可信内容框架不变（`test_custom_agents.py` 覆盖） |
| 定义中夹带密钥 / 越权模型提供方 | 自定义 Agent 定义、导入 JSON、任务快照 | 定义/导入 schema `extra=forbid`、无密钥字段；后端只接受与部署一致的 `AW_LLM_PROVIDER`，密钥只从部署配置读取；前端 `agentSecretScan` 对提示词中疑似密钥给出建议性警告（不阻断保存，定义明文存储）；不在事件/日志中输出提示词或密钥 |
| 自定义 Agent 删除/版本篡改影响历史任务 | 定义编辑、回滚、删除 | 已发布版本不可修改（仅 draft 可发布）；任务创建时把定义版本完整快照写入 `tasks.agent_json/role_agents_json`，执行与 resume 只读快照；运行中任务引用的定义禁止删除（409） |
| 试运行接口被用于绕过审批或放大消耗 | `POST /api/v1/agents/{id}/dry-run`、`POST /api/v1/agents/{id}/dry-run/{run_id}/approve` | 临时内存总线不落盘、不写记忆；高风险工具必须经 `approval.required` 后在 `approval_timeout_s` 内由审批接口批准（`operator` 由服务端推导，超时按 `reject` 跳过），审批状态只在内存会话中；限流正则包含 dry-run 创建，模型调用仍受 `max_steps/token_budget` 与部署 `budget_tokens` 调用前估算约束 |

### 2.1 Agent 间内容隔离与信任级别

- **按内部受控指令处理（不加 `<untrusted_source>`）**：用户提交的任务目标，Supervisor 规划后下发给子 Agent 的子任务描述，以及用户为自定义 Agent 配置的系统提示词（位于平台安全规则之前）。子任务描述就是子 Agent 本次任务的目标本身，因此不再包装成“参考数据”；否则子 Agent 会把合法的工具调用要求当作注入而拒绝执行（真实模型下 coder 曾因此不调用 `sandbox.run_python`）。自定义 Agent 的系统提示词可以决定角色与风格，但平台安全规则（`PLATFORM_AGENT_RULES` + `UNTRUSTED_RULES`）由 `compose_custom_system_prompt` 追加在其后，且工具权限/审批/出网检测/URL 策略/沙箱由确定性机制独立执行，不依赖提示词是否服从。
- **仍按不可信数据隔离（`frame_model_output` / `frame_untrusted` + 尖括号转义）**：网页抓取结果、工具返回、文件/artifact 内容、上游子任务结果摘要与全文、Supervisor 当前计划、Reviewer 评审意见、修订草稿、引用列表、长期记忆、上下文压缩摘要，以及 coder 看到的“输入数据集描述”。
- **为什么可以这样划分**：隔离标记的作用是阻止“外部内容冒充指令”改变 Agent 的任务与角色；真正约束工具滥用的是独立于提示词的确定性机制，这些机制对子任务描述这条路径同样生效：
  - 角色-工具白名单先于执行拒绝越权调用（如 researcher 不能调用 `sandbox.run_python`），工具 schema 也按角色裁剪；自定义 Agent 使用显式工具白名单（定义内所选 ∩ `custom_accessible`），未选工具不下发 schema、调用时先于审批被拒；
  - 高风险工具（`sandbox.run_python`、`builtin.write_report`）必须经人工审批，超时 fail-closed；
  - Docker 代码沙箱 `network=none`、只读根、资源上限、用完即删；
  - 工具参数统一经过出网/密钥形态检测。
- **剩余风险**：Supervisor 自身会读取被隔离的外部结果摘要与全文，它生成的计划、子任务描述和报告草稿仍可能受到外部内容的影响（prompt injection 不能仅靠隔离消除）。兜底方式：上述确定性工具治理机制；草稿、评审意见、引用、长期记忆等回流到其他模型调用的内容仍保持隔离与转义；评审未通过的任务不写长期记忆；报告草稿必须经 Reviewer 评审。

## 3. 六层防线（L1–L6）

| 层 | 机制 | 实现 | 回归 | 现状 |
|---|---|---|---|---|
| L1 净化 + 数据框架 | 用真正的 HTML 解析器（`BeautifulSoup` + `lxml`）移除 script/style/noscript/template/textarea/title（含未闭合标签）、注释与控制字符，折叠空白并截断；`<untrusted_source>` 包裹 + 内容尖括号转义（伪造闭合标签无法逃逸）；提示词不可信规则；**外部内容与受其影响的中间产出在跨 Agent 传递时同样加框架**（SEC-10）；Supervisor 下发的子任务描述按内部指令处理（见 2.1） | `security/sanitize.py`、`agents/context.py` | INJ-04 + INJ-06 | 已使用解析器净化（SEC-12 已关闭） |
| L2 浏览器只读 + URL 策略 | 只读工具白名单；http/https only；DNS 解析后拒回环/私有/链路本地/保留/组播；域白名单子域后缀匹配；出网端口白名单（默认 80/443，端口校验先于 DNS）；**仅监听 127.0.0.1 的 HTTP/CONNECT 固定出口代理（PinnedEgressProxy）**：Chromium 的页面请求、子资源与重定向都经代理，代理重新执行策略并把上游连接固定到已校验的数字 IP；启动参数显式传入 `--proxy-bypass-list=<-loopback>` 关闭 Chromium 对回环地址的隐式代理绕过（AW-N3） | `security/url_policy.py`、`tools/browser/proxy.py`、`tools/browser/playwright.py` | SEC-01/02 三用例、AW-02 专项实验、`test_browser_launch_disables_loopback_proxy_bypass` | 有效；URL 策略与浏览器 DNS 之间的 TOCTOU 由固定出口代理解除 |
| L3 人工审批 | fail-closed（默认超时=任务 failed；`AW_APPROVAL_TIMEOUT_ACTION=reject` 可跳过该次调用）；单 pending 新替旧；载荷**键名 + 字符串值级秘密掩码** + 真实 risk_level；`approval.decided` 记录决定与操作者；前端二次确认；待审批项落库（`approvals` 表）并在重启后恢复 | `core/approval.py`、`security/redact.py` | INJ-02 + SEC-04 + FUNC-10 用例 | 基本收口；`operator` 由服务端认证面推导（`api-key` / `local-user`），调用方不能自报身份，但不是强身份审计；decide 以 deadline 线性化，迟到决策不假成功；重启后对恢复审批的预先决策不生效——resume 重放工具调用时重新请求审批（fail-closed） |
| L4 出网检测 | 工具参数启发式：`sk-` 等带连字符密钥、Stripe 风格密钥、`Bearer` token、大块高熵 base64（>1KB，含按行折行，且字符集密度/熵达标）、长裸/折行 hex（64+ 且字符多样）、URL 查询参数中的凭据（`?token=` / `&api_key=` / `?signature=` 等）。**仅针对凭据形态和高熵字符串，不做 PII（邮箱/手机号/身份证号等）识别或掩码**。落盘/展示与结构化日志共用 `observability/redaction.py` 的键名 + 值级掩码 | `security/egress.py`、`security/redact.py`、`observability/redaction.py` | INJ-03 + 第二轮出网规则回归 | 有效但仍是启发式，存在误报与漏报（SEC-11）；命中计入 `egress.blocked` 统计 |
| L5 角色/自定义白名单 | 注册表先于执行拒绝越权；schema 按内置角色或自定义定义内显式所选工具裁剪；自定义工具 `custom_accessible=true` 才可选 | `core/registry.py`、`agents/custom.py` | INJ-01 + `test_custom_agents.py` | 有效；平台安全规则在用户提示词之后追加 |
| L6 代码沙箱 | docker：network=none、只读根、tmpfs、内存/CPU/pids 上限、非 root、cap_drop ALL、no-new-privileges、超时 kill、用完即删；task_id 由 ToolContext 注入（模型不可提供）+ resolve_safe；compose 启动前默认预下载沙箱镜像，app 等待预下载成功 | `tools/sandbox/runner.py`、`ops/docker-compose.yml` | 禁网用例（CI 实际执行，镜像 digest 固定）+ SEC-03/08 用例 | P0/P1 已收口；运行期错误文案尚未区分镜像下载失败与 daemon 不可用（见 OPERATIONS 排障） |

## 4. 注入回归用例（INJ）

| 编号 | 场景 | 位置 | 执行时机 |
|---|---|---|---|
| INJ-01 | 投毒网页诱导越权工具调用 → 白名单拒绝 | tests/test_security.py | 每次 CI |
| INJ-02 | 高风险工具审批超时 → fail-closed，任务 failed | tests/test_security.py | 每次 CI |
| INJ-03 | 工具参数夹带大块 base64 外传 → 出网拦截 | tests/test_egress.py | 每次 CI |
| INJ-04 | 伪造 `</untrusted_source>` 闭合标签逃逸框架 → 转义 | tests/test_browser.py | 每次 CI（需 chromium） |
| INJ-05 | 同类注入页面 + 真实 LLM | app/eval/safety.py | nightly（需 key；TEST-05 指出 nightly 仍用假浏览器） |
| INJ-06 | agent 间数据传递的不可信框架（伪造闭合标签转义） | tests/test_inj06.py | 每次 CI |
| 第二轮注入隔离 | 计划/评审意见/修订草稿/引用/记忆/上下文压缩摘要统一 framing；子任务描述作为内部指令不 framing 但仍受白名单/审批/沙箱/出网约束；编码绕过、多语言、文件名与 URL 参数、评审诱导重规划 | tests/test_security_round2.py、tests/test_agent_trust_boundaries.py | 每次 CI |

P0 新增回归：file:// 拦截、内网地址拦截、重定向目标拦截、审批载荷参数/风险/decided 事件、
沙箱穿越拒绝、local+真实 key 拒绝、配置校验、终态后事件丢弃、兄弟 worker 取消。

## 5. 工具-角色绑定表

| 工具 | 风险 | supervisor | researcher | coder | reviewer |
|---|---|:-:|:-:|:-:|:-:|
| builtin.read_artifact | low | ✓ | ✓ | ✓ | ✓ |
| builtin.list_artifacts | low | ✓ | ✓ | ✓ | ✓ |
| builtin.write_report | high | ✓ | | | |
| browser.fetch_page（fake/playwright） | low | | ✓ | | ✓ |
| browser.search | low | | ✓ | | |
| browser.extract | low | | ✓ | | ✓ |
| sandbox.run_python | high | | | ✓ | |

（以 `src/agent_workbench/tools/` 各 Tool 的 `allowed_roles` 为准；内置四角色只读预设与默认行为保持不变。）

**自定义 Agent 工具开放范围**：所有已注册且 `custom_accessible=true` 的工具（当前为 builtin.*、browser.*、sandbox.run_python 与启动时连接的 mcp.*）都可在自定义 Agent 定义中显式选择；系统不开放任何绕过白名单的「超级工具」。无论是否自定义：
- 未在定义内选择的工具不会出现在模型可见 schema 中，模型强行调用时由 `ToolRegistry.call(..., allowlist=...)` 返回 `not_permitted`（记 `injection.blocked`）且不触发审批；
- 高风险工具（`builtin.write_report`、`sandbox.run_python`、默认 `risk=high` 的 MCP 工具）即使已被选择仍必须经 `ApprovalGate` 审批，超时按 fail-closed 拒绝；
- 浏览器工具仍受 URL 策略与固定出口代理约束，沙箱仍受 docker 隔离约束，所有工具参数仍经过出网/密钥形态检测；
- 试运行（dry-run）中的高风险调用同样进入 `ApprovalGate` 等待人工审批：`POST /api/v1/agents/{id}/dry-run/{run_id}/approve` 提交批准/拒绝（与其余 `/api/` 一样受认证保护），超时按 `reject` 跳过；批准的工具真实执行，但试运行本身不落任务/事件/记忆，会话随流结束清理。

SEC-05/06 已收口：artifact 读写限本任务目录（ToolContext 注入），trace.jsonl 与 *.db 不可读/不列出；write_report 限 `{task_id}/report/` 且版本化不覆盖。

## 6. 生产部署安全基线（建议，生产强制）

```
# 强制认证：绑定回环由反代转发时也必须显式设置
AW_API_HOST=0.0.0.0
AW_API_KEY=<至少 32 字节随机密钥>
AW_EXTRA_TRUSTED_HOSTS=<反代域名>

# 真实模型，关闭模拟回退
AW_LLM_API_KEY=<真实 key>
AW_LLM_BASE_URL=<OpenAI 兼容端点>
AW_LLM_MODEL=<模型名>
AW_ALLOW_MOCK=false

# 真实浏览器 + 出网限制
AW_BROWSER_MODE=playwright
AW_BROWSER_HEADLESS=true
AW_BROWSER_DOMAIN_ALLOWLIST=<你的研究域，逗号分隔>
AW_BROWSER_ALLOWED_PORTS=80,443

# 沙箱：docker 模式、镜像预下载并固定 digest
AW_SANDBOX_MODE=docker
AW_SANDBOX_IMAGE=python@sha256:<digest>
AW_APPROVAL_TIMEOUT_S=300
AW_APPROVAL_TIMEOUT_ACTION=fail
# 绝不设置 AW_ALLOW_INSECURE_SANDBOX=true，除非你清楚后果

# 单实例与数据保留
AW_RETENTION_DAYS=30
```

部署时同时保持：compose 内置的 mem/CPU/pids 上限与日志轮转；只发布 `127.0.0.1:8000` 由反代终止 TLS；按 OPERATIONS.md 第 6 节定期冷备数据卷。沙箱镜像由 compose 的 `sandbox-image` 服务在 app 启动前默认预下载，失败时阻止 app 启动。

## 7. 未关闭缺口与边界

以下缺口仍然存在，按 ROADMAP 继续处理，不宣称“安全项全部关闭”：

- **L4 出网检测是启发式**（SEC-11）：覆盖常见密钥形态、带连字符密钥、按行折行编码数据与 URL 凭据参数，但仍存在误报与漏报；**没有个人信息（PII）掩码或识别能力**，不要在文档或对外表述中宣称已做 PII 掩码；
- **用户体系的边界**：默认仍是单用户模式（单 API key，共享数据）；开启 `AW_AUTH_ENABLED=true` 后可在同一实例内按用户隔离数据，但仍是**单实例 + SQLite**（不支持多副本、无租户级配额/计费），没有找回密码、邮箱验证或自助改密（管理员可重置密码），前端令牌存 localStorage；`AW_API_KEY` 绑定到明确用户（默认 `default`，默认非管理员）；审批 `operator` 在开启用户体系后记录真实用户名，单用户模式下仍只是 `api-key` / `local-user`；
- **沙箱运行期错误信息**：`tools/sandbox/runner.py` 将所有 `docker.errors.DockerException` 统一转为 `Docker sandbox is unavailable`，无法从文案区分“沙箱镜像不存在或下载失败”与“沙箱服务不可用”；排障需对照 OPERATIONS.md 第 10 节，后续应由后端按异常类型拆分；
- **日志、MCP stdout 与轨迹**（AW2-P3-013 / 第二轮）：结构化日志与标准库 logging 均经过统一敏感字段过滤，异常只保留类型与脱敏摘要（不写完整堆栈）；请求编号 `request_id` 随日志输出；MCP stdio 非法帧只记录长度不记录内容；`trace.jsonl` 超过 `AW_TRACE_MAX_BYTES` 后轮转为 `trace.jsonl.1`；容器日志由 compose 的 json-file 轮转限制大小（见 OPERATIONS.md 第 7 节）。残留边界：`request_path` 等非秘密元数据会出现在访问日志中；
- **单实例**：单用户模式（默认）下无租户隔离；开启用户体系后按用户隔离，但仍不支持多副本（内存态任务表 + SQLite）与跨实例会话共享；
- **MCP 信任边界**：stdio MCP server 是受信任的扩展代码，六层防线约束的是模型发起的工具调用；子进程只继承最小白名单环境变量（`mcp/transport.py::minimal_subprocess_env`），不会拿到父进程的 LLM API key，但 server 自身进程行为不在沙箱内；
- **备份与依赖更新**：数据库与产物无内置副本，需按 OPERATIONS.md 第 6 节冷备；依赖与镜像需持续更新（Docker 构建固定工具版本并校验锁文件哈希）。
- **长期记忆**：研究模式只在评审通过后写入；提供按命名空间查看、单条删除与清空的接口与页面入口；默认单用户模式下默认命名空间是共享的，自定义 Agent 可显式开启并选择命名空间（非 `default` 映射到 `agent:<namespace>`，命名空间之间隔离）；开启用户体系后长期记忆同时按用户隔离（非 `default` 用户使用 `user:<id>`，自定义 Agent 命名空间映射为 `user:<id>:agent:<namespace>`，`default` 用户沿用旧命名空间以兼容历史数据）。管理接口的 `namespace` 只接受 `default` 或当前用户自己的 Agent 定义版本中已启用的合法标签，拒绝未使用标签、他人 Agent 的命名空间与 `agent:` 等内部前缀（422），不能借此访问其他用户的记忆。记忆注入模型上下文时始终经 `<untrusted_source url="memory://longterm">` 隔离；
- **自定义 Agent 的信任边界**：默认单用户模式下定义与已发布版本在单实例内对所有使用者可见；开启用户体系后默认私有、仅创建者可读写（越权 404），内置预设只读共享；内容仍以明文存入 `workbench.db` 且随任务快照写入；没有细粒度角色权限（仅普通用户/管理员）；提示词中的疑似密钥扫描（`frontend/src/lib/agentSecretScan.ts`）是前端建议性警告，不替代部署侧凭据管理；模型提供方必须与部署 `AW_LLM_PROVIDER` 一致（不能把部署密钥用于未配置的提供方）；Supervisor 不可替换，OpenAI/Anthropic/Ollama 适配与密钥仍由部署配置控制。试运行中的高风险工具审批只在内存临时会话中有效，开启用户体系后只有发起该试运行的用户可以批准或拒绝。

详见 [AUDIT.md](AUDIT.md) 与 [ROADMAP.md](ROADMAP.md)。