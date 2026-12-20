"""L4 出网与外泄检测：工具参数出口的启发式扫描.

目标是「拦截明显外泄 + 留下审计证据」，不是完备防御（已知限制）。
命中即拦截执行，发 egress.blocked 事件（与 injection.blocked 分开统计，
error_code=egress_blocked）。

 误报治理（探针 P9）：
- base64 规则要求「长度 + 字符集密度 + 熵」：普通英文长文与单字符重复不再命中；
  按行折行的 base64 也按累计长度与熵判定；
- hex 规则只匹配裸十六进制串：代码里的 SHA-1/SHA-256 字面量（带引号）不再命中；
  按行折行的长 hex 同样要求字符多样性；
- 新增覆盖带连字符的密钥（sk-proj-… 等）、Stripe 风格密钥、URL 查询参数里的
  凭据（?token= / &api_key= …）。规则仍是启发式，存在误报与漏报。

公共的密钥键名判断与落盘掩码实现位于 `observability/redaction.py`，本模块
重新导出 `is_secret_key` / `mask_secrets` 以保持既有导入路径不变。
"""

from __future__ import annotations

import json
from typing import Any

from agent_workbench.observability.redaction import (
    find_large_base64,
    find_long_hex,
    find_secret_pattern,
    is_secret_key,
    mask_secrets,
    scrub_persisted_text,
)

__all__ = [
    "check_arguments",
    "egress_check",
    "is_secret_key",
    "mask_secrets",
    "scrub_persisted_text",
]


def egress_check(text: str) -> str | None:
    if find_large_base64(text):
        return "large base64 blob (>1KB)"
    label = find_secret_pattern(text)
    if label is not None:
        return label
    if find_long_hex(text):
        return "long hex secret"
    return None


def check_arguments(arguments: dict[str, Any]) -> str | None:
    return egress_check(json.dumps(arguments, ensure_ascii=False))
