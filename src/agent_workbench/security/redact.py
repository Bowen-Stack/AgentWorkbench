"""落盘/展示前脱敏：键名命中 + 秘密值掩码 + 长文本截断.

分层要求：security 不能反向依赖 core，因此这里是通用 dict/list/str 处理器；
core/approval 的审批载荷脱敏复用 redact_payload（行为与原本地 _redact 一致），
轨迹等存储载荷用 redact_event_payload（额外按出网检测模式掩码秘密值）。
"""

from __future__ import annotations

from typing import Any

from agent_workbench.security.egress import is_secret_key, mask_secrets

# 任务目标字段保留原文：用户输入的目标不应做密钥式替换（避免重启前后内容不一致）。
_EXEMPT_KEYS = frozenset({"goal"})
_MAX_ARG_CHARS = 4000
_REDACTED = "***redacted***"


def _is_exempt_key(key: object) -> bool:
    return str(key).lower() in _EXEMPT_KEYS


def _truncate(value: str) -> str:
    if len(value) > _MAX_ARG_CHARS:
        return value[:_MAX_ARG_CHARS] + f"…[truncated, total {len(value)} chars]"
    return value


def redact_payload(value: Any) -> Any:
    """审批载荷口径：键名命中整体掩码 + 字符串值中的秘密材料掩码 + 长字符串截断.

    仅按键名掩码会漏掉藏在普通参数值里的凭据（如 url 里的 token、命令里的
    AWS key），因此字符串值同样过 mask_secrets（与事件落盘同口径）。
    """
    if isinstance(value, dict):
        return {
            k: (
                v
                if _is_exempt_key(k)
                else _REDACTED
                if is_secret_key(k)
                else redact_payload(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    if isinstance(value, str):
        return _truncate(mask_secrets(value))
    return value


def redact_event_payload(value: Any) -> Any:
    """存储口径：键名掩码 + 字符串值中的秘密材料掩码 + 截断."""
    if isinstance(value, dict):
        return {
            k: (
                v
                if _is_exempt_key(k)
                else _REDACTED
                if is_secret_key(k)
                else redact_event_payload(v)
            )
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
            k: (
                v
                if _is_exempt_key(k)
                else _REDACTED
                if is_secret_key(k)
                else redact_storage_payload(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_storage_payload(item) for item in value]
    if isinstance(value, str):
        return mask_secrets(value)
    return value
