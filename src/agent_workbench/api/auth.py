"""用户认证与授权：会话 / API key 解析、路由依赖与认证接口.

默认（AW_AUTH_ENABLED=false）不启用用户体系：依赖返回合成的单用户主体
（归属 default，管理员），接口行为与旧版单用户模式完全一致。
开启后：
- 除登录/注册/配置查询外，所有 /api/* 与 /metrics 都需要有效会话令牌
  （Authorization: Bearer）或（配置了 AW_API_KEY 时）绑定的 API key；
- 会话令牌只保存 SHA-256 摘要，过期/登出/停用后立即失效；
- 管理员可列出/创建/停用/启用/调整用户。
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from agent_workbench.config import Settings
from agent_workbench.core.models import DEFAULT_OWNER_ID, UserPublic
from agent_workbench.memory.users import DuplicateUserError, UserRecord, UserStore
from agent_workbench.security.passwords import (
    dummy_password_hash,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)

_PUBLIC_PATHS = frozenset({"/api/v1/auth/config", "/api/v1/auth/login", "/api/v1/auth/register"})
_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PASSWORD_MAX = 128


@dataclass(frozen=True)
class Principal:
    """当前请求的认证主体（所有业务接口都绑定到明确用户，不存在匿名访问）."""

    user_id: str
    username: str
    is_admin: bool
    via: Literal["single_user", "session", "api_key"]
    operator: str
    session_token_hash: str | None = None


def single_user_principal(settings: Settings) -> Principal:
    """未开启用户体系时的合成主体：归属默认用户，拥有全部本地权限."""
    return Principal(
        user_id=DEFAULT_OWNER_ID,
        username="local-user",
        is_admin=True,
        via="single_user",
        operator="api-key" if settings.api_key is not None else "local-user",
    )


def _scope_header(scope: Any, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return None


async def _api_key_principal(settings: Settings, user_store: UserStore) -> Principal | None:
    username = settings.auth_api_key_user.strip().lower()
    user = await user_store.get_by_identifier(username)
    if user is None or not user.is_active:
        return None
    return Principal(
        user_id=user.id,
        username=user.username,
        is_admin=user.is_admin,
        via="api_key",
        operator="api-key",
    )


async def _session_principal(user_store: UserStore, token: str) -> Principal | None:
    token_hash = hash_session_token(token)
    found = await user_store.get_session(token_hash)
    if found is None:
        return None
    user, _session = found
    return Principal(
        user_id=user.id,
        username=user.username,
        is_admin=user.is_admin,
        via="session",
        operator=user.username,
        session_token_hash=token_hash,
    )


async def resolve_principal(
    settings: Settings, user_store: UserStore, scope: Any
) -> Principal | None:
    """从请求头解析认证主体：API key（常量时间比较）或会话令牌."""
    api_key = _scope_header(scope, b"x-api-key")
    authorization = _scope_header(scope, b"authorization") or ""
    bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else None
    expected = settings.api_key.get_secret_value() if settings.api_key is not None else None
    if expected is not None:
        if api_key is not None and secrets.compare_digest(api_key, expected):
            return await _api_key_principal(settings, user_store)
        if bearer is not None and secrets.compare_digest(bearer, expected):
            return await _api_key_principal(settings, user_store)
    if bearer:
        return await _session_principal(user_store, bearer)
    return None


class AuthMiddleware:
    """纯 ASGI 认证中间件：在限流中间件之前解析主体并写入 scope state."""

    def __init__(
        self,
        app: Any,
        *,
        settings: Settings,
        user_store: UserStore,
    ) -> None:
        self._app = app
        self._settings = settings
        self._user_store = user_store

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        guarded = path.startswith("/api/") or path == "/metrics"
        if not guarded or path in _PUBLIC_PATHS:
            await self._app(scope, receive, send)
            return
        principal = await resolve_principal(self._settings, self._user_store, scope)
        if principal is None:
            await _send_401(send)
            return
        state = scope.setdefault("state", {})
        state["principal"] = principal
        state["rate_limit_key"] = f"user:{principal.user_id}"
        await self._app(scope, receive, send)


async def _send_401(send: Any) -> None:
    body = json.dumps({"detail": "authentication required"}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def get_principal(request: Request) -> Principal:
    """路由依赖：返回当前请求主体（未开启用户体系时为本地默认主体）."""
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return single_user_principal(settings)
    principal = request.scope.get("state", {}).get("principal")
    if not isinstance(principal, Principal):
        raise HTTPException(status_code=401, detail="authentication required")
    return principal


def require_admin(
    principal: Annotated[Principal, Depends(get_principal)],
) -> Principal:
    if not principal.is_admin:
        raise HTTPException(status_code=403, detail="admin privileges required")
    return principal


# ---- 请求/响应模型 ----


class RegisterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=254)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX)


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX)


class UserCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=254)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX)
    is_admin: bool = False


class UserUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool | None = None
    is_admin: bool | None = None
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX)


class AuthResponse(BaseModel):
    token: str
    expires_at: datetime
    user: UserPublic


class AuthConfigResponse(BaseModel):
    auth_enabled: bool
    registration_open: bool


class AuthStatusResponse(BaseModel):
    status: str


# ---- 校验 ----


def _require_enabled(settings: Settings) -> None:
    if not settings.auth_enabled:
        raise HTTPException(status_code=404, detail="authentication is not enabled")


def _validate_username(value: str) -> str:
    username = value.strip().lower()
    if not _USERNAME_RE.fullmatch(username):
        raise HTTPException(
            status_code=422,
            detail="username must be 3-32 characters of letters, digits, '_', '.', '-'",
        )
    return username


def _validate_email(value: str | None) -> str | None:
    if value is None:
        return None
    email = value.strip().lower()
    if not email:
        return None
    if not _EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=422, detail="invalid email address")
    return email


def _validate_password(value: str, settings: Settings) -> str:
    if len(value) < settings.auth_password_min_length:
        raise HTTPException(
            status_code=422,
            detail=f"password must be at least {settings.auth_password_min_length} characters",
        )
    if len(value) > _PASSWORD_MAX:
        raise HTTPException(status_code=422, detail="password is too long")
    return value


async def _issue_session(
    settings: Settings, user_store: UserStore, user: UserRecord
) -> AuthResponse:
    token = generate_session_token()
    expires_at = UserStore.session_expiry(settings.auth_session_ttl_s)
    await user_store.create_session(hash_session_token(token), user.id, expires_at)
    return AuthResponse(token=token, expires_at=expires_at, user=user.to_public())


# 账号维度登录失败计数（失败才计数、成功清零），防单账号暴力破解。
# 中间件层的 auth IP 限流只作高水位 DoS 防护，真正的暴力破解防护在这里按账号维度做，
# 避免 IP 桶（尤其反代后塌缩）把同来源的正常用户误锁。
_LOGIN_FAILURES: dict[str, tuple[float, int]] = {}
_LOGIN_FAILURE_WINDOW_S = 60.0
_LOGIN_MAX_FAILURES = 5
_LOGIN_FAILURE_BUCKETS_MAX = 10_000


def _login_failure_count(identifier: str, now: float) -> int:
    start, count = _LOGIN_FAILURES.get(identifier, (now, 0))
    if now - start >= _LOGIN_FAILURE_WINDOW_S:
        return 0
    return count


def _record_login_failure(identifier: str, now: float) -> None:
    start, count = _LOGIN_FAILURES.get(identifier, (now, 0))
    if now - start >= _LOGIN_FAILURE_WINDOW_S:
        start, count = now, 0
    _LOGIN_FAILURES[identifier] = (start, count + 1)
    if len(_LOGIN_FAILURES) > _LOGIN_FAILURE_BUCKETS_MAX:
        _LOGIN_FAILURES.clear()


def _reset_login_failures(identifier: str) -> None:
    _LOGIN_FAILURES.pop(identifier, None)


def register_auth_routes(  # noqa: PLR0915 -- 认证/用户管理路由集中注册
    app: FastAPI, settings: Settings, user_store: UserStore
) -> None:
    @app.get("/api/v1/auth/config", response_model=AuthConfigResponse)
    async def auth_config() -> AuthConfigResponse:
        return AuthConfigResponse(
            auth_enabled=settings.auth_enabled,
            registration_open=settings.auth_enabled and settings.auth_allow_registration,
        )

    @app.post("/api/v1/auth/register", response_model=AuthResponse, status_code=201)
    async def register(body: RegisterBody) -> AuthResponse:
        _require_enabled(settings)
        if not settings.auth_allow_registration:
            raise HTTPException(status_code=403, detail="self-registration is disabled")
        username = _validate_username(body.username)
        email = _validate_email(body.email)
        password = _validate_password(body.password, settings)
        password_hash = await asyncio.to_thread(hash_password, password)
        try:
            user = await user_store.create_user(username, password_hash, email=email)
        except DuplicateUserError:
            raise HTTPException(
                status_code=409, detail="username or email already registered"
            ) from None
        return await _issue_session(settings, user_store, user)

    @app.post("/api/v1/auth/login", response_model=AuthResponse)
    async def login(body: LoginBody) -> AuthResponse:
        _require_enabled(settings)
        identifier = body.identifier.strip().lower()
        now = time.monotonic()
        # 账号已锁定（连续失败达阈值）时直接拒绝，不验密。
        if _login_failure_count(identifier, now) >= _LOGIN_MAX_FAILURES:
            raise HTTPException(
                status_code=429, detail="too many failed login attempts, try again later"
            )
        user = await user_store.get_by_identifier(identifier)
        encoded = user.password_hash if user is not None else dummy_password_hash()
        matched = await asyncio.to_thread(verify_password, body.password, encoded)
        if user is None or not matched:
            _record_login_failure(identifier, now)
            raise HTTPException(status_code=401, detail="invalid username or password")
        if not user.is_active:
            raise HTTPException(status_code=403, detail="account is disabled")
        _reset_login_failures(identifier)
        return await _issue_session(settings, user_store, user)

    @app.post("/api/v1/auth/logout", response_model=AuthStatusResponse)
    async def logout(
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> AuthStatusResponse:
        _require_enabled(settings)
        if principal.session_token_hash is not None:
            await user_store.revoke_session(principal.session_token_hash)
        return AuthStatusResponse(status="logged_out")

    @app.get("/api/v1/auth/me", response_model=UserPublic)
    async def me(principal: Annotated[Principal, Depends(get_principal)]) -> UserPublic:
        _require_enabled(settings)
        user = await user_store.get_by_id(principal.user_id)
        if user is None:
            raise HTTPException(status_code=401, detail="authentication required")
        return user.to_public()

    @app.get("/api/v1/admin/users", response_model=list[UserPublic])
    async def list_users(
        _principal: Annotated[Principal, Depends(require_admin)],
    ) -> list[UserPublic]:
        _require_enabled(settings)
        users = await user_store.list_users()
        return [user.to_public() for user in users]

    @app.post("/api/v1/admin/users", response_model=UserPublic, status_code=201)
    async def create_user(
        body: UserCreateBody,
        _principal: Annotated[Principal, Depends(require_admin)],
    ) -> UserPublic:
        _require_enabled(settings)
        username = _validate_username(body.username)
        email = _validate_email(body.email)
        password = _validate_password(body.password, settings)
        password_hash = await asyncio.to_thread(hash_password, password)
        try:
            user = await user_store.create_user(
                username, password_hash, email=email, is_admin=body.is_admin
            )
        except DuplicateUserError:
            raise HTTPException(
                status_code=409, detail="username or email already registered"
            ) from None
        return user.to_public()

    @app.delete("/api/v1/admin/users/{user_id}", status_code=204)
    async def delete_user(
        user_id: str,
        principal: Annotated[Principal, Depends(require_admin)],
    ) -> None:
        # 管理员删除账号（连同会话）。保护：不能删自己、不能删最后一个活跃管理员。
        _require_enabled(settings)
        target = await user_store.get_by_id(user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        if target.id == principal.user_id:
            raise HTTPException(status_code=400, detail="cannot delete yourself")
        if target.is_admin and target.is_active and await user_store.count_active_admins() <= 1:
            raise HTTPException(status_code=400, detail="cannot delete the only active admin")
        deleted = await user_store.delete_user(user_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="user not found")
        # 说明：该用户的任务/自定义 Agent/长期记忆等业务数据按 owner 归属，删除账号后
        # 这些数据不可再访问；正式上线前请评估是否需要在删除前导出或一并清理。

    @app.patch("/api/v1/admin/users/{user_id}", response_model=UserPublic)
    async def update_user(
        user_id: str,
        body: UserUpdateBody,
        principal: Annotated[Principal, Depends(require_admin)],
    ) -> UserPublic:
        _require_enabled(settings)
        target = await user_store.get_by_id(user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        if target.id == principal.user_id:
            if body.is_active is False:
                raise HTTPException(status_code=400, detail="cannot deactivate yourself")
            if body.is_admin is False:
                raise HTTPException(status_code=400, detail="cannot demote yourself")
        removing_admin = body.is_active is False or body.is_admin is False
        if (
            removing_admin
            and target.is_admin
            and target.is_active
            and await user_store.count_active_admins() <= 1
        ):
            raise HTTPException(
                status_code=409, detail="cannot remove the last active administrator"
            )
        password_hash: str | None = None
        if body.password is not None:
            password = _validate_password(body.password, settings)
            password_hash = await asyncio.to_thread(hash_password, password)
        updated = await user_store.update_user(
            user_id,
            is_active=body.is_active,
            is_admin=body.is_admin,
            password_hash=password_hash,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="user not found")
        return updated.to_public()
