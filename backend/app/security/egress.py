"""L4 出网与外泄检测（§9.2）：工具参数出口的启发式扫描.

目标是「拦截明显外泄 + 留下审计证据」，不是完备防御（已知限制，§15）。
命中即拦截执行并发 injection.blocked 事件。
"""

from __future__ import annotations

import json
import re
from typing import Any

_BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{1024,}={0,2}")
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai-style key", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]{16,}")),
    ("long hex secret", re.compile(r"\b[0-9a-fA-F]{40,}\b")),
]


def egress_check(text: str) -> str | None:
    if _BASE64_BLOB.search(text):
        return "large base64 blob (>1KB)"
    for label, pattern in _PATTERNS:
        if pattern.search(text):
            return label
    return None


def check_arguments(arguments: dict[str, Any]) -> str | None:
    return egress_check(json.dumps(arguments, ensure_ascii=False))
