"""L4 出网与外泄检测：工具参数出口的启发式扫描.

目标是「拦截明显外泄 + 留下审计证据」，不是完备防御（已知限制）。
命中即拦截执行，发 egress.blocked 事件（与 injection.blocked 分开统计，
error_code=egress_blocked）。

 误报治理（探针 P9）：
- base64 规则要求「长度 + 字符集密度 + 熵」：普通英文长文与单字符重复不再命中；
- hex 规则只匹配裸十六进制串：代码里的 SHA-1/SHA-256 字面量（带引号）不再命中。
"""

from __future__ import annotations

import itertools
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
# 凭据键名的词干（统一小写、去掉分隔符后比较）：忽略连字符/下划线/大小写与驼峰差异
_SECRET_KEY_WORDS = frozenset(
    {
        "apikey",
        "accesskey",
        "privatekey",
        "secretkey",
        "key",
        "token",
        "secret",
        "password",
        "passwd",
        "pwd",
        "credential",
        "credentials",
    }
)
_REDACTED = "***redacted***"
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")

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


def is_secret_key(key: object) -> bool:
    """判断字段名是否为凭据键：忽略连字符/下划线/大小写与驼峰差异.

    例：api_key / apiKey / x-api-key / API-KEY / accessKey 均命中；
    tokenizer / monkey / keyboard / tokens_used 不命中。
    """
    text = _CAMEL_BOUNDARY.sub(" ", str(key))
    parts = [part.lower() for part in _NON_ALNUM.split(text) if part]
    if not parts:
        return False
    if "".join(parts) in _SECRET_KEY_WORDS:
        return True
    if any(part in _SECRET_KEY_WORDS for part in parts):
        return True
    return any(first + second in _SECRET_KEY_WORDS for first, second in itertools.pairwise(parts))


def _mask_text_secrets(text: str) -> str:
    """文本级高置信度凭据掩码（不处理 JSON 结构）."""
    masked = _BASE64_RUN.sub(
        lambda m: _REDACTED if _is_base64_blob(m.group(0)) else m.group(0), text
    )
    for _label, pattern in _PATTERNS:
        masked = pattern.sub(_REDACTED, masked)
    # 短密钥检测（egress_check 不覆盖，仅落盘脱敏使用）
    masked = _AWS_KEY.sub(_REDACTED, masked)
    masked = _GITHUB_TOKEN.sub(_REDACTED, masked)
    # 键值对形式的秘密：掩码「键」与「值」整体，避免短密码明文落盘
    return _KEY_VALUE_SECRET.sub(r"\1=***redacted***", masked)


def _redact_json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _REDACTED if is_secret_key(key) else _redact_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_json_value(item) for item in value]
    if isinstance(value, str):
        return mask_secrets(value)
    return value


def scrub_persisted_text(text: str) -> str:
    """Free text is always passed through here before it is written to disk.

    A thin, intent-revealing alias of `mask_secrets` for call sites that persist
    model-generated text (reports, artifacts): what reaches the file never holds
    credential-shaped strings.
    """
    return mask_secrets(text)


def mask_secrets(text: str) -> str:
    """存储/展示脱敏：只掩码高置信度凭据，不误伤哈希摘要/提交地址.

    与 `egress_check`（出口拦截）不同，本函数用于**落盘与展示前的最后一道掩码**。
    规则：
    - JSON 形式的文本先解析，再按键名（忽略分隔符/大小写）与值递归处理；
    - 文本形式掩码高置信度模式：高熵 base64、sk-、Bearer、AWS AKIA、GitHub ghp_、
      password=/token= 等键值对；
    - **不**把普通 64 位十六进制摘要或提交地址（裸 hex）当作密钥，避免报告/任务目标
      在重启前后被改写。
    """
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, (dict, list)):
            redacted = _redact_json_value(parsed)
            if "\n" in text:
                return json.dumps(redacted, ensure_ascii=False, indent=2)
            return json.dumps(redacted, ensure_ascii=False)
    return _mask_text_secrets(text)
