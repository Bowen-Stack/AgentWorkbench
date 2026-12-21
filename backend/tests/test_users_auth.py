"""用户体系与数据隔离回归：注册/登录/会话、归属校验、管理员、迁移、向后兼容."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest
from pydantic import SecretStr

from agent_workbench.agents.custom import memory_store_for
from agent_workbench.api.agent_service import _DryRunSession
from agent_workbench.api.main import create_app
from agent_workbench.api.service import TaskNotFound, TaskService
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate, _PendingApproval
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import (
    DEFAULT_OWNER_ID,
    TERMINAL_TASK_STATUSES,
    ApprovalRequest,
    Task,
    TaskStatus,
    ToolCall,
)
from agent_workbench.core.state import State
from agent_workbench.memory.longterm import LongTermMemory, MemoryItem
from agent_workbench.memory.persistence import (
    MIGRATIONS,
    _migration_statements,
    apply_migrations,
)
from agent_workbench.security.passwords import (
    dummy_password_hash,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)
from tests.helpers import wait_until

ATS = "2026-12-20T10:00:00Z"
ADMIN_PASSWORD = "admin-pass-123"
_DEFAULT_PASSWORD = "password-123"


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "artifacts_dir": tmp_path,
        "checkpoint_db": tmp_path / "ck.db",
        "llm_api_key": None,
        "auth_enabled": True,
        "auth_allow_registration": True,
        "auth_rate_limit_per_minute": 1000,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(
    client: httpx.AsyncClient,
    username: str,
    password: str = _DEFAULT_PASSWORD,
    email: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"username": username, "password": password}
    if email is not None:
        body["email"] = email
    response = await client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _login(
    client: httpx.AsyncClient, identifier: str, password: str = _DEFAULT_PASSWORD
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/login", json={"identifier": identifier, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _agent_content(name: str = "隔离助手") -> dict[str, Any]:
    return {
        "name": name,
        "description": "测试用",
        "icon": "bot",
        "category": "general",
        "spec": {
            "system_prompt": "你是一个简洁的自定义助手。",
            "model": {"provider": "deployment", "model": "", "temperature": 0.2},
            "tools": [],
            "memory": {"enabled": False, "namespace": "default"},
            "max_steps": 4,
            "token_budget": 5000,
        },
    }


# ---- 密码哈希 / 会话令牌（security 模块） ----


def test_password_hash_is_salted_slow_and_verifiable() -> None:
    encoded = hash_password("correct horse battery")
    assert encoded.startswith("scrypt$")
    assert "correct horse battery" not in encoded
    assert verify_password("correct horse battery", encoded) is True
    assert verify_password("wrong password", encoded) is False
    assert hash_password("correct horse battery") != encoded  # 随机盐
    assert verify_password("anything", "!") is False


@pytest.mark.parametrize(
    "malformed",
    [
        "bcrypt$16384$8$1$c2FsdA==$aGFzaA==",
        "scrypt$notanint$8$1$c2FsdA==$aGFzaA==",
        "scrypt$1$8$1$c2FsdA==$aGFzaA==",
        "scrypt$16384$0$1$c2FsdA==$aGFzaA==",
        "scrypt$16384$8$1$!!!notbase64!!!$aGFzaA==",
        "scrypt$16384$8$1$$",
        "only-one-part",
    ],
)
def test_verify_password_rejects_malformed_hashes(malformed: str) -> None:
    assert verify_password("x", malformed) is False


def test_session_tokens_are_random_and_hashed() -> None:
    first = generate_session_token()
    second = generate_session_token()
    assert first != second
    digest = hash_session_token(first)
    assert len(digest) == 64
    assert first not in digest
    assert dummy_password_hash().startswith("scrypt$")
    assert verify_password("not-the-dummy", dummy_password_hash()) is False


# ---- 配置校验 ----


def test_auth_config_validation(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must be set together"):
        _settings(tmp_path, auth_admin_username="admin")
    with pytest.raises(ValueError, match="must be set together"):
        _settings(tmp_path, auth_admin_password=SecretStr(ADMIN_PASSWORD))
    with pytest.raises(ValueError, match="at least"):
        _settings(tmp_path, auth_admin_username="admin", auth_admin_password=SecretStr("short"))
    with pytest.raises(ValueError, match="AW_AUTH_API_KEY_USER"):
        _settings(tmp_path, auth_api_key_user="  ")
    # 开启用户体系后，对外绑定允许不配 AW_API_KEY（由登录会话保护）
    exposed = _settings(tmp_path, api_host="0.0.0.0", allow_mock=True)
    assert exposed.auth_enabled is True
    with pytest.raises(ValueError, match="AW_API_KEY must be set"):
        _settings(tmp_path, api_host="0.0.0.0", allow_mock=True, auth_enabled=False)


# ---- 默认关闭：行为与旧版一致 ----


async def test_auth_disabled_keeps_single_user_behavior(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, auth_enabled=False))
    async with app.router.lifespan_context(app), _client(app) as client:
        config = await client.get("/api/v1/auth/config")
        assert config.status_code == 200
        assert config.json() == {"auth_enabled": False, "registration_open": False}
        assert (await client.post("/api/v1/auth/login", json={})).status_code in (404, 422)
        assert (await client.get("/api/v1/auth/me")).status_code == 404

        created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
        assert created.status_code == 201
        assert created.json()["owner_id"] == DEFAULT_OWNER_ID
        listed = await client.get("/api/v1/tasks")
        assert listed.status_code == 200
        assert [task["id"] for task in listed.json()] == [created.json()["id"]]
        stats = await client.get("/api/v1/stats")
        assert stats.status_code == 200
        assert stats.json()["tasks"] == 1
        assert (await client.get("/metrics")).status_code == 200


# ---- 注册 / 登录 / 会话 ----


async def test_register_login_me_logout_flow(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    password = "very-secret-pass-9"
    app = create_app(_settings(tmp_path))
    caplog.set_level(logging.DEBUG)
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (await client.get("/api/v1/auth/config")).json() == {
            "auth_enabled": True,
            "registration_open": True,
        }
        # 未登录访问业务接口 401
        assert (await client.get("/api/v1/tasks")).status_code == 401
        assert (await client.get("/api/v1/stats")).status_code == 401
        assert (await client.get("/metrics")).status_code == 401
        # 探针免认证
        assert (await client.get("/healthz")).status_code == 200

        registered = await _register(client, "Alice", password=password, email="Alice@Example.com")
        assert registered["token"]
        assert registered["user"]["username"] == "alice"
        assert registered["user"]["email"] == "alice@example.com"
        assert registered["user"]["is_admin"] is False
        assert "password" not in json.dumps(registered).lower()

        # 重复用户名 / 邮箱
        dup_name = await client.post(
            "/api/v1/auth/register", json={"username": "alice", "password": password}
        )
        assert dup_name.status_code == 409
        dup_email = await client.post(
            "/api/v1/auth/register",
            json={"username": "alice2", "password": password, "email": "alice@example.com"},
        )
        assert dup_email.status_code == 409

        # 登录：用户名或邮箱均可，错误口令统一 401
        by_name = await _login(client, "ALICE", password)
        by_email = await _login(client, "alice@example.com", password)
        assert by_name["user"]["id"] == by_email["user"]["id"]
        wrong = await client.post(
            "/api/v1/auth/login", json={"identifier": "alice", "password": "nope"}
        )
        assert wrong.status_code == 401
        ghost = await client.post(
            "/api/v1/auth/login", json={"identifier": "ghost", "password": password}
        )
        assert ghost.status_code == 401

        token = registered["token"]
        me = await client.get("/api/v1/auth/me", headers=_bearer(token))
        assert me.status_code == 200
        assert me.json()["username"] == "alice"
        assert "password_hash" not in me.text

        # 令牌以 SHA-256 摘要存库，不落明文
        async with aiosqlite.connect(tmp_path / "workbench.db") as db:
            cursor = await db.execute("SELECT token_hash FROM sessions")
            hashes = [row[0] for row in await cursor.fetchall()]
            cursor = await db.execute("SELECT password_hash FROM users WHERE username='alice'")
            stored_hash = (await cursor.fetchone())[0]
        assert token not in hashes
        assert hash_session_token(token) in hashes
        assert stored_hash.startswith("scrypt$")
        assert password not in stored_hash
        raw_db = (tmp_path / "workbench.db").read_bytes()
        assert password.encode("utf-8") not in raw_db
        assert password not in caplog.text

        # 业务接口带令牌可用
        assert (await client.get("/api/v1/tasks", headers=_bearer(token))).status_code == 200

        # 登出后令牌立即失效
        out = await client.post("/api/v1/auth/logout", headers=_bearer(token))
        assert out.status_code == 200
        assert (await client.get("/api/v1/auth/me", headers=_bearer(token))).status_code == 401
        assert (await client.get("/api/v1/tasks", headers=_bearer(token))).status_code == 401


async def test_register_and_login_input_validation(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        cases = [
            {"username": "ab", "password": "password-123"},
            {"username": "bad name", "password": "password-123"},
            {"username": "gooduser", "password": "short"},
            {"username": "gooduser", "password": "password-123", "email": "not-an-email"},
            {"username": "gooduser", "password": "password-123", "extra": "x"},
        ]
        for body in cases:
            resp = await client.post("/api/v1/auth/register", json=body)
            assert resp.status_code == 422, (body, resp.text)
        # 合法注册仍成功
        assert (
            await client.post(
                "/api/v1/auth/register",
                json={"username": "gooduser", "password": "password-123"},
            )
        ).status_code == 201


async def test_session_expiry_requires_relogin(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        registered = await _register(client, "carol")
        token = registered["token"]
        assert (await client.get("/api/v1/auth/me", headers=_bearer(token))).status_code == 200
        async with aiosqlite.connect(tmp_path / "workbench.db") as db:
            await db.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00+00:00'")
            await db.commit()
        assert (await client.get("/api/v1/auth/me", headers=_bearer(token))).status_code == 401
        fresh = await _login(client, "carol")
        assert (
            await client.get("/api/v1/auth/me", headers=_bearer(fresh["token"]))
        ).status_code == 200


async def test_auth_endpoints_rate_limited(tmp_path: Path) -> None:
    # 登录/注册按来源 IP 各自独立分桶（高水位 DoS 防护），跨类型不共享配额。
    app = create_app(_settings(tmp_path, auth_rate_limit_per_minute=2))
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (
            await client.post(
                "/api/v1/auth/register",
                json={"username": "user1", "password": "password-123"},
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/v1/auth/register",
                json={"username": "user2", "password": "password-123"},
            )
        ).status_code == 201
        # 注册桶已用满 2 次，第 3 次注册被限流（与登录桶互不影响）。
        blocked = await client.post(
            "/api/v1/auth/register",
            json={"username": "user3", "password": "password-123"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        # 登录桶仍独立，首次登录不受注册桶影响。
        assert (
            await client.post(
                "/api/v1/auth/login",
                json={"identifier": "user1", "password": "password-123"},
            )
        ).status_code == 200


# ---- 初始管理员 / 注册开关 / 管理员能力 ----


async def test_admin_bootstrap_registration_closed_and_user_management(tmp_path: Path) -> None:
    app = create_app(
        _settings(
            tmp_path,
            auth_allow_registration=False,
            auth_admin_username="Admin",
            auth_admin_password=SecretStr(ADMIN_PASSWORD),
        )
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (await client.get("/api/v1/auth/config")).json() == {
            "auth_enabled": True,
            "registration_open": False,
        }
        closed = await client.post(
            "/api/v1/auth/register",
            json={"username": "newbie", "password": "password-123"},
        )
        assert closed.status_code == 403

        admin = await _login(client, "admin", ADMIN_PASSWORD)
        assert admin["user"]["is_admin"] is True
        admin_headers = _bearer(admin["token"])

        # 注册关闭时管理员可创建用户
        created = await client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={
                "username": "Bob",
                "password": "bob-password-1",
                "email": "bob@example.com",
            },
        )
        assert created.status_code == 201, created.text
        bob = created.json()
        assert bob["username"] == "bob"
        assert "password" not in json.dumps(bob).lower()

        dup = await client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"username": "bob", "password": "bob-password-1"},
        )
        assert dup.status_code == 409

        users = await client.get("/api/v1/admin/users", headers=admin_headers)
        assert users.status_code == 200
        names = {user["username"] for user in users.json()}
        assert {"default", "admin", "bob"} <= names
        assert all("password_hash" not in user for user in users.json())

        bob_login = await _login(client, "bob", "bob-password-1")
        bob_headers = _bearer(bob_login["token"])
        # 普通用户不能访问管理接口
        assert (await client.get("/api/v1/admin/users", headers=bob_headers)).status_code == 403
        assert (
            await client.post(
                "/api/v1/admin/users",
                headers=bob_headers,
                json={"username": "x-user", "password": "password-123"},
            )
        ).status_code == 403
        assert (await client.post("/api/v1/admin/gc", headers=bob_headers)).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/admin/users/{bob['id']}",
                headers=bob_headers,
                json={"is_active": False},
            )
        ).status_code == 403

        # 管理员停用用户：既有会话立即失效，登录被拒
        disabled = await client.patch(
            f"/api/v1/admin/users/{bob['id']}",
            headers=admin_headers,
            json={"is_active": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["is_active"] is False
        assert (await client.get("/api/v1/auth/me", headers=bob_headers)).status_code == 401
        relogin = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "bob", "password": "bob-password-1"},
        )
        assert relogin.status_code == 403

        # 管理员重置密码并重新启用后可登录
        reset = await client.patch(
            f"/api/v1/admin/users/{bob['id']}",
            headers=admin_headers,
            json={"is_active": True, "password": "new-bob-password"},
        )
        assert reset.status_code == 200
        await _login(client, "bob", "new-bob-password")

        # 管理员不能停用/降级自己；处理不存在的用户 404
        admin_id = admin["user"]["id"]
        assert (
            await client.patch(
                f"/api/v1/admin/users/{admin_id}",
                headers=admin_headers,
                json={"is_active": False},
            )
        ).status_code == 400
        assert (
            await client.patch(
                f"/api/v1/admin/users/{admin_id}",
                headers=admin_headers,
                json={"is_admin": False},
            )
        ).status_code == 400
        assert (
            await client.patch(
                "/api/v1/admin/users/missing",
                headers=admin_headers,
                json={"is_active": False},
            )
        ).status_code == 404
        # 管理员 gc 可用
        assert (await client.post("/api/v1/admin/gc", headers=admin_headers)).status_code == 200


# ---- AW_API_KEY 在用户体系开启后的绑定 ----


async def test_api_key_binds_to_explicit_user_when_auth_enabled(tmp_path: Path) -> None:
    app = create_app(
        _settings(
            tmp_path,
            api_key=SecretStr("awb-test-key"),
            auth_api_key_user="default",
        )
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (await client.get("/api/v1/tasks")).status_code == 401
        assert (
            await client.get("/api/v1/tasks", headers={"x-api-key": "wrong"})
        ).status_code == 401
        by_key = await client.get("/api/v1/tasks", headers={"x-api-key": "awb-test-key"})
        assert by_key.status_code == 200
        by_bearer = await client.get("/api/v1/tasks", headers=_bearer("awb-test-key"))
        assert by_bearer.status_code == 200
        created = await client.post(
            "/api/v1/tasks",
            headers={"x-api-key": "awb-test-key"},
            json={"title": "legacy", "goal": "g"},
        )
        assert created.status_code == 201
        assert created.json()["owner_id"] == DEFAULT_OWNER_ID
        # default 用户默认不是管理员
        assert (
            await client.get("/api/v1/admin/users", headers={"x-api-key": "awb-test-key"})
        ).status_code == 403


async def test_api_key_rejected_when_bound_user_missing_or_inactive(tmp_path: Path) -> None:
    app = create_app(
        _settings(tmp_path, api_key=SecretStr("awb-test-key"), auth_api_key_user="ghost")
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (
            await client.get("/api/v1/tasks", headers={"x-api-key": "awb-test-key"})
        ).status_code == 401

    app2 = create_app(
        _settings(
            tmp_path / "second",
            api_key=SecretStr("awb-test-key"),
            auth_api_key_user="default",
        )
    )
    async with app2.router.lifespan_context(app2):
        # 停用 default 后 API key 失效
        await app2.state.container.user_store.update_user(DEFAULT_OWNER_ID, is_active=False)
        async with _client(app2) as client:
            assert (
                await client.get("/api/v1/tasks", headers={"x-api-key": "awb-test-key"})
            ).status_code == 401


# ---- 迁移：历史数据归属默认用户 ----


async def _build_v6_db(db_path: Path) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("CREATE TABLE schema_version (id INTEGER PRIMARY KEY, version INTEGER)")
        await db.execute("INSERT INTO schema_version (id, version) VALUES (1, 1)")
        for script in MIGRATIONS[:6]:
            for statement in _migration_statements(script):
                await db.execute(statement)
        await db.execute("UPDATE schema_version SET version = 6")
        await db.execute(
            "INSERT INTO tasks (id, title, goal, mode, status, created_at, updated_at) "
            "VALUES ('legacy-task', '旧任务', '历史目标', 'run', 'completed', ?, ?)",
            (ATS, ATS),
        )
        await db.execute(
            "INSERT INTO agent_definitions (id, name, description, icon, category, "
            "source_preset_id, published_version_id, created_at, updated_at) "
            "VALUES ('legacy-agent', '旧 Agent', '', 'bot', 'general', NULL, NULL, ?, ?)",
            (ATS, ATS),
        )
        content = json.dumps(_agent_content("旧 Agent"))
        await db.execute(
            "INSERT INTO agent_versions (id, agent_id, version, status, content_json, "
            "created_at, published_at) "
            "VALUES ('legacy-v1', 'legacy-agent', 1, 'published', ?, ?, ?)",
            (content, ATS, ATS),
        )
        await db.execute(
            "UPDATE agent_definitions SET published_version_id = 'legacy-v1' "
            "WHERE id = 'legacy-agent'"
        )
        await db.commit()


async def test_migration_assigns_legacy_data_to_default_user(tmp_path: Path) -> None:
    db_path = tmp_path / "workbench.db"
    await _build_v6_db(db_path)
    async with aiosqlite.connect(db_path) as db:
        assert await apply_migrations(db) == len(MIGRATIONS)
        assert await apply_migrations(db) == len(MIGRATIONS)  # 幂等
        cursor = await db.execute("SELECT owner_id FROM tasks WHERE id='legacy-task'")
        assert (await cursor.fetchone())[0] == DEFAULT_OWNER_ID
        cursor = await db.execute("SELECT owner_id FROM agent_definitions WHERE id='legacy-agent'")
        assert (await cursor.fetchone())[0] == DEFAULT_OWNER_ID
        cursor = await db.execute("SELECT username, password_hash FROM users WHERE id='default'")
        row = await cursor.fetchone()
        assert row[0] == "default"
        assert row[1] == "!"

    app = create_app(
        _settings(
            tmp_path,
            api_key=SecretStr("awb-legacy-key"),
            auth_api_key_user="default",
        )
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        headers = {"x-api-key": "awb-legacy-key"}
        tasks = await client.get("/api/v1/tasks", headers=headers)
        assert tasks.status_code == 200
        assert [task["id"] for task in tasks.json()] == ["legacy-task"]
        assert tasks.json()[0]["owner_id"] == DEFAULT_OWNER_ID
        assert (await client.get("/api/v1/tasks/legacy-task", headers=headers)).status_code == 200
        agents = await client.get("/api/v1/agents", headers=headers)
        assert agents.status_code == 200
        custom_ids = [agent["id"] for agent in agents.json()["custom"]]
        assert "legacy-agent" in custom_ids


# ---- 归属校验：任务 / 事件 / 导出 / 审批 ----


async def test_cross_user_task_access_denied(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with _client(app) as client:
            alice = await _register(client, "alice")
            bob = await _register(client, "bob")
            alice_headers = _bearer(alice["token"])
            bob_headers = _bearer(bob["token"])

            created = await client.post(
                "/api/v1/tasks",
                headers=alice_headers,
                json={
                    "title": "alice 的任务",
                    "goal": "只属于 alice",
                    "owner_id": bob["user"]["id"],
                },
            )
            assert created.status_code == 201
            task_id = created.json()["id"]
            # 请求体伪造归属无效
            assert created.json()["owner_id"] == alice["user"]["id"]

            assert [
                task["id"]
                for task in (await client.get("/api/v1/tasks", headers=alice_headers)).json()
            ] == [task_id]
            assert (await client.get("/api/v1/tasks", headers=bob_headers)).json() == []

            denied: list[tuple[str, str, dict[str, Any] | None]] = [
                ("GET", f"/api/v1/tasks/{task_id}", None),
                ("GET", f"/api/v1/tasks/{task_id}/report", None),
                ("GET", f"/api/v1/tasks/{task_id}/result", None),
                ("GET", f"/api/v1/tasks/{task_id}/trace", None),
                ("GET", f"/api/v1/tasks/{task_id}/replay", None),
                ("GET", f"/api/v1/tasks/{task_id}/events", None),
                ("POST", f"/api/v1/tasks/{task_id}/start", None),
                ("POST", f"/api/v1/tasks/{task_id}/resume", None),
                ("POST", f"/api/v1/tasks/{task_id}/cancel", None),
                (
                    "POST",
                    f"/api/v1/tasks/{task_id}/approve",
                    {"approvalId": "x", "decision": "approve"},
                ),
                ("DELETE", f"/api/v1/tasks/{task_id}", None),
            ]
            for method, path, body in denied:
                resp = await client.request(method, path, headers=bob_headers, json=body)
                assert resp.status_code == 404, (method, path, resp.status_code, resp.text)

            # 任务被 bob 的越权尝试影响：仍是 pending，由 alice 启动并完成
            assert (await client.get(f"/api/v1/tasks/{task_id}", headers=alice_headers)).json()[
                "status"
            ] == "pending"
            started = await client.post(f"/api/v1/tasks/{task_id}/start", headers=alice_headers)
            assert started.status_code == 200
            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
            assert state.task.status is TaskStatus.COMPLETED

            assert (
                await client.get(f"/api/v1/tasks/{task_id}/report", headers=alice_headers)
            ).status_code == 200
            assert (
                await client.get(f"/api/v1/tasks/{task_id}/trace", headers=alice_headers)
            ).status_code == 200
            replay = await client.get(f"/api/v1/tasks/{task_id}/replay", headers=alice_headers)
            assert replay.status_code == 200
            assert replay.json()["task_id"] == task_id
            for path in (
                f"/api/v1/tasks/{task_id}",
                f"/api/v1/tasks/{task_id}/report",
                f"/api/v1/tasks/{task_id}/result",
                f"/api/v1/tasks/{task_id}/trace",
                f"/api/v1/tasks/{task_id}/replay",
                f"/api/v1/tasks/{task_id}/events",
            ):
                resp = await client.get(path, headers=bob_headers)
                assert resp.status_code == 404, (path, resp.status_code)
            # bob 不能删除 alice 已完成的终态任务
            assert (
                await client.delete(f"/api/v1/tasks/{task_id}", headers=bob_headers)
            ).status_code == 404
            assert (
                await client.delete(f"/api/v1/tasks/{task_id}", headers=alice_headers)
            ).status_code == 200


async def test_cross_user_approval_denied_and_operator_recorded(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        alice_headers = _bearer(alice["token"])
        bob_headers = _bearer(bob["token"])
        created = await client.post(
            "/api/v1/tasks", headers=alice_headers, json={"title": "t", "goal": "g"}
        )
        task_id = created.json()["id"]

        gate = app.state.gate
        app.state.states[task_id].set_status(TaskStatus.RUNNING)
        request = ApprovalRequest(
            task_id=task_id, tool_call=ToolCall(name="shell.exec", arguments={})
        )
        gate._pending[request.id] = _PendingApproval(
            task_id, request, asyncio.get_running_loop().create_future()
        )
        gate._deadlines[request.id] = time.monotonic() + 60

        # bob 不能审批 alice 的待审批项，且 pending 不受影响
        resp = await client.post(
            f"/api/v1/tasks/{task_id}/approve",
            headers=bob_headers,
            json={"approvalId": request.id, "decision": "approve"},
        )
        assert resp.status_code == 404
        assert request.id in gate._pending

        ok = await client.post(
            f"/api/v1/tasks/{task_id}/approve",
            headers=alice_headers,
            json={"approvalId": request.id, "decision": "approve"},
        )
        assert ok.status_code == 200
        assert gate._operators[request.id] == "alice"


# ---- 归属校验：自定义 Agent 定义及版本 ----


async def test_cross_user_agent_isolation(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with _client(app) as client:
            alice = await _register(client, "alice")
            bob = await _register(client, "bob")
            alice_headers = _bearer(alice["token"])
            bob_headers = _bearer(bob["token"])

            created = await client.post(
                "/api/v1/agents", headers=alice_headers, json=_agent_content()
            )
            assert created.status_code == 201, created.text
            agent_id = created.json()["id"]
            published = await client.post(
                f"/api/v1/agents/{agent_id}/publish", headers=alice_headers, json={}
            )
            assert published.status_code == 200

            # 内置预设对所有用户只读可见
            alice_list = (await client.get("/api/v1/agents", headers=alice_headers)).json()
            bob_list = (await client.get("/api/v1/agents", headers=bob_headers)).json()
            assert len(alice_list["presets"]) == len(bob_list["presets"]) >= 4
            assert [agent["id"] for agent in alice_list["custom"]] == [agent_id]
            assert bob_list["custom"] == []
            preset_id = bob_list["presets"][0]["id"]
            assert (
                await client.get(f"/api/v1/agents/{preset_id}", headers=bob_headers)
            ).status_code == 200
            # 预设不可改（bob 与 alice 都一样 409）
            assert (
                await client.put(
                    f"/api/v1/agents/{preset_id}",
                    headers=bob_headers,
                    json=_agent_content(),
                )
            ).status_code == 409

            denied: list[tuple[str, str, dict[str, Any] | None]] = [
                ("GET", f"/api/v1/agents/{agent_id}", None),
                ("PUT", f"/api/v1/agents/{agent_id}", _agent_content("篡改")),
                ("POST", f"/api/v1/agents/{agent_id}/publish", {}),
                ("POST", f"/api/v1/agents/{agent_id}/rollback", {"version": 1}),
                ("POST", f"/api/v1/agents/{agent_id}/copy", {}),
                ("GET", f"/api/v1/agents/{agent_id}/export", None),
                ("POST", f"/api/v1/agents/{agent_id}/dry-run", {"message": "hi"}),
                ("DELETE", f"/api/v1/agents/{agent_id}", None),
            ]
            for method, path, body in denied:
                resp = await client.request(method, path, headers=bob_headers, json=body)
                assert resp.status_code == 404, (method, path, resp.status_code, resp.text)

            # bob 不能在任务中引用 alice 的 Agent
            use_alice = await client.post(
                "/api/v1/tasks",
                headers=bob_headers,
                json={"title": "t", "goal": "g", "agent_id": agent_id},
            )
            assert use_alice.status_code == 404
            # alice 自己可以用
            own_task = await client.post(
                "/api/v1/tasks",
                headers=alice_headers,
                json={"title": "t", "goal": "g", "agent_id": agent_id},
            )
            assert own_task.status_code == 201

            # bob 复制预设得到自己的 Agent，alice 看不到
            copied = await client.post(
                f"/api/v1/agents/{preset_id}/copy",
                headers=bob_headers,
                json={"name": "bob 的副本"},
            )
            assert copied.status_code == 201
            bob_agent_id = copied.json()["id"]
            assert bob_agent_id != agent_id
            assert (
                await client.get(f"/api/v1/agents/{bob_agent_id}", headers=bob_headers)
            ).status_code == 200
            assert (
                await client.get(f"/api/v1/agents/{bob_agent_id}", headers=alice_headers)
            ).status_code == 404
            # 导入的 Agent 也归导入者私有
            exported = await client.get(
                f"/api/v1/agents/{bob_agent_id}/export", headers=bob_headers
            )
            assert exported.status_code == 200
            imported = await client.post(
                "/api/v1/agents/import",
                headers=alice_headers,
                json={"agent": exported.json()["agent"]},
            )
            assert imported.status_code == 201
            assert (
                await client.get(f"/api/v1/agents/{imported.json()['id']}", headers=bob_headers)
            ).status_code == 404


# ---- 归属与隔离：长期记忆 ----


async def test_memory_isolated_per_user_and_namespace(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        alice_headers = _bearer(alice["token"])
        bob_headers = _bearer(bob["token"])
        alice_id = alice["user"]["id"]
        bob_id = bob["user"]["id"]

        base: LongTermMemory = app.state.container.longterm_memory
        alice_store = base.scoped(f"user:{alice_id}")
        bob_store = base.scoped(f"user:{bob_id}")
        default_item = MemoryItem(content="默认用户记忆")
        alice_item = MemoryItem(content="alice 的私有记忆")
        bob_item = MemoryItem(content="bob 的私有记忆")
        await base.add(default_item)
        await alice_store.add(alice_item)
        await bob_store.add(bob_item)

        alice_memories = (await client.get("/api/v1/memories", headers=alice_headers)).json()
        bob_memories = (await client.get("/api/v1/memories", headers=bob_headers)).json()
        assert [item["content"] for item in alice_memories] == ["alice 的私有记忆"]
        assert [item["content"] for item in bob_memories] == ["bob 的私有记忆"]

        # bob 不能删除 alice 的记忆，也不能清空 alice 的
        assert (
            await client.delete(f"/api/v1/memories/{alice_item.id}", headers=bob_headers)
        ).status_code == 404
        cleared = await client.delete("/api/v1/memories", headers=bob_headers)
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] == 1
        assert [item.id for item in await alice_store.all()] == [alice_item.id]
        assert await bob_store.all() == []
        # alice 删除自己的单条记忆
        assert (
            await client.delete(f"/api/v1/memories/{alice_item.id}", headers=alice_headers)
        ).status_code == 200
        assert await alice_store.all() == []

        # 自定义 Agent 命名空间在用户前缀下，不与默认用户/其他用户冲突
        alice_agent_store = memory_store_for(alice_store, "shared", True)
        assert alice_agent_store is not None
        assert alice_agent_store.user_id == f"user:{alice_id}:agent:shared"
        default_agent_store = memory_store_for(base, "shared", True)
        assert default_agent_store is not None
        assert default_agent_store.user_id == "agent:shared"


async def test_research_task_memory_written_to_owner_scope(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with _client(app) as client:
            alice = await _register(client, "alice")
            alice_headers = _bearer(alice["token"])
            created = await client.post(
                "/api/v1/tasks",
                headers=alice_headers,
                json={"title": "研究", "goal": "调研多 Agent 框架", "mode": "research"},
            )
            assert created.status_code == 201
            task_id = created.json()["id"]
            assert (
                await client.post(f"/api/v1/tasks/{task_id}/start", headers=alice_headers)
            ).status_code == 200
            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES, timeout_s=20.0)
            assert state.task.status is TaskStatus.COMPLETED
            base: LongTermMemory = app.state.container.longterm_memory
            owner_store = base.scoped(f"user:{alice['user']['id']}")
            # 记忆写入在任务进入 COMPLETED 后的 shield 收尾中完成，稍作等待
            for _ in range(100):
                if await owner_store.all():
                    break
                await asyncio.sleep(0.02)
            assert await base.all() == []
            assert len(await owner_store.all()) >= 1


# ---- 统计 / 指标按用户隔离（管理员看全局） ----


async def test_stats_and_metrics_scoped_per_user_admin_global(tmp_path: Path) -> None:
    app = create_app(
        _settings(
            tmp_path,
            auth_admin_username="admin",
            auth_admin_password=SecretStr(ADMIN_PASSWORD),
        )
    )
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        admin = await _login(client, "admin", ADMIN_PASSWORD)
        ah, bh, mh = _bearer(alice["token"]), _bearer(bob["token"]), _bearer(admin["token"])

        alice_task = await client.post(
            "/api/v1/tasks", headers=ah, json={"title": "a", "goal": "g"}
        )
        await client.post("/api/v1/tasks", headers=bh, json={"title": "b", "goal": "g"})
        await client.post(f"/api/v1/tasks/{alice_task.json()['id']}/start", headers=ah)
        state = app.state.states[alice_task.json()["id"]]
        await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)

        alice_stats = (await client.get("/api/v1/stats", headers=ah)).json()
        bob_stats = (await client.get("/api/v1/stats", headers=bh)).json()
        admin_stats = (await client.get("/api/v1/stats", headers=mh)).json()
        assert alice_stats["tasks"] == 1
        assert alice_stats["completed"] == 1
        assert alice_stats["events"] > 0
        assert alice_stats["llm"]["calls"] > 0
        assert bob_stats["tasks"] == 1
        assert bob_stats["completed"] == 0
        assert bob_stats["events"] == 0
        assert bob_stats["llm"]["calls"] == 0
        assert admin_stats["tasks"] == 2
        assert admin_stats["completed"] == 1
        assert admin_stats["events"] >= alice_stats["events"]

        # /metrics 暴露进程级全局指标，仅管理员可见；普通用户 403。
        assert (await client.get("/metrics", headers=ah)).status_code == 403
        assert (await client.get("/metrics", headers=bh)).status_code == 403
        admin_metrics = (await client.get("/metrics", headers=mh)).text
        assert "\naw_tasks 2\n" in admin_metrics


# ---- 限流按用户计数 ----


async def test_rate_limit_counts_per_user_when_auth_enabled(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, rate_limit_per_minute=1))
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        ah, bh = _bearer(alice["token"]), _bearer(bob["token"])
        first = await client.post("/api/v1/tasks", headers=ah, json={"title": "1", "goal": "g"})
        assert first.status_code == 201
        second = await client.post("/api/v1/tasks", headers=ah, json={"title": "2", "goal": "g"})
        assert second.status_code == 429
        other = await client.post("/api/v1/tasks", headers=bh, json={"title": "3", "goal": "g"})
        assert other.status_code == 201


# ---- TaskService 内部辅助 ----


def test_task_service_get_checks_owner(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    service: TaskService = app.state.service
    state = State(task=Task(title="t", goal="g", owner_id="owner-a"))
    service.states[state.task.id] = state
    assert service.get(state.task.id, "owner-a") is state
    with pytest.raises(TaskNotFound, match="not found"):
        service.get(state.task.id, "owner-b")


# ---- 用户体系与自定义 Agent 记忆命名空间、试运行审批叠加后的隔离 ----


async def test_memory_namespaces_scoped_per_user(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        alice_headers = _bearer(alice["token"])
        bob_headers = _bearer(bob["token"])
        alice_id = alice["user"]["id"]
        bob_id = bob["user"]["id"]

        content = _agent_content("带记忆的助手")
        content["spec"]["memory"] = {"enabled": True, "namespace": "notes"}
        created = await client.post("/api/v1/agents", headers=alice_headers, json=content)
        assert created.status_code == 201, created.text

        base: LongTermMemory = app.state.container.longterm_memory
        alice_notes = base.scoped(f"user:{alice_id}:agent:notes")
        bob_notes = base.scoped(f"user:{bob_id}:agent:notes")
        alice_item = MemoryItem(content="alice 的笔记记忆")
        bob_item = MemoryItem(content="bob 的笔记记忆")
        await alice_notes.add(alice_item)
        await bob_notes.add(bob_item)

        # 可用命名空间只来自当前用户自己的 Agent 定义
        alice_namespaces = (
            await client.get("/api/v1/memories/namespaces", headers=alice_headers)
        ).json()
        assert [item["namespace"] for item in alice_namespaces] == ["notes"]
        assert alice_namespaces[0]["agents"][0]["id"] == created.json()["id"]
        bob_namespaces = (
            await client.get("/api/v1/memories/namespaces", headers=bob_headers)
        ).json()
        assert bob_namespaces == []

        # bob 自己没有启用该命名空间的 Agent：422，且看不到 alice 的条目
        denied = await client.get(
            "/api/v1/memories", headers=bob_headers, params={"namespace": "notes"}
        )
        assert denied.status_code == 422
        assert (
            await client.delete(
                f"/api/v1/memories/{alice_item.id}",
                headers=bob_headers,
                params={"namespace": "notes"},
            )
        ).status_code == 422
        assert (
            await client.delete(
                "/api/v1/memories", headers=bob_headers, params={"namespace": "notes"}
            )
        ).status_code == 422
        assert [item.id for item in await alice_notes.all()] == [alice_item.id]

        alice_memories = (
            await client.get(
                "/api/v1/memories", headers=alice_headers, params={"namespace": "notes"}
            )
        ).json()
        assert [item["content"] for item in alice_memories] == ["alice 的笔记记忆"]

        # 两个用户各自启用同名命名空间时互不可见：bob 不能删 alice 的条目，清空只影响自己
        bob_content = _agent_content("bob 的助手")
        bob_content["spec"]["memory"] = {"enabled": True, "namespace": "notes"}
        assert (
            await client.post("/api/v1/agents", headers=bob_headers, json=bob_content)
        ).status_code == 201
        bob_memories = (
            await client.get("/api/v1/memories", headers=bob_headers, params={"namespace": "notes"})
        ).json()
        assert [item["content"] for item in bob_memories] == ["bob 的笔记记忆"]
        assert (
            await client.delete(
                f"/api/v1/memories/{alice_item.id}",
                headers=bob_headers,
                params={"namespace": "notes"},
            )
        ).status_code == 404
        assert [item.id for item in await alice_notes.all()] == [alice_item.id]
        cleared = await client.delete(
            "/api/v1/memories", headers=bob_headers, params={"namespace": "notes"}
        )
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] == 1
        assert await bob_notes.all() == []
        assert [item.id for item in await alice_notes.all()] == [alice_item.id]

        # 内部前缀仍然被拒绝，不能借此拼出其他用户的命名空间
        for label in ("agent:notes", f"user:{alice_id}:agent:notes"):
            blocked = await client.get(
                "/api/v1/memories", headers=bob_headers, params={"namespace": label}
            )
            assert blocked.status_code == 422


async def test_dry_run_approval_restricted_to_initiating_user(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app), _client(app) as client:
        alice = await _register(client, "alice")
        bob = await _register(client, "bob")
        alice_headers = _bearer(alice["token"])
        bob_headers = _bearer(bob["token"])
        alice_id = alice["user"]["id"]
        created = await client.post("/api/v1/agents", headers=alice_headers, json=_agent_content())
        assert created.status_code == 201, created.text
        agent_id = created.json()["id"]

        # 直接放入一个处于等待审批状态的试运行会话（与真实试运行相同的数据结构）
        agent_service = app.state.agent_service
        gate = ApprovalGate(MessageBus(tmp_path), timeout_s=60)
        run_id = "dryrun-abc123"
        holder: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        session = _DryRunSession(agent_id=agent_id, gate=gate, owner_id=alice_id)
        session.runner = asyncio.ensure_future(holder)
        agent_service._dry_runs[run_id] = session
        request = ApprovalRequest(
            task_id=run_id, tool_call=ToolCall(name="shell.exec", arguments={})
        )
        gate._pending[request.id] = _PendingApproval(
            run_id, request, asyncio.get_running_loop().create_future()
        )
        gate._deadlines[request.id] = time.monotonic() + 60

        url = f"/api/v1/agents/{agent_id}/dry-run/{run_id}/approve"
        # bob 不是发起试运行的用户：404，待审批项保持不变
        denied = await client.post(
            url, headers=bob_headers, json={"approvalId": request.id, "decision": "approve"}
        )
        assert denied.status_code == 404
        assert request.id in gate._pending

        approved = await client.post(
            url, headers=alice_headers, json={"approvalId": request.id, "decision": "approve"}
        )
        assert approved.status_code == 200, approved.text
        assert gate._operators[request.id] == "alice"

        holder.set_result(None)
        await session.runner
        agent_service._dry_runs.clear()


# ---- 容器编排：用户体系设置必须能传进容器 ----


def test_compose_passes_auth_settings_and_does_not_force_api_key() -> None:
    """开启用户体系时容器要能收到 AW_AUTH_*；没有 AW_API_KEY 也可由登录会话保护.

    compose 本身不再强制 AW_API_KEY；两者都没有的情况由应用配置校验在启动时拒绝
    （见 test_auth_config_validation）。这里只按文本检查编排文件，不引入 YAML 依赖。
    """
    compose = Path(__file__).resolve().parents[2] / "ops" / "docker-compose.yml"
    text = compose.read_text(encoding="utf-8")
    assert "AW_API_KEY: ${AW_API_KEY:-}" in text
    assert ":?" not in next(line for line in text.splitlines() if "AW_API_KEY: ${" in line)
    for name in (
        "AW_AUTH_ENABLED",
        "AW_AUTH_ALLOW_REGISTRATION",
        "AW_AUTH_SESSION_TTL_S",
        "AW_AUTH_RATE_LIMIT_PER_MINUTE",
        "AW_AUTH_PASSWORD_MIN_LENGTH",
        "AW_AUTH_ADMIN_USERNAME",
        "AW_AUTH_ADMIN_PASSWORD",
        "AW_AUTH_API_KEY_USER",
    ):
        assert f"{name}: ${{{name}:-" in text, name
