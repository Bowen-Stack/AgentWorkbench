"""落盘/展示前脱敏（SEC-13）：键名命中 + 秘密值掩码 + 长文本截断.

分层要求：security 不能反向依赖 core，因此这里是通用 dict/list/str 处理器；
core/approval 的审批载荷脱敏复用 redact_payload（行为与原本地 _redact 一致），
轨迹等存储载荷用 redact_event_payload（额外按出网检测模式掩码秘密值）。
"""

from __future__ import annotations

import re
from typing import Any

from agent_workbench.security.egress import mask_secrets

_SECRET_KEY_RE = re.compile(r"key|token|secret|password|credential", re.IGNORECASE)
# 落盘口径用词边界匹配，避免误掩 tokens_used / tool_call_id 等非秘密键
_STORAGE_SECRET_KEY_RE = re.compile(
    r"(?:^|_)(?:api_key|key|token|secret|password|credential)(?:$|_)", re.IGNORECASE
)
_MAX_ARG_CHARS = 4000
_REDACTED = "***redacted***"


def _truncate(value: str) -> str:
    if len(value) > _MAX_ARG_CHARS:
        return value[:_MAX_ARG_CHARS] + f"…[truncated, total {len(value)} chars]"
    return value


def redact_payload(value: Any) -> Any:
    """键名命中即整体掩码；长字符串截断（审批载荷口径，保持既有行为）."""
    if isinstance(value, dict):
        return {
            k: _REDACTED if _SECRET_KEY_RE.search(str(k)) else redact_payload(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    if isinstance(value, str):
        return _truncate(value)
    return value


def redact_event_payload(value: Any) -> Any:
    """存储口径：键名掩码 + 字符串值中的秘密材料掩码 + 截断."""
    if isinstance(value, dict):
        return {
            k: _REDACTED if _SECRET_KEY_RE.search(str(k)) else redact_event_payload(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_event_payload(item) for item in value]
    if isinstance(value, str):
        return _truncate(mask_secrets(value))
    return value


def redact_storage_payload(value: Any) -> Any:
    """落盘口径：键名掩码 + 秘密材料掩码，**不截断**（报告/最终输出需完整持久化）."""
    if isinstance(value, dict):
        return {
            k: _REDACTED if _STORAGE_SECRET_KEY_RE.search(str(k)) else redact_storage_payload(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_storage_payload(item) for item in value]
    if isinstance(value, str):
        return mask_secrets(value)
    return value
