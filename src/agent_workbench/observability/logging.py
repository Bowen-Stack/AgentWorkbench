"""structlog 配置：事件落盘即日志，绑定 task_id / type / seq.

所有结构化日志统一经过敏感字段过滤（与 security/redact.py 共用
observability/redaction.py 的规则）：凭据键名整体掩码、字符串值中的密钥形态
掩码；异常只保留类型与脱敏后的摘要，不写完整堆栈（避免请求体/凭据随堆栈落盘）。
标准库 logging（uvicorn 等第三方日志）同样挂载等价过滤器。
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

from agent_workbench.observability.redaction import (
    REDACTED,
    is_secret_key,
    mask_secrets,
    mask_sensitive_data,
    summarize_exception,
)

_LEVEL_KEY = "level"
_MIN_EXC_INFO_LEN = 2
_SAFE_STRING_KEYS = frozenset({"event", "level", "timestamp", "logger", "exception"})


def _sanitize_exception_value(exc_info: Any) -> str:
    if isinstance(exc_info, BaseException):
        return summarize_exception(type(exc_info), exc_info)
    if isinstance(exc_info, tuple) and len(exc_info) >= _MIN_EXC_INFO_LEN:
        return summarize_exception(exc_info[0], exc_info[1])
    if exc_info is True or exc_info is None:
        exc_type, exc, _tb = sys.exc_info()
        return summarize_exception(exc_type, exc)
    return "UnknownError"


def redact_sensitive_processor(
    logger: Any, method_name: str, event_dict: MutableMapping[str, Any]
) -> Mapping[str, Any]:
    """structlog 处理器：统一脱敏字段值，并把异常收敛为类型 + 脱敏摘要."""
    exc_info = event_dict.pop("exc_info", None)
    if exc_info is None and method_name == "exception":
        exc_info = True
    if exc_info:
        event_dict["exception"] = _sanitize_exception_value(exc_info)
    for key in ("stack", "traceback"):
        if key in event_dict:
            event_dict[key] = mask_secrets(str(event_dict[key]))
    sanitized: dict[str, Any] = {}
    for key, value in event_dict.items():
        if key in _SAFE_STRING_KEYS:
            sanitized[key] = mask_secrets(value) if isinstance(value, str) else value
        elif key == _LEVEL_KEY:
            sanitized[key] = value
        elif is_secret_key(key):
            sanitized[key] = REDACTED
        else:
            sanitized[key] = mask_sensitive_data(value)
    return sanitized


class SensitiveDataFilter(logging.Filter):
    """标准库 logging 过滤器：消息与异常摘要统一脱敏."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info:
            exc_type, exc, _tb = record.exc_info
            record.exc_text = summarize_exception(exc_type, exc)
            record.exc_info = None
        if isinstance(record.msg, dict):
            record.msg = mask_sensitive_data(record.msg)
        else:
            try:
                message = record.getMessage()
            except Exception:  # noqa: BLE001 -- 日志格式化失败不能阻塞业务日志
                message = str(record.msg)
            record.msg = mask_secrets(message)
        record.args = ()
        return True


def _attach_stdlib_filter() -> None:
    handler = logging.StreamHandler()
    # logging.basicConfig 在已有 handler 时不会重建；这里只做显式兜底：
    # 保证 root 至少有一个 handler 且带过滤器。
    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(handler)
    for existing in root.handlers:
        if not any(isinstance(f, SensitiveDataFilter) for f in existing.filters):
            existing.addFilter(SensitiveDataFilter())


def configure_logging(level: str = "INFO") -> None:
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=numeric, format="%(message)s")
    root = logging.getLogger()
    root.setLevel(numeric)
    _attach_stdlib_filter()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            # 异常只保留类型 + 脱敏摘要；所有字段统一经过敏感值过滤。
            redact_sensitive_processor,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
