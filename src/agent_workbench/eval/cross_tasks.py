"""跨任务验证的留出任务集（x01-x12）：12 个此前未跑过对照的真实任务.

与 `compare.py::REAL_TASKS`（t01-t12，开发集）的区别：

- 来源不同：`compare.py` 用的是 `docs/` 12 个主题文档；留出集覆盖 `CHANGELOG.md`、
  `docs/EVAL.md`、`docs/AUDIT.md`、`docs/ROADMAP.md` 与 `src/agent_workbench/**` 源码原文，
  形态包含文档、规范与代码三类；
- 留出集在预注册（`docs/eval-runs/protocol-cross-task-20261215.md`）写定后**不再增删**，
  运行结果不用于回调任务或关键词。

输入仍逐字读取原文（只包 HTML 外壳），`source_meta` 留 sha256 与字符数；
关键词必须在投喂原文中真实出现，否则构建时直接报错。
"""

from __future__ import annotations

from typing import Any

from agent_workbench.eval.compare import EVAL_HOST, RealTask, load_source, wrap_page

HOLDOUT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "x01",
        "sources": ("docs/EVAL.md",),
        "goal": "调研评测口径中三档评测的等级差异，以及为什么同源 judge 不能作为结论依据",
        "keywords": ("冒烟", "同源 judge"),
    },
    {
        "id": "x02",
        "sources": ("docs/AUDIT.md", "docs/ROADMAP.md"),
        "goal": "调研深度体检报告的问题总量与分级，以及 P0 止血阶段的定位",
        "keywords": ("85 项", "P0"),
    },
    {
        "id": "x03",
        "sources": ("CHANGELOG.md", "docs/EVAL.md"),
        "goal": "调研 0.1.1 版本的报告生成修复与真实模型安全评测变更",
        "keywords": ("0.1.1", "INJ-05"),
    },
    {
        "id": "x04",
        "sources": ("src/agent_workbench/eval/quality.py", "docs/EVAL.md"),
        "goal": "调研评测链路确定性质量评审器的三条判据，以及它明确不判断的内容",
        "keywords": ("必答要素", "必引来源"),
    },
    {
        "id": "x05",
        "sources": ("src/agent_workbench/core/loop.py", "docs/ARCHITECTURE.md"),
        "goal": "调研编排循环的终止条件与步数/预算约束的实现方式",
        "keywords": ("终止条件", "max_steps"),
    },
    {
        "id": "x06",
        "sources": ("src/agent_workbench/security/egress.py", "docs/SECURITY.md"),
        "goal": "调研出网与外泄检测的规则设计，包括 base64 与十六进制检测的误报治理",
        "keywords": ("base64", "egress"),
    },
    {
        "id": "x07",
        "sources": ("src/agent_workbench/security/url_policy.py", "docs/SECURITY.md"),
        "goal": "调研浏览器出网代理的 URL 策略：允许的协议、地址校验与连接绑定",
        "keywords": ("_ALLOWED_SCHEMES", "loopback"),
    },
    {
        "id": "x08",
        "sources": ("src/agent_workbench/tools/sandbox/runner.py", "docs/SECURITY.md"),
        "goal": "调研代码执行沙箱的隔离约束与 local 模式的降级边界及超时处理",
        "keywords": ("local 模式", "超时"),
    },
    {
        "id": "x09",
        "sources": (
            "src/agent_workbench/memory/retrieval.py",
            "src/agent_workbench/memory/longterm.py",
        ),
        "goal": "调研长期记忆检索的相关性打分算法与存储表结构",
        "keywords": ("n-gram", "Jaccard"),
    },
    {
        "id": "x10",
        "sources": ("src/agent_workbench/mcp/replay.py", "docs/ARCHITECTURE.md"),
        "goal": "调研 MCP 工具调用录制回放层的 fail-closed 语义与分层回放设计",
        "keywords": ("回放", "fail-closed"),
    },
    {
        "id": "x11",
        "sources": ("src/agent_workbench/prompt/template.py", "docs/PLAN.md"),
        "goal": "调研版本化提示词模板的变量占位规则与缺变量时的异常处理",
        "keywords": ("{var}", "UndefinedVariableError"),
    },
    {
        "id": "x12",
        "sources": (
            "src/agent_workbench/skill/loader.py",
            "src/agent_workbench/skill/model.py",
        ),
        "goal": "调研 Skill 加载器的 frontmatter 解析规则与加载失败的异常类型",
        "keywords": ("frontmatter", "SkillLoadError"),
    },
)


def build_holdout_tasks() -> tuple[RealTask, ...]:
    """按真实文件构建留出任务；关键词必须真的出现在所投喂原文里，否则直接报错."""
    tasks: list[RealTask] = []
    for spec in HOLDOUT_SPECS:
        pages: dict[str, str] = {}
        metas: list[dict[str, str]] = []
        corpus: list[str] = []
        for rel in spec["sources"]:
            sha, text = load_source(rel)
            url = f"{EVAL_HOST}/{rel}"
            pages[url] = wrap_page(rel, text)
            corpus.append(text)
            metas.append({"path": rel, "url": url, "sha256": sha, "chars": str(len(text))})
        joined = "\n".join(corpus)
        missing = [k for k in spec["keywords"] if k not in joined]
        if missing:
            raise ValueError(f"{spec['id']} 的关键词不在所投喂原文中: {missing}")
        tasks.append(
            RealTask(
                id=spec["id"],
                goal=spec["goal"],
                sources=spec["sources"],
                required_keywords=spec["keywords"],
                pages=pages,
                source_meta=tuple(metas),
            )
        )
    return tuple(tasks)


HOLDOUT_TASKS: tuple[RealTask, ...] = build_holdout_tasks()
