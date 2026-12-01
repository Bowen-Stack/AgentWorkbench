"""SkillRegistry 单测（P3 §2.3）."""

from __future__ import annotations

import pytest

from agent_workbench.skill.loader import SkillLoadError
from agent_workbench.skill.model import Skill
from agent_workbench.skill.registry import SkillRegistry


def _write_skill(root, name: str, tools: str = "") -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", "description: d"]
    if tools:
        lines.append("tools:")
        lines.extend(f"  - {t.strip()}" for t in tools.split(","))
    lines += ["---", "", "知识"]
    (d / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")


def test_register_and_get() -> None:
    reg = SkillRegistry()
    reg.register(Skill(name="a", description="d"))
    assert reg.get("a") is not None
    assert reg.get("missing") is None


def test_register_same_name_overrides() -> None:
    reg = SkillRegistry()
    reg.register(Skill(name="a", description="v1", prompt="old"))
    reg.register(Skill(name="a", description="v2", prompt="new"))
    assert len(reg) == 1
    assert reg.get("a").prompt == "new"  # type: ignore[union-attr]


def test_load_dir_scans(tmp_path) -> None:
    _write_skill(tmp_path, "a")
    _write_skill(tmp_path, "b", tools="t1,t2")
    reg = SkillRegistry()
    reg.load_dir(tmp_path)
    assert reg.names() == ["a", "b"]
    assert reg.get("b").tools == ["t1", "t2"]  # type: ignore[union-attr]


def test_load_dir_missing_dir_raises(tmp_path) -> None:
    reg = SkillRegistry()
    with pytest.raises(SkillLoadError):
        reg.load_dir(tmp_path / "nope")


def test_render_all_empty() -> None:
    assert SkillRegistry().render_all() == ""


def test_render_all_joins() -> None:
    reg = SkillRegistry()
    reg.register(Skill(name="a", description="d", prompt="方法论A"))
    reg.register(Skill(name="b", description="d", prompt="方法论B", tools=["x"]))
    rendered = reg.render_all()
    assert "技能：a" in rendered
    assert "技能：b" in rendered
    assert "方法论A" in rendered
    assert "方法论B" in rendered
    assert "x" in rendered
