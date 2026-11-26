"""AgentWorkbench · 端到端多 Agent 研究工作台（自研编排循环）."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("agent-workbench")
except PackageNotFoundError:  # 源码直跑未安装时回退
    __version__ = "0.0.0.dev"
