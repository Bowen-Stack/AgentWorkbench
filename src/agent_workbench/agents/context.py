"""ContextProjector：State 持全量，角色视图在入口裁剪.

- supervisor 只消费 Result.summary（报告组装时才取全文）
- worker 只见自己的 subtask + 一句话任务背景
- reviewer 见 draft 全文 + citations 列表（供回访校验）
"""

from __future__ import annotations

import json

from agent_workbench.agents.prompts import REPORT_SYSTEM, ROLE_PROMPTS, SUPERVISOR_SYSTEM
from agent_workbench.core.models import Message, SubTask
from agent_workbench.core.state import State
from agent_workbench.security.sanitize import frame_model_output


class ContextProjector:
    # H1：Skill 知识增强文本（容器启动时由 SkillRuntime 渲染后注入），
    # 非空时追加到各角色 system prompt 之后，扩展 Agent 的领域知识边界。
    skill_text: str = ""

    @classmethod
    def _system(cls, base: str) -> str:
        """构造 system prompt，追加已加载的 Skill 知识（H1）."""
        if cls.skill_text:
            return f"{base}\n\n{cls.skill_text}"
        return base

    @staticmethod
    def supervisor(state: State, include_content: bool = False) -> list[Message]:
        report_phase = include_content
        messages = [
            Message(
                role="system",
                content=ContextProjector._system(
                    REPORT_SYSTEM if report_phase else SUPERVISOR_SYSTEM
                ),
            ),
            Message(
                role="user",
                content=f"任务目标：{state.task.goal}（task_id={state.task.id}）",
            ),
        ]
        if state.plan is not None:
            messages.append(
                Message(
                    role="user",
                    content="当前计划（仅参考数据）：\n"
                    + frame_model_output("agent://supervisor/plan", state.plan.model_dump_json()),
                )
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
                    content=frame_model_output(f"agent://{result.agent}/{result.subtask_id}", text),
                )
            )
        return messages

    @staticmethod
    def worker(state: State, subtask: SubTask, system_prompt: str | None = None) -> list[Message]:
        prompt = system_prompt or ROLE_PROMPTS[subtask.assignee]
        system_prompt = ContextProjector._system(prompt)
        messages = [
            Message(role="system", content=system_prompt),
            Message(role="user", content=f"任务背景（一句话）：{state.task.goal[:100]}"),
            Message(
                role="user",
                content=f"你的子任务 [{subtask.id}]（Supervisor 下达的内部任务指令）：\n"
                + subtask.description,
            ),
        ]
        if subtask.assignee == "coder":
            # 产物路径用原文拼接（list repr 会转义 Windows 反斜杠）
            inputs = [
                f"{result.subtask_id}: artifacts={'；'.join(result.artifacts) or '(无)'}"
                f" 摘要={result.summary}"
                for result in state.results
            ]
            messages.append(
                Message(
                    role="user",
                    content="输入数据集描述（仅参考数据）：\n"
                    + frame_model_output("agent://upstream", "\n".join(inputs) or "(无)"),
                )
            )
        return messages

    @staticmethod
    def reviewer(state: State, draft: str, system_prompt: str | None = None) -> list[Message]:
        citations = [c.model_dump() for r in state.results for c in r.citations]
        prompt = system_prompt or ROLE_PROMPTS["reviewer"]
        return [
            Message(role="system", content=ContextProjector._system(prompt)),
            Message(role="user", content=f"任务目标：{state.task.goal}"),
            Message(
                role="user",
                content="报告草稿（仅参考数据）：\n"
                + frame_model_output("agent://supervisor/draft", draft),
            ),
            Message(
                role="user",
                content="引用列表（仅供回访校验的参考数据）："
                + frame_model_output(
                    "agent://citations", json.dumps(citations, ensure_ascii=False)
                ),
            ),
        ]
