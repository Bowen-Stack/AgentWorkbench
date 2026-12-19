"""服务层韧性回归：终态持久化重试与启动失败落库."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.models import EventType, TaskStatus
from agent_workbench.core.models import Task
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        artifacts_dir=tmp_path, checkpoint_db=tmp_path / "ck.db", llm_api_key=None, **overrides
    )


async def test_browser_launch_failure_cleans_each_layer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_workbench.tools.browser import playwright as module  # noqa: PLC0415 -- 可选依赖隔离

    events: list[str] = []

    class FakePlaywright:
        def __init__(self) -> None:
            self.chromium = self

        async def launch(self, **kwargs: object) -> None:
            raise RuntimeError("launch failed")

        async def stop(self) -> None:
            events.append("playwright-stop")

    class FakeStarter:
        async def start(self) -> FakePlaywright:
            return FakePlaywright()

    async def proxy_start() -> str:
        return "http://proxy"

    async def proxy_close() -> None:
        events.append("proxy-close")

    monkeypatch.setattr(module, "async_playwright", FakeStarter)
    browser = module.PlaywrightBrowser()
    monkeypatch.setattr(browser._egress_proxy, "start", proxy_start)
    monkeypatch.setattr(browser._egress_proxy, "close", proxy_close)
    with pytest.raises(RuntimeError, match="launch failed"):
        await browser._ensure()
    assert events == ["playwright-stop", "proxy-close"]
    assert browser._playwright is None
    assert browser._browser is None


async def test_default_trusted_hosts_reject_test_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AW_EXTRA_TRUSTED_HOSTS")
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/healthz")
    assert response.status_code == 400


async def test_terminal_finalize_retries_persistence_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        service = app.state.service
        task = await service.create("t", "g", "run")
        state = service.get(task.id)
        state.set_status(TaskStatus.COMPLETED)
        state.final_output = "done"
        original_save = service._c.repository.save
        attempts = 0

        async def flaky_save(value: State) -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise OSError("database temporarily unavailable")
            await original_save(value)

        monkeypatch.setattr(service._c.repository, "save", flaky_save)
        monkeypatch.setattr("agent_workbench.api.service.asyncio.sleep", _no_sleep)
        await service._finalize(task.id)

        assert attempts == 3
        persisted = await service._c.repository.load(task.id)
        assert persisted is not None
        assert persisted.task.status is TaskStatus.COMPLETED
        assert persisted.final_output == "done"
        assert service._persistence_healthy is True


async def _no_sleep(delay: float) -> None:
    return None


async def test_launch_failure_is_persisted_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        service = app.state.service
        task = await service.create("t", "g", "run")

        def broken_stack(mode: str, task_id: str) -> None:
            raise RuntimeError("provider construction failed")

        monkeypatch.setattr(service, "_build_stack", broken_stack)
        with pytest.raises(RuntimeError, match="provider construction"):
            await service.start(task.id)

        assert service.get(task.id).task.status is TaskStatus.FAILED
        persisted = await service._c.repository.load(task.id)
        assert persisted is not None
        assert persisted.task.status is TaskStatus.FAILED
        assert "provider construction failed" in (persisted.error or "")
        # AW-05：启动失败也发布结束事件，且总线上终态封口
        history = service.bus.history(task.id)
        assert history and history[-1].type is EventType.TASK_FAILED
        assert "provider construction failed" in history[-1].payload["error"]
        assert service.bus.terminal_published(task.id)


async def test_terminal_state_persisted_before_terminal_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AW2-P1-003：终态先落库（原子提交点），再对外发布 TASK_COMPLETED."""
    from agent_workbench.core.models import EventType  # noqa: PLC0415 -- 测试局部依赖

    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        service = app.state.service
        order: list[str] = []
        original_save = service._c.repository.save

        async def spy_save(value: State) -> None:
            if value.task.status is TaskStatus.COMPLETED:
                order.append("persisted")
            await original_save(value)

        original_publish = service.bus.publish

        async def spy_publish(task_id, type, agent=None, payload=None):  # type: ignore[no-untyped-def]
            if type is EventType.TASK_COMPLETED:
                order.append("event")
            return await original_publish(task_id, type, agent=agent, payload=payload)

        monkeypatch.setattr(service._c.repository, "save", spy_save)
        monkeypatch.setattr(service.bus, "publish", spy_publish)
        task = await service.create("t", "g", "run")
        await service.start(task.id)
        await service.runners[task.id]

        assert "persisted" in order and "event" in order
        assert order.index("persisted") < order.index("event")


async def test_terminal_commit_failure_marks_not_ready_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """提交点落库耗尽重试：终态事件仍发布，readyz 置 not-ready，恢复后自动转好."""
    from agent_workbench.core.models import EventType  # noqa: PLC0415 -- 测试局部依赖

    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        service = app.state.service
        task = await service.create("t", "g", "run")
        await service.start(task.id)
        original_save = service._c.repository.save

        async def broken_save(value: State) -> None:
            raise OSError("database down")

        monkeypatch.setattr(service._c.repository, "save", broken_save)
        monkeypatch.setattr("agent_workbench.api.service.asyncio.sleep", _no_sleep)
        state = await service.runners[task.id]

        assert state.task.status is TaskStatus.COMPLETED  # 内存终态不受落库失败影响
        assert any(e.type is EventType.TASK_COMPLETED for e in service.bus.history(task.id))
        assert service._persistence_healthy is False
        report = await service.readyz()
        assert report["status"] == "not_ready"
        assert report["checks"]["task_persistence"] is False

        monkeypatch.setattr(service._c.repository, "save", original_save)
        await service._finalize(task.id)
        assert service._persistence_healthy is True
        persisted = await service._c.repository.load(task.id)
        assert persisted is not None and persisted.task.status is TaskStatus.COMPLETED


async def test_resume_launch_failure_returns_503_and_emits_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AW3-06：续跑初始化失败不卡在 RUNNING；落 FAILED + 结束事件，接口明确报错."""
    from agent_workbench.memory.persistence import TaskRepository  # noqa: PLC0415

    settings = _settings(tmp_path)
    repo = TaskRepository(settings.state_db)
    state = State(task=Task(title="t", goal="g", mode="run"))
    state.set_status(TaskStatus.RUNNING)
    await repo.save(state)
    tid = state.task.id

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        service = app.state.service

        def broken_stack(mode: str, task_id: str) -> None:
            raise RuntimeError("provider init failed")

        monkeypatch.setattr(service, "_build_stack", broken_stack)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(f"/api/v1/tasks/{tid}/resume")
            assert resp.status_code == 503
            assert "provider init failed" in resp.json()["detail"]
            assert service.get(tid).task.status is TaskStatus.FAILED
            history = service.bus.history(tid)
            assert history and history[-1].type is EventType.TASK_FAILED
            assert service.bus.terminal_published(tid)
            assert (await client.get(f"/api/v1/tasks/{tid}")).json()["status"] == "failed"
            # 任务不再卡在运行中：终态任务可删除
            assert (await client.delete(f"/api/v1/tasks/{tid}")).status_code == 200


async def test_queued_cancel_emits_terminal_event(tmp_path: Path) -> None:
    """AW-05：并发槽排队阶段被用户取消也要发布 task.cancelled 结束事件."""
    import asyncio  # noqa: PLC0415

    class _BlockingProvider(MockProvider):
        def __init__(self) -> None:
            super().__init__()
            self.started = asyncio.Event()

        async def generate(self, messages, tools=None):  # type: ignore[no-untyped-def]
            self.started.set()
            await asyncio.Event().wait()
            return await super().generate(messages, tools)

        async def generate_stream(self, messages, tools=None, on_chunk=None):  # type: ignore[no-untyped-def]
            self.started.set()
            await asyncio.Event().wait()
            return await super().generate_stream(messages, tools, on_chunk)

    app = create_app(_settings(tmp_path, max_concurrent_tasks=1))
    provider = _BlockingProvider()
    app.state.container.provider_factory = lambda s, m: provider
    async with app.router.lifespan_context(app):
        service = app.state.service
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = await service.create("t1", "g", "run")
            await service.start(first.id)
            async with asyncio.timeout(5):
                await provider.started.wait()

            second = await service.create("t2", "g", "run")
            await service.start(second.id)
            assert service.get(second.id).task.status is TaskStatus.RUNNING
            assert (await client.post(f"/api/v1/tasks/{second.id}/cancel")).status_code == 202

            async def _done() -> bool:
                return (
                    service.get(second.id).task.status is TaskStatus.CANCELLED
                    and bool(service.bus.history(second.id))
                    and service.bus.history(second.id)[-1].type is EventType.TASK_CANCELLED
                )

            async with asyncio.timeout(5):
                while not await _done():  # noqa: ASYNC110 -- poll real async transition
                    await asyncio.sleep(0.02)
            history = service.bus.history(second.id)
            assert history[-1].type is EventType.TASK_CANCELLED
            assert service.bus.terminal_published(second.id)
            await service.bus.flush()
            assert service._pending_terminal == {}
            stored = await app.state.container.event_store.load(second.id)
            assert stored and stored[-1].type is EventType.TASK_CANCELLED


async def test_shutdown_awaits_periodic_gc_task(tmp_path: Path) -> None:
    """AW3-23：关停时取消周期清理任务并等待其退出（包括取消收尾）."""
    import asyncio  # noqa: PLC0415

    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        service = app.state.service
        cleaned_up = asyncio.Event()

        async def slow_gc() -> None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(0.02)
                cleaned_up.set()

        service._gc_task = asyncio.create_task(slow_gc())
        await asyncio.sleep(0)
        await service.stop_gc()
        assert cleaned_up.is_set()
        assert service._gc_task is None
