"""配置文档漂移回归（C-C-001 / C-C-003）：OPERATIONS 全表与 env 示例对齐 Settings."""

from __future__ import annotations

import re
from pathlib import Path

from agent_workbench.config import Settings

_ROOT = Path(__file__).resolve().parents[2]


def _settings_env_names() -> set[str]:
    return {f"AW_{name.upper()}" for name in Settings.model_fields}


def _table_variables() -> set[str]:
    text = (_ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    return set(re.findall(r"^\| (AW_[A-Z0-9_]+) \|", text, flags=re.MULTILINE))


def _example_variables() -> set[str]:
    text = (_ROOT / "ops" / "env" / "local.env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^(?:# )?(AW_[A-Z0-9_]+)=", text, flags=re.MULTILINE))


def test_operations_table_covers_every_settings_field() -> None:
    missing = _settings_env_names() - _table_variables()
    assert not missing, f"OPERATIONS.md missing: {sorted(missing)}"


def test_operations_table_has_no_unknown_variables() -> None:
    allowed = _settings_env_names() | {"AW_ENV_FILE"}
    unknown = _table_variables() - allowed
    assert not unknown, f"OPERATIONS.md documents removed variables: {sorted(unknown)}"


def test_env_example_covers_every_settings_field() -> None:
    missing = _settings_env_names() - _example_variables()
    assert not missing, f"local.env.example missing: {sorted(missing)}"


def test_env_example_has_no_unknown_variables() -> None:
    unknown = _example_variables() - _settings_env_names()
    assert not unknown, f"local.env.example documents removed variables: {sorted(unknown)}"


def test_plan_appendix_no_stale_pre_src_paths() -> None:
    text = (_ROOT / "docs" / "PLAN.md").read_text(encoding="utf-8")
    stale = re.findall(
        r"app/(?:cli|core|api|llm|memory|agents|security|tools|eval|observability)/", text
    )
    assert not stale, f"PLAN.md still references removed app/ layout: {stale[:5]}"
