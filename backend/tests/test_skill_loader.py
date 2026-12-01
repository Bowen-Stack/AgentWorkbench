"""Skill 模型 + 加载器单测（P3 §2.1）."""

from __future__ import annotations

import pytest

from agent_workbench.skill.loader import (
    SkillLoadError,
    _parse_frontmatter,
    discover_skills,
    load_skill,
)
from agent_workbench.skill.model import Skill


def _write_skill(root, name: str, body: str = "知识正文", **extra: str) -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    lines = [
        "---",
        f"name: {name}",
        f"description: {extra.get('description', '一句话描述')}",
    ]
    for key in ("version",):
        if key in extra:
            lines.extend([f"{key}: {extra[key]}"])
    for key in ("tools", "trigger"):
        if key in extra:
            lines.extend([f"{key}:", *[f"  - {item.strip()}" for item in extra[key].split(",")]])
    lines += ["---", "", body]
    (d / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")


def test_parse_frontmatter_scalar_and_list() -> None:
    text = "---\nname: finance\ndescription: d\ntools:\n  - a\n  - b\n---\n\n正文"
    fields, body = _parse_frontmatter(text)
    assert fields["name"] == "finance"
    assert fields["description"] == "d"
    assert fields["tools"] == ["a", "b"]
    assert body == "正文"


def test_parse_frontmatter_missing_delim_raises() -> None:
    with pytest.raises(SkillLoadError):
        _parse_frontmatter("no frontmatter")


def test_parse_frontmatter_list_item_without_key_raises() -> None:
    with pytest.raises(SkillLoadError):
        _parse_frontmatter("---\n- orphan\n---\nbody")


def test_load_skill_success(tmp_path) -> None:
    _write_skill(tmp_path, "finance", tools="calc", trigger="财报,分析")
    skill = load_skill(tmp_path / "finance")
    assert skill.name == "finance"
    assert skill.description == "一句话描述"
    assert skill.prompt == "知识正文"
    assert skill.tools == ["calc"]
    assert skill.trigger == ["财报", "分析"]
    assert skill.version == "1.0"


def test_load_skill_missing_file_raises(tmp_path) -> None:
    with pytest.raises(SkillLoadError):
        load_skill(tmp_path / "nonexistent")


def test_load_skill_missing_name_raises(tmp_path) -> None:
    d = tmp_path / "bad"
    d.mkdir()
    (d / "SKILL.md").write_text("---\ndescription: d\n---\nbody", encoding="utf-8")
    with pytest.raises(SkillLoadError):
        load_skill(d)


def test_discover_skills_scans_subdirs(tmp_path) -> None:
    _write_skill(tmp_path, "a")
    _write_skill(tmp_path, "b")
    (tmp_path / "plain.txt").write_text("x", encoding="utf-8")
    (tmp_path / "no_md").mkdir()
    skills = discover_skills(tmp_path)
    assert {s.name for s in skills} == {"a", "b"}


def test_discover_skills_empty_dir_raises(tmp_path) -> None:
    with pytest.raises(SkillLoadError):
        discover_skills(tmp_path)


def test_skill_render() -> None:
    skill = Skill(name="x", description="d", prompt="方法论", tools=["a", "b"])
    rendered = skill.render()
    assert "技能：x" in rendered
    assert "方法论" in rendered
    assert "a、b" in rendered
