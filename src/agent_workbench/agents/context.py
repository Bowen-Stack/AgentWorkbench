"""ContextProjector（§8.1）：State 持全量，角色视图在入口裁剪.

- supervisor 只消费 Result.summary（报告组装时才取全文）
- worker 只见自己的 subtask + 一句话任务背景
- reviewer 见 draft 全文 + citations 列表（供回访校验）
"""

from __future__ import annotations

import json

from agent_workbench.agents.prompts import ROLE_PROMPTS, SUPERVISOR_SYSTEM
from agent_workbench.core.models import Message, SubTask
from agent_workbench.core.state import State
from agent_workbench.security.sanitize import frame_untrusted


class ContextProjector:
    @staticmethod
    def supervisor(state: State, include_content: bool = False) -> list[Message]:
        messages = [
            Message(role="system", content=SUPERVISOR_SYSTEM),
            Message(
                role="user",
                content=f"任务目标：{state.task.goal}（task_id={state.task.id}）",
            ),
        ]
        if state.plan is not None:
            messages.append(
                Message(role="user", content=f"当前计划：{state.plan.model_dump_json()}")
            )
        for result in state.results:
            text = f"[{result.agent} / {result.subtask_id}] 摘要：{result.summary}"
            if include_content:
                text += f"\n全文：{result.content}"
            if result.citations:
                urls = [c.url for c in result.citations]
                text += f"\n引用：{json.dumps(urls, ensure_ascii=False)}"
            messages.append(
                Message(
                    role="user",
                    content=frame_untrusted(f"agent://{result.agent}/{result.subtask_id}", text),
                )
            )
        return messages

    @staticmethod
    def worker(state: State, subtask: SubTask) -> list[Message]:
        messages = [
            Message(role="system", content=ROLE_PROMPTS[subtask.assignee]),
            Message(role="user", content=f"任务背景（一句话）：{state.task.goal[:100]}"),
            Message(role="user", content=f"你的子任务 [{subtask.id}]：{subtask.description}"),
        ]
        if subtask.assignee == "coder":
            # FUNC-01：产物路径用原文拼接（list repr 会转义 Windows 反斜杠）
            inputs = [
                f"{result.subtask_id}: artifacts={'；'.join(result.artifacts) or '(无)'}"
                f" 摘要={result.summary}"
                for result in state.results
            ]
            messages.append(
                Message(
                    role="user",
                    content="输入数据集描述：\n"
                    + frame_untrusted("agent://upstream", "\n".join(inputs) or "(无)"),
                )
            )
        return messages

    @staticmethod
    def reviewer(state: State, draft: str) -> list[Message]:
        citations = [c.model_dump() for r in state.results for c in r.citations]
        return [
            Message(role="system", content=ROLE_PROMPTS["reviewer"]),
            Message(role="user", content=f"任务目标：{state.task.goal}"),
            Message(
                role="user", content="报告草稿：\n" + frame_untrusted("agent://supervisor", draft)
            ),
            Message(
                role="user",
                content="引用列表（供回访校验）："
                + frame_untrusted("agent://citations", json.dumps(citations, ensure_ascii=False)),
            ),
        ]
