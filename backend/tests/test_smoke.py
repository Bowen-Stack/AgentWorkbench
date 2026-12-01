"""最小冒烟测试：包可导入、版本号存在。

包导入与版本号冒烟；功能回归见各专题测试模块。
"""

from __future__ import annotations

import agent_workbench


def test_package_importable() -> None:
    assert agent_workbench is not None


def test_version_defined() -> None:
    assert isinstance(agent_workbench.__version__, str)
    assert agent_workbench.__version__ != ""
