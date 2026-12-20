"""密码慢哈希与会话令牌工具（仅标准库，不引入新依赖）.

- 密码：`hashlib.scrypt` + 每密码独立随机盐，输出自描述格式
  ``scrypt$n$r$p$salt_b64$hash_b64``；校验用常量时间比较。
- 会话令牌：`secrets.token_urlsafe` 生成不透明随机串；数据库只保存
  SHA-256 摘要，不落库明文令牌。
- 全程不记录明文密码/令牌。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from functools import lru_cache

_ALGO = "scrypt"
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32
_SALT_BYTES = 16
_TOKEN_BYTES = 32
_MIN_SCRYPT_N = 2


def _b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def _derive(  # noqa: PLR0913 -- scrypt 参数透传
    password: str, salt: bytes, *, n: int, r: int, p: int, dklen: int
) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen)


def hash_password(password: str) -> str:
    """生成加盐慢哈希（格式：scrypt$n$r$p$salt$hash）."""
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _derive(password, salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN)
    return f"{_ALGO}${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """校验密码是否匹配已存储的哈希；格式异常/空哈希一律返回 False."""
    try:
        algo, n_raw, r_raw, p_raw, salt_raw, hash_raw = encoded.split("$")
        if algo != _ALGO:
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        if n < _MIN_SCRYPT_N or r < 1 or p < 1:
            return False
        salt = _b64decode(salt_raw)
        expected = _b64decode(hash_raw)
        if not salt or not expected:
            return False
        actual = _derive(password, salt, n=n, r=r, p=p, dklen=len(expected))
    except (ValueError, TypeError, UnicodeEncodeError):
        return False
    return hmac.compare_digest(actual, expected)


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    """用于「用户不存在」路径的等时校验，避免按响应时间枚举用户名."""
    return hash_password("agent-workbench-dummy-password")


def generate_session_token() -> str:
    """生成不透明会话令牌（仅返回给客户端一次）."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """会话令牌的单向摘要（数据库只存该摘要）."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
