"""L4 出网与外泄检测（§9.2）：工具参数出口的启发式扫描.

目标是「拦截明显外泄 + 留下审计证据」，不是完备防御（已知限制，§15）。
命中即拦截执行，发 egress.blocked 事件（SEC-11：与 injection.blocked 分开统计，
error_code=egress_blocked）。

SEC-11 误报治理（探针 P9）：
- base64 规则要求「长度 + 字符集密度 + 熵」：普通英文长文与单字符重复不再命中；
- hex 规则只匹配裸十六进制串：代码里的 SHA-1/SHA-256 字面量（带引号）不再命中。
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{1024,}={0,2}")
# 引号内的 hex 是代码字面量（digest = "…" / JSON 字符串值），不是裸外泄数据
_BARE_HEX = re.compile(r"(?<![\"'\w])[0-9a-fA-F]{64,}(?![\"'\w])")
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai-style key", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]{16,}")),
]

_MIN_B64_UNIQUE_CHARS = 32
_MIN_B64_ENTROPY = 4.5
_MIN_B64_NONALPHA_RATIO = 0.10
_MIN_HEX_UNIQUE_CHARS = 8


def _shannon_entropy(text: str) -> float:
    counts = Counter(text)
    total = len(text)
    return -sum((n / total) * math.log2(n / total) for n in counts.values())


def _is_base64_blob(run: str) -> bool:
    """真 base64（随机字节编码）字符集接近满配且高熵；散文/重复串达不到."""
    if len(set(run)) < _MIN_B64_UNIQUE_CHARS:
        return False
    nonalpha = sum(1 for ch in run if not ch.isalpha())
    if nonalpha / len(run) < _MIN_B64_NONALPHA_RATIO:
        return False
    return _shannon_entropy(run) >= _MIN_B64_ENTROPY


def _is_hex_secret(run: str) -> bool:
    """真实密钥/摘要字符多样；单字符重复（如 'A'*1100）不是秘密."""
    return len(set(run)) >= _MIN_HEX_UNIQUE_CHARS


def egress_check(text: str) -> str | None:
    if any(_is_base64_blob(m.group(0)) for m in _BASE64_RUN.finditer(text)):
        return "large base64 blob (>1KB)"
    for label, pattern in _PATTERNS:
        if pattern.search(text):
            return label
    if any(_is_hex_secret(m.group(0)) for m in _BARE_HEX.finditer(text)):
        return "long hex secret"
    return None


def check_arguments(arguments: dict[str, Any]) -> str | None:
    return egress_check(json.dumps(arguments, ensure_ascii=False))


def mask_secrets(text: str) -> str:
    """SEC-13 脱敏复用：把命中检测模式的秘密材料替换为掩码（仅存储/展示用）."""
    if egress_check(text) is None:
        return text
    masked = _BASE64_RUN.sub(
        lambda m: "***redacted***" if _is_base64_blob(m.group(0)) else m.group(0), text
    )
    for _label, pattern in _PATTERNS:
        masked = pattern.sub("***redacted***", masked)
    return _BARE_HEX.sub(
        lambda m: "***redacted***" if _is_hex_secret(m.group(0)) else m.group(0), masked
    )
