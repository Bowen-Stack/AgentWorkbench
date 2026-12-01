"""Prompt 模板 + 注册表单测（P3 §3.1）."""

from __future__ import annotations

import pytest

from agent_workbench.prompt.registry import PromptRegistry
from agent_workbench.prompt.template import PromptTemplate, UndefinedVariableError


def test_template_render_with_variables() -> None:
    t = PromptTemplate(role="x", template="你好 {name}，任务：{goal}")
    assert t.render(name="袁博文", goal="分析") == "你好 袁博文，任务：分析"


def test_template_json_literal_not_treated_as_variable() -> None:
    # prompt 里内嵌 JSON 示例（supervisor 拆解计划），不能当成变量占位
    t = PromptTemplate(
        role="x", template='输出 JSON：{"subtasks": [{"id", "kind"}]}，变量是 {goal}'
    )
    assert t.variables() == {"goal"}
    assert t.render(goal="g") == '输出 JSON：{"subtasks": [{"id", "kind"}]}，变量是 g'


def test_template_variables() -> None:
    t = PromptTemplate(role="x", template="{a} 和 {b} 与 {a}")
    assert t.variables() == {"a", "b"}


def test_template_missing_variable_raises() -> None:
    t = PromptTemplate(role="x", template="需要 {missing}")
    with pytest.raises(UndefinedVariableError):
        t.render()


def test_registry_default_roles() -> None:
    reg = PromptRegistry()
    assert reg.roles() == ["coder", "researcher", "reviewer", "supervisor"]


def test_registry_get_v1_backward_compat() -> None:
    reg = PromptRegistry()
    t = reg.get("supervisor")
    assert t.version == "1.0"
    assert "[role:supervisor]" in t.template
    assert "不可信数据" in t.template


def test_registry_missing_role_raises() -> None:
    reg = PromptRegistry()
    with pytest.raises(KeyError):
        reg.get("ghost")


def test_registry_missing_version_raises() -> None:
    reg = PromptRegistry()
    with pytest.raises(KeyError):
        reg.get("supervisor", "99.0")


def test_registry_register_new_version() -> None:
    reg = PromptRegistry()
    reg.register(PromptTemplate(role="supervisor", version="2.0", template="新版 {goal}"))
    assert reg.versions("supervisor") == ["1.0", "2.0"]
    assert reg.render("supervisor", "2.0", goal="g") == "新版 g"
    # 旧版仍在，可回放
    assert "[role:supervisor]" in reg.render("supervisor", "1.0")


def test_registry_render_fail_closed_on_missing_var() -> None:
    reg = PromptRegistry()
    reg.register(PromptTemplate(role="coder", version="2.0", template="用 {lang}"))
    with pytest.raises(UndefinedVariableError):
        reg.render("coder", "2.0")
