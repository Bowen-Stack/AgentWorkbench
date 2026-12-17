# 参与指南

> 流程建议（ROADMAP 性质）：数值型门禁由项目负责人批准后生效。

## 1. 开始之前

1. 读 [INDEX.md](INDEX.md) 选择阅读顺序；动手修问题先读 [AUDIT.md](AUDIT.md) 对应条目与 [ROADMAP.md](ROADMAP.md)。
2. 本地跑通（[OPERATIONS.md](OPERATIONS.md) 第 2 节），确认 `pytest backend/tests -q` 与 `cd frontend && npm test` 全绿。
3. 历史 P0/P1/P2 阶段的大部分修复已落地但仍有个别已知缺口（以 AUDIT/ROADMAP 与测试为准），新改动按代码现状、测试门禁与文档同步要求评估。

## 2. 一个 PR 的要求

- 一个问题编号对应一个 PR（明确标注"同一 PR"的除外，如 SEC-01+SEC-02）；标题以编号开头，
  例如 `[SEC-01] 浏览器工具可读本地文件`。
- 描述写明 AUDIT 该条目**验收标准的满足情况**；修复必须带回归用例（探针现象反转为断言）。
- Conventional Commits（`fix:` / `feat:` / `ci:` / `docs:` / `chore:`）。
- 文档同步（INDEX.md 第 6 节维护规则）：改配置同步 OPERATIONS/PLAN 附录 A/env 示例；
  改接口或事件同步 API.md 与 SECURITY.md 绑定表；改安全边界同步 SECURITY.md；
  关闭 AUDIT 条目时更新 AUDIT 第 6 节排期表。
- 本地门禁：`ruff check backend`、`pytest backend/tests`、`npm run typecheck`、`npm test`、
  `npm run build`、`npm audit`（0 漏洞）。CI 是必需检查。

## 3. 测试约定

- 后端：pytest + pytest-asyncio（asyncio_mode=auto）；MockProvider 脚本化保证离线确定性；
  需要 chromium/docker 的用例用 `tests/helpers.py` 的可用性探测 skip。
- 回环 fixture 伺服：浏览器测试显式 `PlaywrightBrowser(allow_loopback=True)`；**生产路径恒 False**。
- 前端：Vitest + Testing Library（jsdom）；禁止渲染写死遥测数值（FUNC-09 守护测试）。
- 安全回归 INJ-01~04 每次 CI 必跑；INJ-05 仅 nightly。

## 4. 安全相关改动

先读 [SECURITY.md](SECURITY.md)；任何防线行为变化必须同步更新该文档与回归用例；
漏洞报告请通过 [GitHub Security Advisories](https://github.com/Bowen-Stack/AgentWorkbench/security/advisories/new) 提交。

## 5. 阶段复检

每个阶段结束重跑 AUDIT 附录 B 基线命令与 `docs/audit/probes.py`，结果记入 CHANGELOG.md，
并更新 ROADMAP 第 8 节门禁基线。