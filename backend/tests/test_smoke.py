"""最小冒烟测试：包可导入、版本号存在。

M1 起将逐步替换为 core/llm/tools/security 的单元测试（见 docs/PLAN.md §14）。
"""

from __future__ import annotations


def test_package_importable() -> None:
    import app

    assert app is not None


def test_version_defined() -> None:
    import app

    assert isinstance(app.__version__, str)
    assert app.__version__ != ""
