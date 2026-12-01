"""Skill 加载器（P3 §2.1）：从目录解析 SKILL.md，fail-closed.

frontmatter 解析自研（不引 PyYAML）：
- 只支持扁平的 `key: value` 标量与 `list`（缩进 `- item`），够 Skill 元数据用。
- 解析失败 / 缺必填字段 → 抛 SkillLoadError，调用方决定跳过还是整体失败（默认 fail-closed）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_workbench.skill.model import Skill

FRONTMATTER_DELIM = "---"
_FRONTMATTER_PARTS = 3  # ['', 字段块, 正文块]


class SkillLoadError(Exception):
    """Skill 加载失败（文件缺失 / frontmatter 非法 / 缺必填字段）."""


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """解析 `---\\n...\\n---\\n` 前导块，返回 (字段, 正文).

    仅支持标量与缩进列表；非法行抛 SkillLoadError（不静默吞掉）。
    """
    if not text.startswith(FRONTMATTER_DELIM):
        raise SkillLoadError("missing YAML frontmatter (must start with '---')")
    parts = text.split(FRONTMATTER_DELIM, 2)
    # 三段式：['', 字段块, 正文块]；不足三段 = 缺结尾分隔符
    if len(parts) != _FRONTMATTER_PARTS:
        raise SkillLoadError("unterminated YAML frontmatter")
    raw, body = parts[1], parts[2]
    fields: dict[str, Any] = {}
    current_list: str | None = None
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current_list is None:
                raise SkillLoadError(f"list item without a key: {stripped!r}")
            fields[current_list].append(stripped[2:].strip())
            continue
        if ":" not in stripped:
            raise SkillLoadError(f"malformed frontmatter line: {stripped!r}")
        key, _, value = stripped.partition(":")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if value == "":
            fields[key] = []
            current_list = key
        else:
            fields[key] = value
            current_list = None
    return fields, body.lstrip("\n")


def load_skill(directory: Path) -> Skill:
    """加载单个 Skill 目录，返回 Skill；缺文件 / 非法 → SkillLoadError."""
    skill_md = directory / "SKILL.md"
    if not skill_md.is_file():
        raise SkillLoadError(f"SKILL.md not found under {directory}")
    try:
        text = skill_md.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkillLoadError(f"cannot read {skill_md}: {exc}") from exc
    fields, body = _parse_frontmatter(text)

    name = fields.get("name")
    description = fields.get("description")
    if not isinstance(name, str) or not name.strip():
        raise SkillLoadError(f"{skill_md}: missing required field 'name'")
    if not isinstance(description, str) or not description.strip():
        raise SkillLoadError(f"{skill_md}: missing required field 'description'")

    tools = fields.get("tools", [])
    trigger = fields.get("trigger", [])
    if not isinstance(tools, list) or not isinstance(trigger, list):
        raise SkillLoadError(f"{skill_md}: 'tools' and 'trigger' must be lists")

    return Skill(
        name=name.strip(),
        description=description.strip(),
        prompt=body.strip(),
        tools=[str(t) for t in tools],
        trigger=[str(t) for t in trigger],
        version=str(fields.get("version", "1.0")),
        source=directory,
    )


def discover_skills(skills_dir: Path) -> list[Skill]:
    """扫描目录，加载每个含 SKILL.md 的子目录；单个失败即抛（fail-closed）."""
    if not skills_dir.is_dir():
        raise SkillLoadError(f"skills directory not found: {skills_dir}")
    found = False
    skills: list[Skill] = []
    for child in sorted(skills_dir.iterdir()):
        if not child.is_dir() or not (child / "SKILL.md").is_file():
            continue
        found = True
        skills.append(load_skill(child))
    if not found:
        raise SkillLoadError(f"no SKILL.md found under {skills_dir}")
    return skills
