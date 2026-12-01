"""分层上下文投影测试（§8.1）：谁看到什么，在入口裁剪."""

from __future__ import annotations

from agent_workbench.agents.context import ContextProjector
from agent_workbench.core.models import Citation, Plan, Result, SubTask, Task
from agent_workbench.core.state import State

LONG_CONTENT = "全文细节" * 100


def _state() -> State:
    state = State(task=Task(title="t", goal="调研 2026 LLM Agent 框架趋势"))
    state.plan = Plan(
        subtasks=[
            SubTask(id="s1", kind="research", description="抓取趋势网页", assignee="researcher"),
            SubTask(id="s2", kind="code", description="汇总分析数据", assignee="coder"),
        ],
        termination_criterion="报告完成",
    )
    state.results = [
        Result(
            subtask_id="s1",
            agent="researcher",
            summary="趋势摘要：多 Agent 协作",
            content=LONG_CONTENT,
            citations=[Citation(url="https://example.com/x", excerpt="摘录")],
        )
    ]
    return state


def test_supervisor_sees_summaries_not_full_content() -> None:
    view = ContextProjector.supervisor(_state())
    joined = "\n".join(m.content for m in view)
    assert "趋势摘要：多 Agent 协作" in joined
    assert LONG_CONTENT not in joined
    assert "https://example.com/x" in joined


def test_supervisor_report_assembly_sees_full_content() -> None:
    view = ContextProjector.supervisor(_state(), include_content=True)
    assert LONG_CONTENT in "\n".join(m.content for m in view)


def test_worker_sees_only_own_subtask() -> None:
    state = _state()
    view = ContextProjector.worker(state, state.plan.subtasks[0])
    joined = "\n".join(m.content for m in view)
    assert "抓取趋势网页" in joined
    assert "汇总分析数据" not in joined
    assert LONG_CONTENT not in joined
    assert "[role:researcher]" in view[0].content


def test_coder_gets_input_dataset_description() -> None:
    state = _state()
    view = ContextProjector.worker(state, state.plan.subtasks[1])
    joined = "\n".join(m.content for m in view)
    assert "输入数据集描述" in joined
    assert "s1" in joined


def test_reviewer_sees_draft_and_citations() -> None:
    view = ContextProjector.reviewer(_state(), "# 草稿\n正文")
    joined = "\n".join(m.content for m in view)
    assert "# 草稿" in joined
    assert "https://example.com/x" in joined
    assert "[role:reviewer]" in view[0].content
