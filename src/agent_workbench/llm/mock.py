"""MockProvider（§5.3）：脚本化响应序列，离线跑通全部链路.

- script：单一响应序列（单 Agent run 模式）
- by_role：按 system prompt 首行 [role:x] 标记路由（多 Agent 并发下仍确定）
记录每次请求（messages + tools），供 record/replay（§12.1）与测试断言。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from agent_workbench.core.models import LLMResponse, Message, StreamChunk, ToolCall
from agent_workbench.llm.provider import LLMProvider

_ROLE_TAG = re.compile(r"\[role:(\w+)\]")


class MockProvider(LLMProvider):
    def __init__(
        self,
        script: list[LLMResponse] | None = None,
        by_role: dict[str, list[LLMResponse]] | None = None,
    ) -> None:
        self._script = list(script or [])
        self._by_role = {role: list(responses) for role, responses in (by_role or {}).items()}
        self.requests: list[tuple[list[Message], list[dict[str, Any]] | None]] = []

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        self.requests.append((list(messages), tools))
        script = self._script
        if self._by_role:
            role = self._detect_role(messages)
            script = self._by_role.get(role, [])
        if script:
            return script.pop(0).model_copy(deep=True)
        return LLMResponse(content="(mock) 任务完成。", tokens=10)

    async def generate_stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        on_chunk: Callable[[StreamChunk], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        """模拟 token 级流式：把脚本响应内容按字符切块回调（离线可跑）.

        有工具调用的响应不产生文本流（工具调用无内容增量），直接落到 done chunk。
        """
        response = await self.generate(messages, tools)
        if on_chunk is None:
            return response
        content = response.content or ""
        for char in content:
            await on_chunk(StreamChunk(delta=char, tokens=response.tokens))
        await on_chunk(StreamChunk(done=True, tokens=response.tokens))
        return response

    @staticmethod
    def _detect_role(messages: list[Message]) -> str:
        if messages and messages[0].role == "system":
            match = _ROLE_TAG.search(messages[0].content)
            if match:
                return match.group(1)
        return "generic"


def demo_script() -> list[LLMResponse]:
    """离线演示脚本：一次工具调用 + 一次总结（run 命令 hello-world）."""
    return [
        LLMResponse(
            tool_calls=[ToolCall(name="builtin.list_artifacts", arguments={})],
            tokens=120,
        ),
        LLMResponse(
            content="(mock) 已完成工具调用循环：列出了 artifacts 目录，链路验证通过。",
            tokens=80,
        ),
    ]


def research_script() -> dict[str, list[LLMResponse]]:
    """离线多 Agent 演示脚本（research 命令）：规划→调研→分析→评审通过."""
    plan_json = (
        '{"subtasks": ['
        '{"id": "s1", "kind": "research", "description": "抓取并提炼 2026 LLM Agent 框架趋势",'
        ' "assignee": "researcher"},'
        '{"id": "s2", "kind": "code", "description": "汇总分析调研数据，产出对比结论",'
        ' "assignee": "coder"}],'
        ' "termination_criterion": "报告覆盖趋势与选型对比，引用可回访"}'
    )
    return {
        "supervisor": [
            LLMResponse(content=plan_json, tokens=150),
            LLMResponse(
                content=(
                    "# 2026 LLM Agent 框架趋势报告（mock 草稿）\n\n"
                    "多 Agent 监督式协作与效果评测成为选型主线；"
                    "自研编排与框架路线各有适用场景。\n\n"
                    "引用：https://example.com/llm-trends"
                ),
                tokens=300,
            ),
        ],
        "researcher": [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        name="browser.fetch_page",
                        arguments={"url": "https://example.com/llm-trends"},
                    )
                ],
                tokens=100,
            ),
            LLMResponse(
                content="趋势要点：多 Agent 监督式协作、工具治理、评测驱动选型（mock 调研结论）。",
                tokens=120,
            ),
        ],
        "coder": [
            LLMResponse(
                content=(
                    "汇总分析完成：自研路线适合展示底层能力，框架路线适合快速交付（mock 分析）。"
                ),
                tokens=80,
            ),
        ],
        "reviewer": [
            LLMResponse(content="事实核对通过，引用回访一致（mock 评审）。", tokens=90),
            LLMResponse(content='{"approved": true, "comments": ""}', tokens=40),
        ],
    }
