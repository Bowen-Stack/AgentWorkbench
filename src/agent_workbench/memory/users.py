"""用户与会话的 SQLite 存储（与任务仓库共用 workbench.db，按 schema 迁移建表）.

- users：用户名/邮箱（均小写规范化存储）、加盐密码哈希、管理员与启用状态；
- sessions：只保存会话令牌的 SHA-256 摘要与过期时间，登出/停用即撤销；
- 迁移生成的 `default` 用户承接单用户模式与历史数据归属，密码哈希为 `!`
  （不可用密码登录），开启用户体系后可经 AW_API_KEY 绑定访问。
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite

from agent_workbench.core.models import DEFAULT_OWNER_ID, UserPublic, new_id, utcnow
from agent_workbench.memory.persistence import apply_migrations

_USER_COLUMNS = "id, username, email, password_hash, is_admin, is_active, created_at, updated_at"
_SESSION_COLUMNS = "token_hash, user_id, created_at, expires_at, revoked_at"


class DuplicateUserError(Exception):
    """用户名或邮箱已被占用."""


class UserRecord:
    """内部用户记录（含密码哈希，绝不直接序列化到响应）."""

    __slots__ = (
        "created_at",
        "email",
        "id",
        "is_active",
        "is_admin",
        "password_hash",
        "updated_at",
        "username",
    )

    def __init__(  # noqa: PLR0913 -- 字段与 users 表一一对应
        self,
        *,
        id: str,
        username: str,
        email: str | None,
        password_hash: str,
        is_admin: bool,
        is_active: bool,
        created_at: datetime,
        updated_at: datetime,
    ) -> None:
        self.id = id
        self.username = username
        self.email = email
        self.password_hash = password_hash
        self.is_admin = is_admin
        self.is_active = is_active
        self.created_at = created_at
        self.updated_at = updated_at

    def to_public(self) -> UserPublic:
        return UserPublic(
            id=self.id,
            username=self.username,
            email=self.email,
            is_admin=self.is_admin,
            is_active=self.is_active,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class SessionRecord:
    __slots__ = ("created_at", "expires_at", "revoked_at", "token_hash", "user_id")

    def __init__(
        self,
        *,
        token_hash: str,
        user_id: str,
        created_at: datetime,
        expires_at: datetime,
        revoked_at: datetime | None,
    ) -> None:
        self.token_hash = token_hash
        self.user_id = user_id
        self.created_at = created_at
        self.expires_at = expires_at
        self.revoked_at = revoked_at


def _user_from_row(row: sqlite3.Row) -> UserRecord:
    return UserRecord(
        id=row[0],
        username=row[1],
        email=row[2],
        password_hash=row[3],
        is_admin=bool(row[4]),
        is_active=bool(row[5]),
        created_at=datetime.fromisoformat(row[6]),
        updated_at=datetime.fromisoformat(row[7]),
    )


def _session_from_row(row: sqlite3.Row) -> SessionRecord:
    return SessionRecord(
        token_hash=row[0],
        user_id=row[1],
        created_at=datetime.fromisoformat(row[2]),
        expires_at=datetime.fromisoformat(row[3]),
        revoked_at=datetime.fromisoformat(row[4]) if row[4] else None,
    )


class UserStore:
    """用户/会话仓库；每次操作独立连接并确保 schema 已迁移."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            # 传 cache_key 让首次迁移后跳过重复 PRAGMA/建表/commit
            await apply_migrations(db, cache_key=str(self._db_path))
            yield db

    async def ensure_ready(self) -> None:
        """显式触发一次迁移（启动时调用，确保 users/sessions 表存在）."""
        async with self._connect():
            return

    async def aclose(self) -> None:
        """无长连接缓存，保留关闭钩子接口（容器关停时调用）."""
        return

    # ---- 用户 ----

    async def create_user(
        self,
        username: str,
        password_hash: str,
        *,
        email: str | None = None,
        is_admin: bool = False,
        user_id: str | None = None,
    ) -> UserRecord:
        now = utcnow()
        uid = user_id or new_id()
        try:
            async with self._connect() as db:
                await db.execute(
                    "INSERT INTO users (id, username, email, password_hash, is_admin, "
                    "is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                    (
                        uid,
                        username,
                        email,
                        password_hash,
                        int(is_admin),
                        now.isoformat(),
                        now.isoformat(),
                    ),
                )
                await db.commit()
        except sqlite3.IntegrityError as exc:
            raise DuplicateUserError("username or email already registered") from exc
        return UserRecord(
            id=uid,
            username=username,
            email=email,
            password_hash=password_hash,
            is_admin=is_admin,
            is_active=True,
            created_at=now,
            updated_at=now,
        )

    async def get_by_id(self, user_id: str) -> UserRecord | None:
        async with self._connect() as db:
            cursor = await db.execute(
                f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?",  # noqa: S608
                (user_id,),
            )
            row = await cursor.fetchone()
        return _user_from_row(row) if row is not None else None

    async def get_by_identifier(self, identifier: str) -> UserRecord | None:
        """按用户名或邮箱查找（调用方应传入小写规范化后的值）."""
        async with self._connect() as db:
            cursor = await db.execute(
                f"SELECT {_USER_COLUMNS} FROM users "  # noqa: S608
                "WHERE username = ? OR (email IS NOT NULL AND email = ?)",
                (identifier, identifier),
            )
            row = await cursor.fetchone()
        return _user_from_row(row) if row is not None else None

    async def list_users(self) -> list[UserRecord]:
        async with self._connect() as db:
            cursor = await db.execute(
                f"SELECT {_USER_COLUMNS} FROM users ORDER BY created_at, id"  # noqa: S608
            )
            rows = await cursor.fetchall()
        return [_user_from_row(row) for row in rows]

    async def count_active_admins(self) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM users WHERE is_admin = 1 AND is_active = 1"
            )
            row = await cursor.fetchone()
        return int(row[0]) if row is not None else 0

    async def update_user(
        self,
        user_id: str,
        *,
        is_active: bool | None = None,
        is_admin: bool | None = None,
        password_hash: str | None = None,
    ) -> UserRecord | None:
        updates: list[str] = []
        params: list[object] = []
        if is_active is not None:
            updates.append("is_active = ?")
            params.append(int(is_active))
        if is_admin is not None:
            updates.append("is_admin = ?")
            params.append(int(is_admin))
        if password_hash is not None:
            updates.append("password_hash = ?")
            params.append(password_hash)
        if not updates:
            return await self.get_by_id(user_id)
        updates.append("updated_at = ?")
        params.append(utcnow().isoformat())
        params.append(user_id)
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id = ?",  # noqa: S608
                params,
            )
            await db.commit()
            if cursor.rowcount == 0:
                return None
        # 改密（password_hash 非空）与停用（is_active=False）都必须吊销该用户
        # 的全部会话——否则旧会话在 TTL 内仍可用，改密/停用形同虚设。
        if is_active is False or password_hash is not None:
            await self.revoke_sessions_for_user(user_id)
        return await self.get_by_id(user_id)

    async def bootstrap_admin(self, username: str, password_hash: str) -> UserRecord:
        """启动时确保初始管理员存在；已存在同名用户时只确保管理员身份，不改密码."""
        existing = await self.get_by_identifier(username)
        if existing is not None:
            if not existing.is_admin:
                updated = await self.update_user(existing.id, is_admin=True)
                return updated or existing
            return existing
        return await self.create_user(username, password_hash, is_admin=True)

    # ---- 会话 ----

    async def create_session(
        self, token_hash: str, user_id: str, expires_at: datetime
    ) -> SessionRecord:
        now = utcnow()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at, revoked_at) "
                "VALUES (?, ?, ?, ?, NULL)",
                (token_hash, user_id, now.isoformat(), expires_at.isoformat()),
            )
            await db.commit()
        return SessionRecord(
            token_hash=token_hash,
            user_id=user_id,
            created_at=now,
            expires_at=expires_at,
            revoked_at=None,
        )

    async def get_session(self, token_hash: str) -> tuple[UserRecord, SessionRecord] | None:
        """返回仍有效的会话与对应用户（未撤销、未过期、用户启用中）."""
        async with self._connect() as db:
            cursor = await db.execute(
                (
                    "SELECT u.id, u.username, u.email, u.password_hash, u.is_admin, "
                    "u.is_active, u.created_at, u.updated_at, "
                    "s.token_hash, s.user_id, s.created_at, s.expires_at, s.revoked_at "
                    "FROM sessions s JOIN users u ON u.id = s.user_id "
                    "WHERE s.token_hash = ?"
                ),
                (token_hash,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        user = UserRecord(
            id=row[0],
            username=row[1],
            email=row[2],
            password_hash=row[3],
            is_admin=bool(row[4]),
            is_active=bool(row[5]),
            created_at=datetime.fromisoformat(row[6]),
            updated_at=datetime.fromisoformat(row[7]),
        )
        session = SessionRecord(
            token_hash=row[8],
            user_id=row[9],
            created_at=datetime.fromisoformat(row[10]),
            expires_at=datetime.fromisoformat(row[11]),
            revoked_at=datetime.fromisoformat(row[12]) if row[12] else None,
        )
        if session.revoked_at is not None or session.expires_at <= utcnow():
            return None
        if not user.is_active:
            return None
        return user, session

    async def revoke_session(self, token_hash: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (utcnow().isoformat(), token_hash),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def revoke_sessions_for_user(self, user_id: str) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (utcnow().isoformat(), user_id),
            )
            await db.commit()
            return cursor.rowcount

    async def delete_user(self, user_id: str) -> bool:
        """删除用户及其全部会话。返回是否真的删除了用户行。"""
        async with self._connect() as db:
            await db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            cursor = await db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            await db.commit()
            return cursor.rowcount == 1

    async def delete_expired_sessions(self) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM sessions WHERE expires_at <= ? OR revoked_at IS NOT NULL",
                (utcnow().isoformat(),),
            )
            await db.commit()
            return cursor.rowcount

    @staticmethod
    def session_expiry(ttl_s: int) -> datetime:
        return utcnow() + timedelta(seconds=ttl_s)


DEFAULT_USERNAME = DEFAULT_OWNER_ID
