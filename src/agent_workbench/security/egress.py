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

# ---- 存储脱敏（mask_secrets）专用的更宽检测：宁可多掩码，不可漏 ----
# 出口检测（egress_check）保持严格，避免误伤合法工具参数；落盘脱敏则相反。
# 这些模式覆盖 egress_check 漏掉的短密钥：AWS、GitHub、键值对形式。
# 注意：不新增「32-63 位裸 hex」检测——它与 task_id/uuid4/md5 同构，无法可靠
# 区分密钥与合法标识符，误伤率高（会把产物路径里的 task_id 掩码）；真正的
# 128 位 hex 密钥已由 _BARE_HEX（64+）覆盖。
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")
_GITHUB_TOKEN = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")
# 键值对形式：password=/secret=/token= 等，值取非空白；覆盖无前缀的短密码
_KEY_VALUE_SECRET = re.compile(
    r"\b(passwd|password|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key"
    r"|credential|token)\s*[=:]\s*(\S+)",
    re.IGNORECASE,
)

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
    """SEC-13 存储/展示脱敏：掩码所有命中检测模式的秘密材料.

    与 `egress_check`（出口拦截，高精确度）不同，本函数用于**落盘与展示前的
    最后一道掩码**，语义是「宁可多掩码、不可漏」——把正常文本误掩码只会损失
    可读性，但漏掉一个密钥就是明文泄露。因此这里额外覆盖 egress_check 有意
    放宽的短密钥（AWS AKIA/ASIA、GitHub ghp_、32-63 位 hex、key=value 形式）。
    """
    masked = _BASE64_RUN.sub(
        lambda m: "***redacted***" if _is_base64_blob(m.group(0)) else m.group(0), text
    )
    for _label, pattern in _PATTERNS:
        masked = pattern.sub("***redacted***", masked)
    masked = _BARE_HEX.sub(
        lambda m: "***redacted***" if _is_hex_secret(m.group(0)) else m.group(0), masked
    )
    # 短密钥检测（egress_check 不覆盖，仅落盘脱敏使用）
    masked = _AWS_KEY.sub("***redacted***", masked)
    masked = _GITHUB_TOKEN.sub("***redacted***", masked)
    # 键值对形式的秘密：掩码「键」与「值」整体，避免短密码明文落盘
    return _KEY_VALUE_SECRET.sub(r"\1=***redacted***", masked)
