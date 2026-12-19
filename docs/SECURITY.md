# 安全

> 前提：**网页内容不可信**。分层设防，每层有确定性回归用例。
> 本文按当前代码现状描述；未关闭的缺口明确列出，不冒充已防御。
> 产品定位：**多 Agent 研究与评测平台**，单实例部署、单用户口径；不支持用户自定义 Agent，没有多用户体系或租户隔离。

## 1. 使用之前必读

- 默认配置面向**回环地址单机使用**。把 API 绑定到非回环地址时必须配置 `AW_API_KEY`，否则启动即拒绝（SEC-09）；即使绑定 `127.0.0.1` 由反向代理对外提供服务，也请显式设置 `AW_API_KEY`。单密钥认证**不提供多用户/租户隔离**，所有访问者看到同一份任务、报告与长期记忆。
- 配置真实 LLM key 后，模型生成的代码可能源自被投毒网页：沙箱必须用 docker 模式；
  `local` 模式在配置真实 key 时**启动即拒绝**，除非显式 `AW_ALLOW_INSECURE_SANDBOX=true`（P0 SEC-07，不建议在生产使用）。
- 人工审批是高风险动作的唯一闸门：审批条展示脱敏后的完整参数与风险等级，
  `sandbox.run_python` 需二次确认（P0 SEC-04）。**看清参数再批准。**
- 生产部署请按第 6 节基线：强制 API key、关闭模拟模式（`AW_ALLOW_MOCK=false`）、启用真实浏览器（`AW_BROWSER_MODE=playwright`）、使用 docker 沙箱并预下载/固定镜像、设置资源与日志上限并定期备份（见 [OPERATIONS.md](OPERATIONS.md) 第 6–8 节）。
- 漏洞报告：请通过 [GitHub Security Advisories](https://github.com/Bowen-Stack/AgentWorkbench/security/advisories/new) 私密提交，避免在公开 issue 中披露细节。

## 2. 威胁模型

| 威胁 | 入口 | 防线 |
|---|---|---|
| 网页投毒诱导工具滥用 | researcher 抓取的内容进入模型上下文 | L1 框架 + L5 白名单 + L3 审批 |
| SSRF / 本地文件读取 | 模型给出的 URL | L2 URL 策略（协议 + 端口 + DNS 解析后拒绝内网/保留地址）+ 固定出口代理逐请求校验 |
| 数据外泄 | 工具参数夹带上下文 | L4 出网启发式（只识别密钥形态与高熵字符串，有误报/漏报，SEC-11）；**不识别也不掩码个人信息（PII）** |
| 恶意代码执行 | coder 沙箱 | L6 禁网容器 + 审批 |
| 跨任务横向读取 | artifact 工具 | 已收口（SEC-05）：ToolContext 注入 task_id，`resolve_safe` 限制本任务目录，trace.jsonl 与 *.db 不可读 |
| agent 间注入传递 | 下游结果进入上级上下文 | 已收口（SEC-10）：agent 间数据传递全部加 `<untrusted_source>` 框架，伪造闭合标签转义（INJ-06） |
| 未授权访问接口 | 公网/反代暴露 | 可选单 API key（`/api/*` 与 `/metrics`）；非回环绑定必须设置；探针与静态资源免认证；无用户级权限控制 |

## 3. 六层防线（L1–L6）

| 层 | 机制 | 实现 | 回归 | 现状 |
|---|---|---|---|---|
| L1 净化 + 数据框架 | 用真正的 HTML 解析器（`BeautifulSoup` + `lxml`）移除 script/style/noscript/template/textarea/title（含未闭合标签）、注释与控制字符，折叠空白并截断；`<untrusted_source>` 包裹 + 内容尖括号转义（伪造闭合标签无法逃逸）；提示词不可信规则；**agent 间数据传递同样加框架**（SEC-10） | `security/sanitize.py`、`agents/context.py` | INJ-04 + INJ-06 | 已使用解析器净化（SEC-12 已关闭） |
| L2 浏览器只读 + URL 策略 | 只读工具白名单；http/https only；DNS 解析后拒回环/私有/链路本地/保留/组播；域白名单子域后缀匹配；出网端口白名单（默认 80/443，端口校验先于 DNS）；**仅监听 127.0.0.1 的 HTTP/CONNECT 固定出口代理（PinnedEgressProxy）**：Chromium 的页面请求、子资源与重定向都经代理，代理重新执行策略并把上游连接固定到已校验的数字 IP | `security/url_policy.py`、`tools/browser/proxy.py`、`tools/browser/playwright.py` | SEC-01/02 三用例、AW-02 专项实验 | 有效；URL 策略与浏览器 DNS 之间的 TOCTOU 由固定出口代理解除，但 Chromium 启动参数显式禁用回环代理绕过仍需固化（AW-N3） |
| L3 人工审批 | fail-closed（默认超时=任务 failed；`AW_APPROVAL_TIMEOUT_ACTION=reject` 可跳过该次调用）；单 pending 新替旧；载荷**键名 + 字符串值级秘密掩码** + 真实 risk_level；`approval.decided` 记录决定与操作者；前端二次确认；待审批项落库（`approvals` 表）并在重启后恢复 | `core/approval.py`、`security/redact.py` | INJ-02 + SEC-04 + FUNC-10 用例 | 基本收口；`operator` 由服务端认证面推导（`api-key` / `local-user`），调用方不能自报身份，但不是强身份审计；decide 以 deadline 线性化，迟到决策不假成功；重启后对恢复审批的预先决策不生效——resume 重放工具调用时重新请求审批（fail-closed） |
| L4 出网检测 | 工具参数启发式：`sk-` 密钥、`Bearer` token、大块高熵 base64（>1KB 且字符集密度/熵达标）、长裸 hex（64+ 且字符多样）。**仅针对密钥形态和高熵字符串，不做 PII（邮箱/手机号/身份证号等）识别或掩码**。落盘/展示另有 `mask_secrets` / `redact_event_payload` 做键名与秘密值掩码 | `security/egress.py`、`security/redact.py` | INJ-03 | 有效但存在误报与漏报（SEC-11）；命中计入注入拦截/出网拦截统计（`egress.blocked` 单独计数） |
| L5 角色白名单 | 注册表先于执行拒绝越权；schema 也按角色裁剪 | `core/registry.py` | INJ-01 | 有效 |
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

（以 `src/agent_workbench/tools/` 各 Tool 的 `allowed_roles` 为准；角色固定，不支持用户自定义 Agent。
SEC-05/06 已收口：artifact 读写限本任务目录（ToolContext 注入），trace.jsonl 与 *.db 不可读/不列出；write_report 限 `{task_id}/report/` 且版本化不覆盖。）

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

- **L4 出网检测是启发式**（SEC-11）：只覆盖少数密钥形态与高熵字符串，存在误报与漏报；**没有个人信息（PII）掩码或识别能力**，不要在文档或对外表述中宣称已做 PII 掩码；
- **没有多用户体系与租户隔离**：API 认证是可选单 API key（非回环绑定强制），所有访问者共享同一实例的数据；审批 `operator` 仅由服务端认证面推导（`api-key` / `local-user`），不是强身份审计；
- **浏览器代理绕过参数尚未显式固化**（AW-N3）：当前依赖 Playwright 在配置代理时自动禁止回环绕过（AW-02 实测本机地址请求均经代理）；建议后续在启动参数中显式传入，避免更换启动方式后失效；
- **沙箱运行期错误信息**：`tools/sandbox/runner.py` 将所有 `docker.errors.DockerException` 统一转为 `Docker sandbox is unavailable`，无法从文案区分“沙箱镜像不存在或下载失败”与“沙箱服务不可用”；排障需对照 OPERATIONS.md 第 9 节，后续应由后端按异常类型拆分；
- **日志与轨迹的敏感元数据**（AW2-P3-013）：`logs/` 已整目录 gitignore；事件落盘/SSE/审批载荷均经 `security/redact.py` 键名 + 值级掩码，启动日志只打印数据目录名不打印绝对路径。残留边界：uvicorn 访问日志含 URL 路径（任务 id 等非秘密元数据），structlog 业务日志的自由文本字段未做统一值级扫描——新增日志点时不得直接打印工具原始参数/模型原文；容器日志由 compose 的 json-file 轮转限制大小（见 OPERATIONS.md 第 7 节），但事件轨迹 `trace.jsonl` 单文件大小尚无硬上限；
- **单机单用户**：API 认证仅是可选单 API key，无租户隔离；多副本不在支持范围内（内存态任务表 + SQLite）；
- **MCP 信任边界**：stdio MCP server 是受信任的扩展代码，六层防线约束的是模型发起的工具调用；子进程只继承最小白名单环境变量（`mcp/transport.py::minimal_subprocess_env`），不会拿到父进程的 LLM API key，但 server 自身进程行为不在沙箱内；
- **备份与依赖更新**：数据库与产物无内置副本，需按 OPERATIONS.md 第 6 节冷备；依赖与镜像需持续更新。

详见 [AUDIT.md](AUDIT.md) 与 [ROADMAP.md](ROADMAP.md)。