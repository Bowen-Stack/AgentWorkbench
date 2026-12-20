"""API 契约测试：任务 CRUD + 启动 + SSE 回放（Last-Event-ID / after）."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
from pydantic import SecretStr

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.approval import _PendingApproval
from agent_workbench.core.models import (
    TERMINAL_TASK_STATUSES,
    ApprovalRequest,
    TaskStatus,
    ToolCall,
)
from tests.helpers import wait_until


async def test_task_lifecycle_and_sse_replay(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/healthz")).json() == {"status": "ok"}

            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "跑通循环"})
            assert created.status_code == 201
            task_id = created.json()["id"]

            started = await client.post(f"/api/v1/tasks/{task_id}/start")
            assert started.status_code == 200
            conflict = await client.post(f"/api/v1/tasks/{task_id}/start")
            assert conflict.status_code == 409

            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
            assert state.task.status is TaskStatus.COMPLETED

            report = await client.get(f"/api/v1/tasks/{task_id}/report")
            assert report.status_code == 200
            assert report.json()["markdown"]

            async with client.stream(
                "GET", f"/api/v1/tasks/{task_id}/events", params={"after": 0}
            ) as response:
                assert response.headers["content-type"].startswith("text/event-stream")
                body = "".join([chunk async for chunk in response.aiter_text()])
            assert "event: task.completed" in body
            assert "event: tool.called" in body

            async with client.stream(
                "GET", f"/api/v1/tasks/{task_id}/events", headers={"Last-Event-ID": "999"}
            ) as response:
                body = "".join([chunk async for chunk in response.aiter_text()])
            assert "task.completed" not in body

            assert (await client.get("/api/v1/tasks")).json()[0]["id"] == task_id
            assert (await client.get("/api/v1/tasks/missing")).status_code == 404

            stats = (await client.get("/api/v1/stats")).json()
            assert stats["tasks"] >= 1
            assert stats["completed"] >= 1
            assert stats["events"] > 0
            assert stats["tool_calls"] >= 1
            assert stats["per_agent"]["supervisor"]["steps"] >= 1
            assert stats["budget_tokens"] > 0
            # 运行模式标记（供前端模拟模式提示条；不含密钥）
            assert stats["mock_llm"] is True
            assert stats["browser_mode"] == "fake"
            assert stats["sandbox_mode"] == "docker"
            assert stats["approval_timeout_s"] == 300
            assert "api_key" not in stats and "llm_api_key" not in stats


async def test_oversized_goal_rejected(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/api/v1/tasks", json={"title": "t", "goal": "x" * 2_000_000})
            assert resp.status_code == 422


async def test_body_over_4mb_rejected_with_413(tmp_path: Path) -> None:
    """SEC：超过 4MB 的请求体在进入路由前被 body 大小中间件拒绝（413）."""
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            huge = "x" * (5 * 1_048_576)  # 5 MiB
            resp = await client.post("/api/v1/tasks", json={"title": "t", "goal": huge})
            assert resp.status_code == 413


async def test_concurrent_start_creates_single_runner(tmp_path: Path) -> None:
    """C-H-001：并发 start 只允许一个 200，且只创建一个 runner."""
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
            task_id = created.json()["id"]
            responses = await asyncio.gather(
                client.post(f"/api/v1/tasks/{task_id}/start"),
                client.post(f"/api/v1/tasks/{task_id}/start"),
                client.post(f"/api/v1/tasks/{task_id}/start"),
            )
            assert sorted(response.status_code for response in responses) == [200, 409, 409]
            assert len(app.state.service.runners) == 1

            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
            assert state.task.status is TaskStatus.COMPLETED


async def test_delete_releases_per_task_locks(tmp_path: Path) -> None:
    """C-H-005：删除终态任务后 per-task 锁不再被强引用."""
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for index in range(3):
                created = await client.post(
                    "/api/v1/tasks", json={"title": f"t{index}", "goal": "g"}
                )
                task_id = created.json()["id"]
                await client.post(f"/api/v1/tasks/{task_id}/start")
                state = app.state.states[task_id]
                await wait_until(lambda s=state: s.task.status is TaskStatus.COMPLETED)
                assert (await client.delete(f"/api/v1/tasks/{task_id}")).status_code == 200
            assert app.state.service._task_locks == {}
            assert app.state.service._user_cancelled == set()
            assert app.state.service._resuming == set()


async def test_invalid_event_cursor_returns_400(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
            task_id = created.json()["id"]

            bad_header = await client.get(
                f"/api/v1/tasks/{task_id}/events", headers={"Last-Event-ID": "abc"}
            )
            assert bad_header.status_code == 400

            negative_after = await client.get(
                f"/api/v1/tasks/{task_id}/events", params={"after": -1}
            )
            assert negative_after.status_code == 400

            negative_header = await client.get(
                f"/api/v1/tasks/{task_id}/events", headers={"Last-Event-ID": "-3"}
            )
            assert negative_header.status_code == 400


async def test_research_mode_and_approve_404(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/v1/tasks",
                json={"title": "t", "goal": "调研趋势", "mode": "research"},
            )
            task_id = created.json()["id"]
            assert created.json()["mode"] == "research"
            await client.post(f"/api/v1/tasks/{task_id}/start")

            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
            assert state.task.status is TaskStatus.COMPLETED
            assert len(state.results) == 2

            report = await client.get(f"/api/v1/tasks/{task_id}/report")
            assert "报告" in report.json()["markdown"]

            rejected = await client.post(
                f"/api/v1/tasks/{task_id}/approve",
                json={"approvalId": "missing", "decision": "approve"},
            )
            assert rejected.status_code == 404


async def test_delete_and_pagination(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ids = []
            for index in range(3):
                created = await client.post(
                    "/api/v1/tasks", json={"title": f"t{index}", "goal": "g"}
                )
                ids.append(created.json()["id"])
            await client.post(f"/api/v1/tasks/{ids[0]}/start")
            state = app.state.states[ids[0]]
            await wait_until(lambda: state.task.status is TaskStatus.COMPLETED)
            assert state.task.status is TaskStatus.COMPLETED

            # 分页 + 过滤
            assert len((await client.get("/api/v1/tasks")).json()) == 3
            page = (await client.get("/api/v1/tasks", params={"limit": 2})).json()
            assert [t["id"] for t in page] == ids[:2]
            rest = (await client.get("/api/v1/tasks", params={"limit": 2, "offset": 2})).json()
            assert [t["id"] for t in rest] == ids[2:]
            done = (await client.get("/api/v1/tasks", params={"status": "completed"})).json()
            assert [t["id"] for t in done] == [ids[0]]
            assert (await client.get("/api/v1/tasks", params={"limit": 0})).status_code == 422
            assert (await client.get("/api/v1/tasks", params={"offset": -1})).status_code == 422

            # 删除：终态与待启动可删；产物目录与 DB 行一并清除
            deleted = await client.delete(f"/api/v1/tasks/{ids[0]}")
            assert deleted.status_code == 200
            assert deleted.json()["status"] == "deleted"
            assert (await client.get(f"/api/v1/tasks/{ids[0]}")).status_code == 404
            assert not (tmp_path / ids[0]).exists()  # 产物目录随任务删除
            assert (await client.delete(f"/api/v1/tasks/{ids[1]}")).status_code == 200
            assert (await client.delete("/api/v1/tasks/missing")).status_code == 404
            container = app.state.container
            assert await container.repository.load(ids[0]) is None
            assert await container.event_store.load(ids[0]) == []
            stats = (await client.get("/api/v1/stats")).json()
            assert stats["tasks"] == 1
            assert stats["completed"] == 0


async def test_livez_and_readyz(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/livez")).json() == {"status": "ok"}
            ready = await client.get("/readyz")
            assert ready.status_code == 200
            body = ready.json()
            assert body["status"] == "ready"
            assert body["checks"]["db_writable"] is True
            assert body["checks"]["bus_writer"]["alive"] is True

            # 故障注入：writer 死亡 → /readyz 503，/livez 仍存活
            writer = app.state.bus._writer_task
            assert writer is not None
            writer.cancel()
            await asyncio.sleep(0)
            not_ready = await client.get("/readyz")
            assert not_ready.status_code == 503
            assert not_ready.json()["checks"]["bus_writer"]["alive"] is False
            assert (await client.get("/livez")).status_code == 200


async def test_result_and_trace_endpoints(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/api/v1/tasks", json={"title": "t", "goal": "g", "mode": "research"}
            )
            task_id = created.json()["id"]
            await client.post(f"/api/v1/tasks/{task_id}/start")
            state = app.state.states[task_id]
            await wait_until(lambda: state.task.status in TERMINAL_TASK_STATUSES)
            assert state.task.status is TaskStatus.COMPLETED

            result = await client.get(f"/api/v1/tasks/{task_id}/result")
            assert result.status_code == 200
            body = result.json()
            assert body["markdown"]
            assert len(body["results"]) == 2
            assert body["review"] is not None
            assert isinstance(body["artifacts"], list)
            assert any(str(path).endswith("s1.json") for path in body["artifacts"])
            # 质量轴随 result 端点暴露（默认评审通过的 mock 脚本）
            assert body["quality_status"] == "passed"

            await app.state.bus.flush()
            trace = await client.get(f"/api/v1/tasks/{task_id}/trace")
            assert trace.status_code == 200
            assert trace.headers["content-type"].startswith("application/x-ndjson")
            lines = [json.loads(line) for line in trace.text.splitlines()]
            assert lines[-1]["type"] == "task.completed"
            assert any("tokens_used" in e["payload"] for e in lines)

            missing = await client.get("/api/v1/tasks/missing/result")
            assert missing.status_code == 404


async def test_task_mutation_rate_limit_returns_429(tmp_path: Path) -> None:
    """任务创建/启动/恢复接口按客户端限流：超限 429 + Retry-After，且仍带安全头."""
    app = create_app(
        Settings(
            artifacts_dir=tmp_path,
            checkpoint_db=tmp_path / "ck.db",
            llm_api_key=None,
            rate_limit_per_minute=2,
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.post("/api/v1/tasks", json={"title": "t1", "goal": "g"})
            second = await client.post("/api/v1/tasks", json={"title": "t2", "goal": "g"})
            third = await client.post("/api/v1/tasks", json={"title": "t3", "goal": "g"})
            assert first.status_code == 201
            assert second.status_code == 201
            assert third.status_code == 429
            assert int(third.headers["retry-after"]) >= 1
            assert "content-security-policy" in third.headers
            assert third.headers["x-request-id"]
            # 读接口不占任务变更限额
            assert (await client.get("/api/v1/tasks")).status_code == 200


async def test_approval_operator_is_server_derived_not_client_supplied(tmp_path: Path) -> None:
    """审批 operator 只能来自服务端认证主体，请求体伪造 operator 直接 422."""
    settings = Settings(
        artifacts_dir=tmp_path,
        checkpoint_db=tmp_path / "ck.db",
        llm_api_key=None,
        api_key=SecretStr("test-api-key"),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {"x-api-key": "test-api-key"}
            created = await client.post(
                "/api/v1/tasks", headers=headers, json={"title": "t", "goal": "g"}
            )
            task_id = created.json()["id"]

            spoofed = await client.post(
                f"/api/v1/tasks/{task_id}/approve",
                headers=headers,
                json={"approvalId": "x", "decision": "approve", "operator": "admin"},
            )
            assert spoofed.status_code == 422

            gate = app.state.gate
            app.state.states[task_id].set_status(TaskStatus.RUNNING)
            request = ApprovalRequest(
                task_id=task_id, tool_call=ToolCall(name="shell.exec", arguments={})
            )
            gate._pending[request.id] = _PendingApproval(
                task_id, request, asyncio.get_running_loop().create_future()
            )
            gate._deadlines[request.id] = time.monotonic() + 60
            ok = await client.post(
                f"/api/v1/tasks/{task_id}/approve",
                headers=headers,
                json={"approvalId": request.id, "decision": "approve"},
            )
            assert ok.status_code == 200
            # operator 由 API key 认证面推导，而不是请求体
            assert gate._operators[request.id] == "api-key"


async def test_unknown_api_get_returns_json_404_not_spa(tmp_path: Path) -> None:
    app = create_app(
        Settings(artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for path in ("/api/v1/does-not-exist", "/api/unknown"):
                resp = await client.get(path)
                assert resp.status_code == 404
                assert resp.headers["content-type"].startswith("application/json")
                assert resp.json() == {"detail": "Not Found"}
