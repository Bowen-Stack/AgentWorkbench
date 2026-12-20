"""敏感字段与凭据掩码的统一实现（日志 / 存储 / 出网检测共用）.

放在 observability 层（低于 security），使结构化日志处理器无需反向依赖
security/redact.py，同时 security/egress.py 复用同一套规则，避免多处规则漂移。

规则口径：
- 键名忽略分隔符/大小写/驼峰差异（api_key / x-api-key / apiKey 等）；
- 文本中的高置信度凭据：sk-*（含带连字符的 sk-proj-* 等）、Bearer、AWS AKIA、
  GitHub token、Stripe 风格密钥、password=/token= 键值对、URL 查询参数里的凭据；
- 高熵 base64（单行或按行折行，>1KB 且字符集密度与熵达标）；
- 不把普通 64 位十六进制摘要（sha256/commit）当作密钥，避免误伤报告与任务目标。
"""

from __future__ import annotations

import itertools
import json
import math
import re
from collections import Counter
from collections.abc import Iterator
from typing import Any

REDACTED = "***redacted***"

_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{1024,}={0,2}")
# 按行折行的 base64 / hex：逐行匹配（避免长单行文本上的正则回溯）
_B64_LINE = re.compile(r"[A-Za-z0-9+/=]{16,}")
_HEX_LINE = re.compile(r"[0-9a-fA-F]{16,}")
# 引号内的 hex 是代码字面量（digest = "…" / JSON 字符串值），不是裸外泄数据
_BARE_HEX = re.compile(r"(?<![\"'\w])[0-9a-fA-F]{64,}(?![\"'\w])")

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # 带连字符的密钥：sk-proj-… / sk-live-… / sk-ant-…
    ("openai-style key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]{16,}")),
    ("stripe-style key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}")),
]
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")
_GITHUB_TOKEN = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")
_KEY_VALUE_SECRET = re.compile(
    r"\b(passwd|password|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key"
    r"|credential|token)\s*[=:]\s*(\S+)",
    re.IGNORECASE,
)
# URL 查询参数中的凭据（?token=… / &api_key=… / ?signature=… 等）
_URL_CREDENTIAL_PARAM_PATTERN = (
    r"access[_-]?token|refresh[_-]?token|id[_-]?token|token|auth(?:orization)?"
    r"|api[_-]?key|apikey|secret|client[_-]?secret|password|passwd|pwd"
    r"|signature|sig|credential|credentials|session(?:id)?|jwt"
)
_URL_CREDENTIAL = re.compile(
    rf"(?i)(?P<prefix>[?&](?:{_URL_CREDENTIAL_PARAM_PATTERN})=)(?P<value>[^&#\s\"'<>]{{6,}})"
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
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")

_MIN_B64_UNIQUE_CHARS = 32
_MIN_B64_ENTROPY = 4.5
_MIN_B64_NONALPHA_RATIO = 0.10
_MIN_HEX_UNIQUE_CHARS = 8
_MIN_WRAPPED_B64_LEN = 1024
_MIN_WRAPPED_HEX_LEN = 64
_MIN_WRAPPED_LINES = 2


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


def _collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _iter_wrapped_runs(text: str, line_pattern: re.Pattern[str]) -> Iterator[tuple[int, int, str]]:
    """逐行扫描连续编码行，产出 (start, end, 拼接后文本)；至少 2 行."""
    offset = 0
    run_start: int | None = None
    run_end = 0
    parts: list[str] = []
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        if line_pattern.fullmatch(line):
            if run_start is None:
                run_start = offset
                parts = []
            parts.append(line)
            run_end = offset + len(raw_line)
        else:
            if run_start is not None and len(parts) >= _MIN_WRAPPED_LINES:
                yield run_start, run_end, "".join(parts)
            run_start = None
            parts = []
        offset += len(raw_line)
    if run_start is not None and len(parts) >= _MIN_WRAPPED_LINES:
        yield run_start, run_end, "".join(parts)


def find_large_base64(text: str) -> bool:
    """单行或按行折行的 >1KB 高熵 base64 检测."""
    if any(_is_base64_blob(m.group(0)) for m in _BASE64_RUN.finditer(text)):
        return True
    for _start, _end, joined in _iter_wrapped_runs(text, _B64_LINE):
        if len(joined) >= _MIN_WRAPPED_B64_LEN and _is_base64_blob(joined):
            return True
    return False


def find_long_hex(text: str) -> bool:
    """裸长 hex 或按行折行的长 hex（字符多样）检测."""
    if any(_is_hex_secret(m.group(0)) for m in _BARE_HEX.finditer(text)):
        return True
    for _start, _end, joined in _iter_wrapped_runs(text, _HEX_LINE):
        if len(joined) >= _MIN_WRAPPED_HEX_LEN and _is_hex_secret(joined):
            return True
    return False


def find_secret_pattern(text: str) -> str | None:
    """返回命中的高置信度凭据类别；未命中返回 None."""
    for label, pattern in _PATTERNS:
        if pattern.search(text):
            return label
    if _URL_CREDENTIAL.search(text):
        return "credential in URL parameter"
    return None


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
        lambda m: REDACTED if _is_base64_blob(m.group(0)) else m.group(0), text
    )

    spans = [
        (start, end)
        for start, end, joined in _iter_wrapped_runs(masked, _B64_LINE)
        if len(joined) >= _MIN_WRAPPED_B64_LEN and _is_base64_blob(joined)
    ]
    for start, end in reversed(spans):
        masked = masked[:start] + REDACTED + masked[end:]
    for _label, pattern in _PATTERNS:
        masked = pattern.sub(REDACTED, masked)
    # 短密钥检测（egress_check 不覆盖，仅落盘脱敏使用）
    masked = _AWS_KEY.sub(REDACTED, masked)
    masked = _GITHUB_TOKEN.sub(REDACTED, masked)
    # URL 查询参数中的凭据：保留参数名，掩码值
    masked = _URL_CREDENTIAL.sub(lambda m: f"{m.group('prefix')}{REDACTED}", masked)
    # 键值对形式的秘密：掩码「键」与「值」整体，避免短密码明文落盘
    return _KEY_VALUE_SECRET.sub(r"\1=***redacted***", masked)


def _redact_json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: REDACTED if is_secret_key(key) else _redact_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_json_value(item) for item in value]
    if isinstance(value, str):
        return mask_secrets(value)
    return value


def mask_secrets(text: str) -> str:
    """存储/展示脱敏：只掩码高置信度凭据，不误伤哈希摘要/提交地址.

    与 `egress_check`（出口拦截）不同，本函数用于**落盘与展示前的最后一道掩码**。
    规则：
    - JSON 形式的文本先解析，再按键名（忽略分隔符/大小写）与值递归处理；
    - 文本形式掩码高置信度模式：高熵 base64（含按行折行）、sk-*（含带连字符）、
      Bearer、AWS AKIA、GitHub ghp_、Stripe 风格密钥、URL 凭据参数、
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


def scrub_persisted_text(text: str) -> str:
    """Free text is always passed through here before it is written to disk.

    A thin, intent-revealing alias of `mask_secrets` for call sites that persist
    model-generated text (reports, artifacts): what reaches the file never holds
    credential-shaped strings.
    """
    return mask_secrets(text)


def mask_sensitive_data(value: Any) -> Any:
    """递归脱敏任意 JSON 友好结构（日志字段 / 事件载荷等）."""
    if isinstance(value, dict):
        return {
            key: REDACTED if is_secret_key(key) else mask_sensitive_data(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [mask_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return [mask_sensitive_data(item) for item in value]
    if isinstance(value, str):
        return mask_secrets(value)
    return value


def summarize_exception(exc_type: type[BaseException] | None, exc: BaseException | None) -> str:
    """异常摘要：只保留类型与脱敏后的消息（不含堆栈）."""
    if exc_type is None and exc is None:
        return "UnknownError"
    if exc_type is None and exc is not None:
        exc_type = type(exc)
    name = exc_type.__name__ if exc_type is not None else "UnknownError"
    message = mask_secrets(str(exc)) if exc is not None else ""
    return f"{name}: {message}" if message else name
