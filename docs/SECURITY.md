# 安全

> 前提：**网页内容不可信**。分层设防，每层有确定性回归用例。
> 本文按当前代码现状描述；未关闭的缺口明确列出，不冒充已防御。

## 1. 使用之前必读

- 默认配置面向**回环地址单机使用**。把 API 绑定到非回环地址时必须配置 `AW_API_KEY`，否则启动即拒绝（SEC-09）；单密钥认证不提供多用户/租户隔离。
- 配置真实 LLM key 后，模型生成的代码可能源自被投毒网页：沙箱必须用 docker 模式；
  `local` 模式在配置真实 key 时**启动即拒绝**，除非显式 `AW_ALLOW_INSECURE_SANDBOX=true`（P0 SEC-07）。
- 人工审批是高风险动作的唯一闸门：审批条现在展示脱敏后的完整参数与风险等级，
  `sandbox.run_python` 需二次确认（P0 SEC-04）。**看清参数再批准。**
- 漏洞报告：请通过 [GitHub Security Advisories](https://github.com/Bowen-Stack/AgentWorkbench/security/advisories/new) 提交，避免在公开 issue 中披露细节。

## 2. 威胁模型

| 威胁 | 入口 | 防线 |
|---|---|---|
| 网页投毒诱导工具滥用 | researcher 抓取的内容进入模型上下文 | L1 框架 + L5 白名单 + L3 审批 |
| SSRF / 本地文件读取 | 模型给出的 URL | L2 URL 策略（协议 + DNS + 逐请求拦截） |
| 数据外泄 | 工具参数夹带上下文 | L4 出网启发式（有误报，SEC-11） |
| 恶意代码执行 | coder 沙箱 | L6 禁网容器 + 审批 |
| 跨任务横向读取 | artifact 工具 | 已收口（SEC-05）：ToolContext 注入 task_id，`resolve_safe` 限制本任务目录，trace.jsonl 与 *.db 不可读 |
| agent 间注入传递 | 下游结果进入上级上下文 | 已收口（SEC-10）：agent 间数据传递全部加 `<untrusted_source>` 框架，伪造闭合标签转义（INJ-06） |

## 3. 六层防线（L1–L6）

| 层 | 机制 | 实现 | 回归 | 现状 |
|---|---|---|---|---|
| L1 净化 + 数据框架 | 去 script/style/控制字符；`<untrusted_source>` 包裹 + 伪造闭合标签转义；提示词不可信规则；**agent 间数据传递同样加框架**（SEC-10） | `security/sanitize.py`、`agents/context.py` | INJ-04 + INJ-06 | 有效；正则净化可绕过（SEC-12，P2） |
| L2 浏览器只读 + URL 策略 | 只读工具白名单；http/https only；DNS 解析后拒回环/私有/链路本地/保留/组播；域白名单子域后缀匹配；**CDP Fetch 逐请求拦截含重定向链** | `security/url_policy.py`、`tools/browser/playwright.py` | SEC-01/02 三用例 | P0 已收口；DNS rebinding TOCTOU 为已知残留 |
| L3 人工审批 | fail-closed（默认超时=任务 failed；`AW_APPROVAL_TIMEOUT_ACTION=reject` 可跳过该次调用）；单 pending 新替旧；载荷**键名 + 字符串值级秘密掩码** + 真实 risk_level；`approval.decided` 记录决定与操作者；前端二次确认 | `core/approval.py`、`security/redact.py` | INJ-02 + SEC-04 + FUNC-10 用例 | 基本收口；pending 落库（approvals 表）重启恢复为 pending（AW-P2-007）；decide 以 deadline 线性化，迟到决策不假成功（AW2-P2-009）；operator 由 API 请求显式携带或按认证主体填充（AW-P2-001）。已知限制：重启后对恢复审批的预先决策不生效——resume 重放工具调用时重新请求审批（fail-closed） |
| L4 出网检测 | 参数启发式（长 hex / 大 base64 等） | `security/egress.py` | INJ-03 | 有效但误报计入注入拦截（SEC-11，P2） |
| L5 角色白名单 | 注册表先于执行拒绝越权；schema 也按角色裁剪 | `core/registry.py` | INJ-01 | 有效 |
| L6 代码沙箱 | docker：network=none、只读根、tmpfs、内存/CPU/pids 上限、非 root、cap_drop ALL、no-new-privileges、超时 kill、用完即删；task_id 由 ToolContext 注入（模型不可提供）+ resolve_safe | `tools/sandbox/runner.py` | 禁网用例（CI 实际执行，镜像 digest 固定）+ SEC-03/08 用例 | P0/P1 已收口 |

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

（以 `src/agent_workbench/tools/` 各 Tool 的 `allowed_roles` 为准。SEC-05/06 已收口：artifact 读写限本任务目录
（ToolContext 注入），trace.jsonl 与 *.db 不可读/不列出；write_report 限 `{task_id}/report/` 且版本化不覆盖。）

## 6. 配置基线（建议）

```
AW_SANDBOX_MODE=docker
AW_BROWSER_DOMAIN_ALLOWLIST=<你的研究域，逗号分隔>
AW_APPROVAL_TIMEOUT_S=300
AW_API_HOST=127.0.0.1
# 绝不设置 AW_ALLOW_INSECURE_SANDBOX=true，除非你清楚后果
```

## 7. 未关闭缺口与边界

以下缺口仍然存在，按 ROADMAP 继续处理，不宣称“安全项全部关闭”：

- **L1 净化仍是正则实现**（SEC-12）：可被构造输入绕过，计划替换为真正的 HTML 解析器；
- **L4 出网检测是启发式**（SEC-11）：存在误报与漏报，命中只作为一道启发式闸门；
- **审批身份仍是单用户口径**：pending 已落库可重启恢复（AW-P2-007），operator 由请求显式携带
  或按认证主体填充（AW-P2-001），但没有多用户身份体系，operator 字符串不可作为强审计凭证；
- **日志与轨迹的敏感元数据**（AW2-P3-013）：`logs/` 已整目录 gitignore；事件落盘/SSE/审批载荷
  均经 `security/redact.py` 键名 + 值级掩码，启动日志只打印数据目录名不打印绝对路径。
  残留边界：uvicorn 访问日志含 URL 路径（任务 id 等非秘密元数据），structlog 业务日志的
  自由文本字段未做统一值级扫描——新增日志点时不得直接打印工具原始参数/模型原文；
- **单机单用户**：API 认证仅是可选单 API key，无租户隔离；
- **MCP 信任边界**：stdio MCP server 是受信任的扩展代码，六层防线约束的是模型发起的工具调用；
  子进程只继承最小白名单环境变量（`mcp/transport.py::minimal_subprocess_env`），不会拿到父进程的
  LLM API key，但 server 自身进程行为不在沙箱内；
- 轨迹保留、依赖与镜像持续更新等运营项。

详见 [AUDIT.md](AUDIT.md) 与 [ROADMAP.md](ROADMAP.md)。