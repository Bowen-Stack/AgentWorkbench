"""Tool 基类：schema + risk + allowed_roles + timeout."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from pydantic import BaseModel

from agent_workbench.core.models import RiskLevel


class Tool(ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    args_model: ClassVar[type[BaseModel]]
    risk: ClassVar[RiskLevel] = "low"
    allowed_roles: ClassVar[frozenset[str]] = frozenset()
    # 是否允许用户自定义 Agent 显式选择该工具（仍需定义内白名单 + 高风险审批）
    custom_accessible: ClassVar[bool] = True
    timeout_s: ClassVar[float] = 30.0
    context_fields: ClassVar[frozenset[str]] = frozenset()

    @classmethod
    def schema(cls) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": cls.name,
                "description": cls.description,
                "parameters": cls.args_model.model_json_schema(),
            },
        }

    @abstractmethod
    async def run(self, **kwargs: Any) -> str:
        """执行副作用，返回文本结果；超时/取消由注册表统一治理.

        子类用具名参数（``run(self, url: str, task_id: str)``）覆盖本 ``**kwargs``
        签名：参数 = args_model 字段 + context_fields 字段，由 ToolRegistry 校验
        后以 ``tool.run(**kwargs)`` 展开调用，运行时必含所需参数。mypy 因 LSP
        （``**kwargs`` 接受任意关键字）对具名覆盖报 ``override``，属已知设计取舍，
        子类在签名处加 ``# type: ignore[override]`` 并附说明。
        """
