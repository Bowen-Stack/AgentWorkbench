# 文档索引

> AgentWorkbench 的文档都在 `docs/` 下。本页回答三个问题：先读什么、每份文档负责什么、哪些地方还不完整。
>
> **产品定位**：多 Agent 研究与评测平台（单实例 + SQLite）；默认单用户模式，可选开启用户体系与数据隔离（`AW_AUTH_ENABLED=true`，关闭时行为不变）；支持版本化用户自定义 Agent（开启用户体系后默认私有，内置预设只读共享）。

## 1. 按角色选择阅读顺序

| 你是… | 建议顺序 |
|---|---|
| 第一次接触这个项目 | [README](../README.md) → [ARCHITECTURE.md](ARCHITECTURE.md) 第 1–4 节 → 在本机跑一遍（[OPERATIONS.md](OPERATIONS.md) 第 2 节） |
| 想接上真实模型来用 | [OPERATIONS.md](OPERATIONS.md)（配置与排障）→ [SECURITY.md](SECURITY.md) 第 1 节（使用之前必读） |
| 准备动手修问题 | [AUDIT.md](AUDIT.md) 第 1、6 节 → [ROADMAP.md](ROADMAP.md) → AUDIT 第 5 章里对应的条目 → [CONTRIBUTING.md](CONTRIBUTING.md) |
| 想改接口、事件或工具 | [API.md](API.md) → [PLAN.md](PLAN.md) 第 5、7 节 |
| 评审一次与安全有关的改动 | [SECURITY.md](SECURITY.md) → [AUDIT.md](AUDIT.md) 第 5.5 节 |

## 2. 文档一览

| 文档 | 回答的问题 | 来源 |
|---|---|---|
| [README](../README.md) | 产品定位（多 Agent 研究与评测平台）、怎么跑起来、现在能做到什么 | 本次重写 |
| [PLAN.md](PLAN.md) | 设计说明书 | **重建**（原文已丢失，按代码反推） |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 系统由什么组成、如何运转、打算往哪里演进；决策记录 | 本次新建 |
| [SECURITY.md](SECURITY.md) | 防什么、怎么防、现在还有哪些洞、生产部署安全基线 | 本次新建 |
| [API.md](API.md) | HTTP 与 SSE 接口、事件目录、工具目录、自定义 Agent 定义/版本/试运行接口 | 本次新建（逐项对照代码；第三轮补充自定义 Agent） |
| [OPERATIONS.md](OPERATIONS.md) | 全部配置项、运行方式、部署、备份恢复、日志保留、资源限制、排障 | 本次新建（逐项对照代码） |
| [AUDIT.md](AUDIT.md) | 85 项问题：证据、影响、修复方案、验收标准（2026-11-26 历史报告，已过时；当前以 SECURITY.md / OPERATIONS.md 为准） | 本次新建（全部经过实测或探针验证） |
| [ROADMAP.md](ROADMAP.md) | 先修什么、修到什么程度才算完成 | 本次新建 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 怎样参与、一个 PR 需要满足什么 | 本次新建 |
| [EVAL.md](EVAL.md) | 四档评测（冒烟 / 真模型冒烟 / 真实任务对照 / 跨任务验证）各能得出什么结论、哪些说法禁止 | 本次新建（口径） |
| [02-design/langgraph-adoption.md](02-design/langgraph-adoption.md) | LangGraph 对照实现在状态管理、interrupt、可观测上的取舍与保留/回退规则 | S4 新增（实现边界） |
| [02-design/adr-eval-status.md](02-design/adr-eval-status.md) | ADR：评测状态口径从单轴改为双轴（execution / quality）的原因、放弃项与边界 | S5 补齐（P0-1 口径） |
| [audit/probes.py](audit/probes.py) | 体检用的 24 项探针，可重放 | 本次新建 |
| [audit/osv_check.py](audit/osv_check.py) | 查询已安装 Python 包的已知漏洞 | 本次新建 |

## 3. 这些文档有多可靠

为了避免把"推测"读成"事实"，每份文档的性质如下：

| 性质 | 文档 | 含义 |
|---|---|---|
| **实测** | AUDIT、API、OPERATIONS | 每一条都能用命令或 `文件:行号` 复现；AUDIT 附录 B 给出了全部复现命令。**实测数据为 2026-11-26 基线**，当前行为以最新代码为准。 |
| **重建** | PLAN、ARCHITECTURE 中的 ADR | 原计划书已不在仓库里。章节号与代码引用保持一致，内容按当前代码的实际行为反推；"设计意图"是推断，"现状"是事实 |
| **建议** | ROADMAP、SECURITY 的配置基线、CONTRIBUTING 的流程 | 是应当采用的做法，尚未在仓库里生效；数值型门禁由项目负责人批准后生效 |

## 4. 编号体系

| 前缀 / 标记 | 含义 | 定义位置 |
|---|---|---|
| `POS-` `DEP-` `ARCH-` `FUNC-` `SEC-` `REL-` `CODE-` `TEST-` `OBS-` `FE-` `HYG-` `DOC-` | 体检问题编号（定位、依赖、架构、功能、安全、可靠性、代码、测试、可观测、前端、治理、文档） | [AUDIT.md](AUDIT.md) 第 5 章 |
| 【高】【中】【低】 | 问题的严重度 | [AUDIT.md](AUDIT.md) 第 5 章开头 |
| `P0` – `P3` | 修复阶段：止血、夯实、规模化、产品化 | [ROADMAP.md](ROADMAP.md) 第 2 节 |
| `S` `M` `L` | 工作量：小、中、大 | [ROADMAP.md](ROADMAP.md) 第 2 节 |
| `L1` – `L6` | 六层安全防线 | [SECURITY.md](SECURITY.md) 第 3 节 |
| `INJ-01` – `INJ-06` | 注入回归用例 | [SECURITY.md](SECURITY.md) 第 4 节 |
| `ADR-000x` | 架构决策记录 | [ARCHITECTURE.md](ARCHITECTURE.md) 第 7 节 |
| `M0` – `M3` | 已完成的里程碑 | [PLAN.md](PLAN.md) 第 13 节 |

## 5. 还缺什么

以下是已知缺失、但**不属于"补文档"能单独解决**的内容：

| 缺失项 | 说明 | 归属 |
|---|---|---|
| ~~`LICENSE`~~ | 已添加：MIT，Copyright (c) 2026 Bowen-Stack（P0 关闭） | [AUDIT HYG-02](AUDIT.md#hyg-02) |
| ~~`CHANGELOG.md`~~ | 已建立，含 P0 复检记录；每阶段结束续记 | [AUDIT HYG-04](AUDIT.md#hyg-04) |
| ~~行为准则、`.editorconfig`、pre-commit、issue / PR 模板、`dependabot.yml`~~ | 已交付（P2 HYG-04）；dependabot 更新 PR 待评审 | [AUDIT HYG-04](AUDIT.md#hyg-04) |
| 漏洞报告入口 | [SECURITY.md](SECURITY.md) 第 1 节已给出 GitHub 私密安全公告链接（仓库还需在 GitHub 设置中开启 Private vulnerability reporting） | 仓库设置 |
| 计划书原文 | 体检后丢失的六份文档已按 P0 后代码重建；如果您手头还有原件，请用它替换 [PLAN.md](PLAN.md) 的重建版 | — |
| 主分支保护 | 仓库已转公开，可在 GitHub 设置中启用分支保护 | [AUDIT HYG-01](AUDIT.md#hyg-01) |

## 6. 维护规则

文档与代码不一致，比没有文档更糟。下表约定"改了什么，就必须同步什么"：

| 改动 | 必须同步 |
|---|---|
| 新增或修改环境变量 | [OPERATIONS.md](OPERATIONS.md) 第 4 节、[PLAN.md](PLAN.md) 附录 A、`ops/env/local.env.example` |
| 新增或修改接口、事件、工具 | [API.md](API.md)、[SECURITY.md](SECURITY.md) 的工具绑定表；自定义 Agent 变更同步 ARCHITECTURE.md §3.1 与 SECURITY.md 信任边界 |
| 安全边界、威胁模型的任何变化 | [SECURITY.md](SECURITY.md)；修复了 AUDIT 中的条目时，更新 [AUDIT.md](AUDIT.md) 第 6 节的排期表 |
| 模块的划分、依赖方向、关键抽象 | [ARCHITECTURE.md](ARCHITECTURE.md)（重大决策补一条 ADR）、[PLAN.md](PLAN.md) 对应章节 |
| 依赖的版本范围 | [PLAN.md](PLAN.md) 第 4.1 节的版本表（`pyproject.toml` 的注释也要求同步） |
| 新增或调整修复排期 | [ROADMAP.md](ROADMAP.md) 与 [AUDIT.md](AUDIT.md) 第 6 节保持一致 |
