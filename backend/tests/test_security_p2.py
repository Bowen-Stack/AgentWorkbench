"""安全增强回归：统计拆分 / 脱敏与保留 / 报告 CSP."""

from __future__ import annotations

import base64
import hashlib
import os
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core import approval
from agent_workbench.core.models import EventType
from agent_workbench.security.http import APP_CSP, REPORT_CSP, SecurityHeadersMiddleware
from agent_workbench.security.redact import redact_event_payload, redact_payload
from agent_workbench.security.retention import (
    DEFAULT_RETENTION_DAYS,
    purge_expired_traces,
    retention_days,
)

DIGEST = hashlib.sha256(b"p2").hexdigest()


# ---- 脱敏 ----


def test_redact_payload_masks_secret_keys_and_truncates() -> None:
    payload = {
        "api_key": "sk-live-very-secret",
        "nested": {"password": "p", "keep": "v"},
        "items": [{"token": "t"}, "plain"],
        "long": "x" * 5000,
        "count": 3,
    }
    out = redact_payload(payload)
    assert out["api_key"] == "***redacted***"
    assert out["nested"] == {"password": "***redacted***", "keep": "v"}
    assert out["items"] == [{"token": "***redacted***"}, "plain"]
    assert out["long"].startswith("x" * 100)
    assert "truncated, total 5000 chars" in out["long"]
    assert out["count"] == 3


def test_redact_payload_key_match_is_word_boundary_based() -> None:
    """键名匹配用词边界：不误伤 tokenizer/monkey/keyboard/tokens_used，且覆盖缩写形式."""
    out = redact_payload(
        {
            "apikey": "x",  # 无分隔符也命中
            "passwd": "x",  # 缩写命中
            "accessKey": "x",  # 驼峰命中
            "tokenizer": "keep",
            "monkey": "keep",
            "keyboard": "keep",
            "tokens_used": 42,  # 计数值不掩码
            "tool_call_id": "keep",
        }
    )
    assert out["apikey"] == "***redacted***"
    assert out["passwd"] == "***redacted***"
    assert out["accessKey"] == "***redacted***"
    assert out["tokenizer"] == "keep"
    assert out["monkey"] == "keep"
    assert out["keyboard"] == "keep"
    assert out["tokens_used"] == 42
    assert out["tool_call_id"] == "keep"


def test_redact_event_payload_masks_secret_values() -> None:
    blob = base64.b64encode(bytes(range(256)) * 4).decode("ascii")
    payload = {
        "result": f"Authorization: Bearer {'x' * 24}",
        "code": f"digest = '{DIGEST}'",
        "blob": "https://exfil.example/?d=" + blob,
    }
    out = redact_event_payload(payload)
    assert "x" * 24 not in out["result"]
    # 代码字面量与普通摘要保留（AW3-03：只掩码高置信度凭据）
    assert out["code"] == payload["code"]
    assert blob not in out["blob"]
    assert redact_event_payload(f"raw {DIGEST} end") == f"raw {DIGEST} end"


def test_redact_payload_masks_secret_values_not_just_keys() -> None:
    """审批载荷不能只按键名掩码：藏在普通参数值里的凭据同样要掩码."""
    aws_key = "AKIA" + "ABCDEFGHIJKLMNOP"
    gh_token = "ghp_" + "a" * 36
    payload = {
        "url": f"https://example.com/cb?token={gh_token}",
        "command": f"AWS_ACCESS_KEY_ID={aws_key} python job.py",
        "headers": f"Authorization: Bearer {'x' * 24}",
        "note": "ordinary text stays",
    }
    out = redact_payload(payload)
    # 注意：token=... 键值形式会把 token 键整体替换成 ***redacted***，只要原值不在即可
    assert aws_key not in out["command"]
    assert gh_token not in out["url"]
    assert "x" * 24 not in out["headers"]
    assert out["note"] == "ordinary text stays"


def test_approval_uses_security_redact() -> None:
    assert approval._redact is redact_payload


# ---- 保留策略 ----


def test_retention_days_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    # C-H-004：AW_TRACE_RETENTION_DAYS 从未接入生产，已移除；保留期与 Settings.retention_days 同源
    monkeypatch.setenv("AW_TRACE_RETENTION_DAYS", "7")
    assert retention_days() == DEFAULT_RETENTION_DAYS
    assert retention_days(Settings(artifacts_dir=Path("."))) == DEFAULT_RETENTION_DAYS
    settings = Settings(artifacts_dir=Path("."), retention_days=5)
    assert retention_days(settings) == 5

    class GeneralRetention:
        retention_days = 9

    assert retention_days(GeneralRetention()) == 9


def test_purge_expired_traces(tmp_path: Path) -> None:
    now = time.time()
    old = tmp_path / ("a" * 32)
    old.mkdir()
    (old / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    os.utime(old / "trace.jsonl", (now - 40 * 86_400, now - 40 * 86_400))
    fresh = tmp_path / ("b" * 32)
    fresh.mkdir()
    (fresh / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    no_trace = tmp_path / ("c" * 32)
    no_trace.mkdir()
    # 非任务目录（非 32 位 hex 命名）即使含 trace.jsonl 也不得被清理
    foreign = tmp_path / "not-a-task-id"
    foreign.mkdir()
    (foreign / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    os.utime(foreign / "trace.jsonl", (now - 40 * 86_400, now - 40 * 86_400))

    removed = purge_expired_traces(tmp_path, days=30, now=now)
    assert removed == [old]
    assert not old.exists()
    assert fresh.exists()
    assert no_trace.exists()
    assert foreign.exists()
    assert purge_expired_traces(tmp_path, days=0, now=now) == []
    assert purge_expired_traces(tmp_path / "missing", days=30, now=now) == []


# ---- 报告 CSP ----


def test_report_csp_middleware_paths() -> None:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/api/v1/tasks/{task_id}/report")
    async def report(task_id: str) -> dict[str, str]:
        return {"task_id": task_id, "markdown": "# r"}

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    client = TestClient(app)
    resp = client.get("/api/v1/tasks/abc123/report")
    assert resp.headers["content-security-policy"] == REPORT_CSP
    assert "img-src 'self' data:" in resp.headers["content-security-policy"]
    assert resp.headers["x-frame-options"] == "DENY"
    for header, expected in (
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("permissions-policy", "geolocation=(), microphone=(), camera=()"),
    ):
        assert resp.headers[header] == expected
    # C-G-003：所有浏览器可达路径都必须有反点击劫持头
    health = client.get("/healthz")
    assert health.headers["content-security-policy"] == APP_CSP
    assert "frame-ancestors 'none'" in health.headers["content-security-policy"]
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["x-content-type-options"] == "nosniff"
    extra = client.get("/api/v1/tasks/abc123/report/extra")
    assert extra.headers["content-security-policy"] == APP_CSP
    assert extra.headers["x-frame-options"] == "DENY"


async def test_report_response_carries_csp(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
            task_id = created.json()["id"]
            resp = await client.get(f"/api/v1/tasks/{task_id}/report")
            assert resp.headers["content-security-policy"] == REPORT_CSP
            health = await client.get("/healthz")
            assert health.headers["content-security-policy"] == APP_CSP
            assert health.headers["x-frame-options"] == "DENY"


# ---- 统计拆分 ----


async def test_stats_separate_egress_from_injections(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
            task_id = created.json()["id"]
            bus = app.state.bus
            await bus.publish(task_id, EventType.EGRESS_BLOCKED, payload={"reason": "egress"})
            await bus.publish(task_id, EventType.INJECTION_BLOCKED, payload={"reason": "role"})
            stats = (await client.get("/api/v1/stats")).json()
            assert stats["injections"] == 1
            assert stats["egress_blocked"] == 1


def test_redaction_key_variants_and_goal_exemption() -> None:
    """AW3-03：带连字符的凭据键被掩码；任务目标字段不做密钥式替换."""
    from agent_workbench.security.redact import redact_storage_payload  # noqa: PLC0415

    digest = "ab" * 32
    goal = f"检查提交 https://github.com/example/repo/commit/{digest} 与摘要 {digest}"
    payload = {
        "goal": goal,
        "x-api-key": "fake-short-key",
        "API-KEY": "fake-upper-key",
        "access-key": "fake-access-key",
        "tokens_used": 3,
    }
    out = redact_storage_payload(payload)
    assert out["goal"] == goal
    assert out["x-api-key"] == "***redacted***"
    assert out["API-KEY"] == "***redacted***"
    assert out["access-key"] == "***redacted***"
    assert out["tokens_used"] == 3
    assert redact_storage_payload("password=hunter2") == "password=***redacted***"


def test_security_middleware_edge_paths() -> None:
    """覆盖非 HTTP scope、非法 content-length、分块超限、限流窗口/桶清理分支."""
    import asyncio  # noqa: PLC0415

    from agent_workbench.security.http import (  # noqa: PLC0415
        BodySizeLimitMiddleware,
        RateLimitMiddleware,
    )

    async def _exercise() -> None:
        called: list[str] = []

        async def downstream(scope, receive, send) -> None:  # type: ignore[no-untyped-def]
            called.append(scope["type"])
            if scope["type"] == "http":
                message = await receive()
                called.append(message["type"])

        headers_mw = SecurityHeadersMiddleware(downstream)
        await headers_mw({"type": "websocket"}, None, None)  # type: ignore[arg-type]
        assert called == ["websocket"]

        body_mw = BodySizeLimitMiddleware(downstream, max_bytes=4)
        messages = iter(
            [
                {"type": "http.request", "body": b"abc"},
                {"type": "http.request", "body": b"def"},
            ]
        )

        async def receive() -> dict[str, object]:
            return next(messages)

        sent: list[dict[str, object]] = []

        async def send(message: dict[str, object]) -> None:
            sent.append(message)

        # 非法 content-length 交由下游；分块累计超限返回 http.disconnect
        scope = {"type": "http", "headers": [(b"content-length", b"abc")]}
        await body_mw(scope, receive, send)  # type: ignore[arg-type]
        assert "http.request" in called
        scope_chunked = {"type": "http", "headers": []}
        messages = iter(
            [
                {"type": "http.request", "body": b"abc"},
                {"type": "http.request", "body": b"def"},
            ]
        )

        async def receive_chunked() -> dict[str, object]:
            return next(messages)

        downstream_results: list[object] = []

        async def downstream_capture(scope, receive, send) -> None:  # type: ignore[no-untyped-def]
            downstream_results.append(await receive())
            downstream_results.append(await receive())

        body_mw2 = BodySizeLimitMiddleware(downstream_capture, max_bytes=4)
        await body_mw2(scope_chunked, receive_chunked, send)  # type: ignore[arg-type]
        assert downstream_results[-1] == {"type": "http.disconnect"}

        # 非 HTTP scope 直接透传
        await body_mw({"type": "lifespan"}, None, None)  # type: ignore[arg-type]

        # 限流：窗口重置 + 桶表超上限清理
        rate = RateLimitMiddleware(downstream, max_requests=1, window_s=60)
        assert rate._hit("1.2.3.4", 100.0) == (True, 0)
        assert rate._hit("1.2.3.4", 101.0)[0] is False
        assert rate._hit("1.2.3.4", 200.0) == (True, 0)  # 新窗口重置
        for index in range(1100):
            rate._hit(f"client-{index}", 300.0)
        # 新窗口触发桶表清理：过期桶被移除，只剩新请求
        assert rate._hit("new-client", 10_000.0) == (True, 0)
        assert len(rate._buckets) == 1

    asyncio.run(_exercise())


def test_retention_helpers_edge_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """保留策略工具：非法 id、缺失根目录、新鲜孤儿目录、无效天数、Windows 前缀."""
    from agent_workbench.security import retention  # noqa: PLC0415

    assert retention_days(type("S", (), {"retention_days": "bad"})()) == 30
    assert retention.remove_task_artifact_dir(tmp_path, "not-a-task") is False
    assert retention.purge_orphan_task_dirs(tmp_path / "missing", set()) == []
    assert retention.purge_expired_traces(tmp_path) == []

    fresh_orphan = tmp_path / ("a" * 32)
    fresh_orphan.mkdir()
    (fresh_orphan / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    current = time.time()
    assert retention.purge_orphan_task_dirs(tmp_path, set(), older_than=current - 30 * 86_400) == []
    assert fresh_orphan.exists()

    real_resolve = Path.resolve

    # The helper must strip the Windows extended-length prefix; feed it that shape
    # explicitly so the case holds on every platform (not only where resolve()
    # happens to return a drive path).
    fake_targets = {
        "win-dir": Path("\\\\?\\C:\\work\\win-root\\win-dir"),
        "win-root": Path("\\\\?\\C:\\work\\win-root"),
        "unc-dir": Path("\\\\?\\UNC\\server\\share\\unc-dir"),
    }

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        return fake_targets.get(self.name) or real_resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    assert str(retention._canonical(Path("win-dir"))) == "C:\\work\\win-root\\win-dir"
    assert str(retention._canonical(Path("win-root"))) == "C:\\work\\win-root"
    # UNC shares keep their leading pair of backslashes.
    assert str(retention._canonical(Path("unc-dir"))) == "\\\\server\\share\\unc-dir"
