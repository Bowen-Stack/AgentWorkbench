"""TaskService：任务生命周期的唯一业务入口，路由只做 HTTP 适配.

创建 / 启动 / 子任务完成 / 终态都写任务仓库；runner 被取消视为
interrupted（可 resume）；resume 从仓库加载 plan/results，跳过已完成子任务。
统计走总线增量计数器；任务支持删除与分页；SSE 回放超出内存窗口读 EventStore。
gc 按保留天数清理终态任务（DB 行 + 产物目录），供 CLI gc 命令调用。
TimedProvider 透明计量每次 LLM 调用延迟/tokens，/stats 暴露明细与成本估算。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar

import structlog
from pydantic import BaseModel

from agent_workbench import __version__
from agent_workbench.agents.coder import Coder
from agent_workbench.agents.custom import (
    agent_ref,
    compose_custom_system_prompt,
    custom_pre_messages,
    effective_settings,
    make_persist_callback,
    memory_store_for,
    resolve_model_provider,
)
from agent_workbench.agents.researcher import Researcher
from agent_workbench.agents.reviewer import Reviewer
from agent_workbench.agents.supervisor import Supervisor
from agent_workbench.api.agent_service import AgentValidationError
from agent_workbench.config import Settings
from agent_workbench.core.errors import RetryableTaskError
from agent_workbench.core.loop import Orchestrator
from agent_workbench.core.models import (
    DEFAULT_OWNER_ID,
    TERMINAL_TASK_STATUSES,
    AgentEvent,
    AgentPhase,
    AgentSnapshot,
    EventType,
    LLMResponse,
    Message,
    QualityStatus,
    Result,
    StreamChunk,
    Task,
    TaskStatus,
    WorkRole,
    utcnow,
)
from agent_workbench.core.scheduler import Scheduler
from agent_workbench.core.state import State
from agent_workbench.llm.provider import LLMProvider
from agent_workbench.memory.longterm import LongTermMemory
from agent_workbench.observability.metrics import LLMMetrics, process_memory_bytes
from agent_workbench.security.redact import redact_event_payload
from agent_workbench.security.retention import (
    purge_expired_replay_records,
    purge_orphan_task_dirs,
    remove_task_artifact_dir,
)

if TYPE_CHECKING:
    from agent_workbench.api.container import AppContainer
    from agent_workbench.core.bus import MessageBus
    from agent_workbench.memory.longterm import LongTermMemory

logger = structlog.get_logger()

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_FINALIZE_ATTEMPTS = 3


def _prom_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


_TASK_ID_RE = re.compile(r"[0-9a-f]{32}")
# 与 AgentMemoryConfig.namespace 同一约束：只接受小写字母/数字/下划线/连字符标签，
# 拒绝 "agent:..." 等带前缀的内部命名空间，管理接口仅通过 memory_store_for 映射。
_MEMORY_NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_TRACE_TAIL_CHUNK = 65536


def _trace_max_seq(path: Path) -> int:
    """从 trace.jsonl 尾部向前读取最大 seq（容忍末尾半行/损坏行）."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            position = fh.tell()
            buffer = b""
            while position > 0:
                size = min(_TRACE_TAIL_CHUNK, position)
                position -= size
                fh.seek(position)
                buffer = fh.read(size) + buffer
                lines = buffer.splitlines()
                candidates = lines if position == 0 else lines[1:]
                for line in reversed(candidates):
                    if not line.strip():
                        continue
                    try:
                        payload = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    seq = payload.get("seq") if isinstance(payload, dict) else None
                    if isinstance(seq, int):
                        return seq
                buffer = lines[0] if position > 0 and lines else b""
    except OSError:
        return 0
    return 0


class TimedProvider(LLMProvider):
    """透明计量每次 LLM 调用的延迟与 tokens，不改变协议行为.

    生命周期仍归容器：aclose 沿用基类 no-op，不关闭被包装的客户端。
    generate_structured 的协议返回不含 token 数，按 0 记录（延迟仍计量）。
    """

    def __init__(
        self,
        inner: LLMProvider,
        task_id: str,
        metrics: LLMMetrics,
        *,
        model: str = "",
    ) -> None:
        self._inner = inner
        self._task_id = task_id
        self._metrics = metrics
        self._model = model

    def _record(self, started: float, response: LLMResponse) -> None:
        self._metrics.record(
            self._task_id,
            int((time.perf_counter() - started) * 1000),
            response.tokens,
            model=self._model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        started = time.perf_counter()
        response = await self._inner.generate(messages, tools)
        self._record(started, response)
        return response

    async def generate_stream(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        on_chunk: Callable[[StreamChunk], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        """委托内层真流式实现，同时保持与非流式路径一致的计时/计量."""
        started = time.perf_counter()
        response = await self._inner.generate_stream(messages, tools, on_chunk)
        self._record(started, response)
        return response

    async def generate_structured(self, messages: list[Message], schema: type[_ModelT]) -> _ModelT:
        started = time.perf_counter()
        result = await self._inner.generate_structured(messages, schema)
        self._metrics.record(
            self._task_id,
            int((time.perf_counter() - started) * 1000),
            0,
            model=self._model,
        )
        return result


class TaskNotFound(Exception):
    """任务（或报告）不存在；路由映射为 404."""


class TaskConflict(Exception):
    """状态冲突（已启动 / 未在运行 / 不可 resume）；路由映射为 409."""


class TaskLaunchError(RuntimeError):
    """任务启动/续跑初始化失败；任务已落 FAILED 并发布结束事件，路由映射为 503."""


class MemoryNamespaceError(ValueError):
    """长期记忆命名空间非法或未被任何 Agent 定义使用；路由映射为 422."""


class TaskService:
    def __init__(self, container: AppContainer) -> None:
        self._c = container
        self.states: dict[str, State] = {}
        self.runners: dict[str, asyncio.Task[State]] = {}
        self._finalizers: set[asyncio.Task[None]] = set()
        # 终态收尾连续失败会反映到 readyz；成功落库后自动恢复。
        self._persistence_healthy = True
        # M10：resume 在检查与置状态之间有 await，用集合串行化并发调用，杜绝双启动
        self._resuming: set[str] = set()
        # L25：用户主动取消的任务 id；主动取消应落 CANCELLED（终态），
        # 而进程关闭/崩溃导致的 runner 取消才落 INTERRUPTED（可 resume）。
        self._user_cancelled: set[str] = set()
        # per-task 锁串行化 checkpoint + repository 写，防止并发 seq 碰撞
        self._task_locks: dict[str, asyncio.Lock] = {}
        # 全局任务并发槽：超出的 runner 在此排队，避免慢模型下无限派生协程拖垮进程
        self._run_slots = asyncio.Semaphore(container.settings.max_concurrent_tasks)
        # H3：周期 gc 任务句柄（startup 启动，shutdown 取消并等待）
        self._gc_task: asyncio.Task[None] | None = None
        # runner 结束后由 finalize 落盘后补发的终态事件（排队取消 / 异常逃逸）
        self._pending_terminal: dict[str, tuple[EventType, dict[str, Any]]] = {}
        # 每个任务创建的自定义模型 provider（任务结束/启动失败时关闭，不关闭共享实例）
        self._task_providers: dict[str, list[LLMProvider]] = {}
        # 等待全局并发槽的任务（排队数）与累计等待时间（平均等待时间指标）
        self._queued: dict[str, float] = {}
        self._queue_wait_total_s = 0.0
        self._queue_wait_count = 0

    @property
    def bus(self) -> MessageBus:
        return self._c.bus

    # ---- 启动恢复 ----

    async def load_persisted(self) -> None:
        """加载任务与事件历史；未到终态的任务标记为 interrupted."""
        interrupted = await self._c.repository.mark_interrupted()
        for loaded in await self._c.repository.load_all():
            state = loaded
            if loaded.task.status is TaskStatus.INTERRUPTED:
                # 中断任务用完整 checkpoint 补齐执行内容，避免重启后查询视图与恢复视图不一致
                state = await self._resolve_resume_state(loaded)
                state.phase = AgentPhase.PENDING
            self.states[state.task.id] = state
        # 上次删除中途失败可能留下孤儿记录，启动时按任务表清理
        known_task_ids = set(self.states)
        await self._c.repository.delete_orphan_approvals()
        orphan_events = await self._c.event_store.delete_orphans(known_task_ids)
        orphan_checkpoints = await self._c.checkpoint.delete_orphans(known_task_ids)
        if orphan_events or orphan_checkpoints:
            logger.info(
                "startup cleaned orphan records",
                events=len(orphan_events),
                checkpoints=len(orphan_checkpoints),
            )
        # 启动只加载每任务最近一段事件窗口；累计计数用数据库聚合查询得到
        per_task, totals, per_task_agents = await self._c.event_store.aggregate_counters()
        self.bus.load_aggregates(per_task, totals, per_task_agents)
        history = await self._c.event_store.load_all(limit_per_task=self._c.settings.history_limit)
        for task_id, events in history.items():
            self.bus.load_history(
                task_id,
                events,
                counters=per_task.get(task_id),
                agent_counters=per_task_agents.get(task_id),
            )
        # 序号取事件库与 trace.jsonl 两者的最大值，避免崩溃造成的序号错位
        for task_id, state in self.states.items():
            self.bus.set_run(task_id, state.task.run)
            if _TASK_ID_RE.fullmatch(task_id):
                trace_seq = await asyncio.to_thread(
                    _trace_max_seq, self._c.settings.artifacts_dir / task_id / "trace.jsonl"
                )
                if trace_seq:
                    self.bus.set_seq(task_id, trace_seq)
        if interrupted:
            logger.info("tasks marked interrupted on startup", task_ids=interrupted)

    # ---- 查询 ----

    def get(self, task_id: str, owner_id: str | None = None) -> State:
        """按 id 取任务状态；owner_id 非空时校验归属，越权与不存在同样报 404."""
        state = self.states.get(task_id)
        if state is None or (owner_id is not None and state.task.owner_id != owner_id):
            raise TaskNotFound("task not found")
        return state

    async def list_tasks(  # noqa: PLR0913, PLR0917 -- 列表过滤参数
        self,
        limit: int = 50,
        offset: int = 0,
        status: TaskStatus | None = None,
        mode: Literal["run", "research"] | None = None,
        sort: Literal["created_asc", "created_desc"] = "created_asc",
        owner_id: str | None = None,
    ) -> list[Task]:
        """分页 + 服务端过滤（状态/模式/归属）+ 排序，保证跨页筛选结果稳定."""
        states = sorted(
            (s for s in self.states.values() if owner_id is None or s.task.owner_id == owner_id),
            key=lambda s: (s.task.created_at, s.task.id),
            reverse=sort == "created_desc",
        )
        tasks = [
            s.task
            for s in states
            if (status is None or s.task.status is status) and (mode is None or s.task.mode == mode)
        ]
        return tasks[offset : offset + limit]

    def is_running(self, task_id: str) -> bool:
        runner = self.runners.get(task_id)
        return runner is not None and not runner.done()

    def report(self, task_id: str, owner_id: str | None = None) -> str:
        state = self.get(task_id, owner_id)
        if state.final_output is None:
            raise TaskNotFound("report not ready")
        return state.final_output

    def result(self, task_id: str, owner_id: str | None = None) -> dict[str, Any]:
        """报告 + 评审记录 + 子任务结果（含引用）+ 产物清单一次取回."""
        state = self.get(task_id, owner_id)
        artifacts = list(
            dict.fromkeys(
                [
                    *state.artifacts,
                    *(path for result in state.results for path in result.artifacts),
                ]
            )
        )
        return {
            "task_id": task_id,
            "status": state.task.status.value,
            # 双轴：质量结论独立暴露，前端/评测不再从 status 反推
            "quality_status": state.task.quality_status.value,
            "markdown": state.final_output,
            "review": state.review.model_dump() if state.review is not None else None,
            "results": [r.model_dump() for r in state.results],
            "artifacts": artifacts,
        }

    def trace(self, task_id: str, owner_id: str | None = None) -> Path:
        """审计轨迹下载入口（脱敏后的落盘版本）."""
        self.get(task_id, owner_id)
        path = self._c.settings.artifacts_dir / task_id / "trace.jsonl"
        if not path.is_file():
            raise TaskNotFound("trace not found")
        return path

    async def replay(
        self,
        task_id: str,
        after_seq: int,
        run: int | None = None,
        owner_id: str | None = None,
    ) -> list[AgentEvent]:
        """SSE 回放——内存窗口足够走内存，否则读 EventStore（全量来源）.

        落库经 writer 协程异步执行，可能滞后于内存；合并两路并按 seq 去重，
        保证「已发布但尚未落库」的事件不丢。`run` 非空时只返回该次运行的事件，
        客户端可忽略历史中旧运行的终态事件。
        """
        self.get(task_id, owner_id)
        retained = self.bus.history(task_id, run=run)
        if retained and after_seq >= retained[0].seq - 1:
            return self.bus.events_after(task_id, after_seq, run=run)
        events = await self._c.event_store.load_after(task_id, after_seq)
        if run is not None:
            events = [e for e in events if e.run == run]
        seen = {e.seq for e in events}
        events.extend(
            e for e in self.bus.events_after(task_id, after_seq, run=run) if e.seq not in seen
        )
        events.sort(key=lambda e: e.seq)
        return events

    _DELETABLE_STATUSES = frozenset(
        {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
            TaskStatus.INTERRUPTED,
            TaskStatus.PENDING,
        }
    )

    async def delete(self, task_id: str, owner_id: str | None = None) -> None:
        """删除任务——DB 行（任务/事件/checkpoint）+ 产物目录 + 长期记忆 + 内存状态.

        允许删除终态、已中断（确认无活跃 runner）和待启动任务；产物目录只在
        确认位于产物根目录下时删除，防止路径异常误删。
        """
        state = self.get(task_id, owner_id)
        if state.task.status not in self._DELETABLE_STATUSES:
            raise TaskConflict("task is running and cannot be deleted")
        runner = self.runners.get(task_id)
        if runner is not None and not runner.done():
            raise TaskConflict("task is running")
        # 先排空收尾落盘与 writer 队列，避免迟到的异步写入复活已删除的行
        await asyncio.sleep(0)  # 让刚结束 runner 的 done 回调（创建 finalizer）先运行
        if self._finalizers:
            await asyncio.gather(*tuple(self._finalizers), return_exceptions=True)
        if self.bus.writer_alive:
            await self.bus.flush()
        await self._c.repository.delete(task_id)
        await self._c.event_store.delete(task_id)
        await self._c.checkpoint.delete(task_id)
        await self._close_task_providers(task_id)
        await self._memory_base_for(state.task.owner_id).forget_task(task_id)
        await asyncio.to_thread(remove_task_artifact_dir, self._c.settings.artifacts_dir, task_id)
        self._c.gate.cleanup_task(task_id)
        self.bus.forget(task_id)
        self._c.llm_metrics.forget(task_id)
        self.states.pop(task_id, None)
        self.runners.pop(task_id, None)
        self._task_locks.pop(task_id, None)
        self._resuming.discard(task_id)
        self._user_cancelled.discard(task_id)

    async def gc(self, retention_days: int | None = None) -> dict[str, Any]:
        """清理超过保留期的终态任务（DB 行 + 产物目录）.

        缺省保留期取 AW_RETENTION_DAYS（默认 30 天）；CLI `agent-workbench gc`
        直接调用本方法。只删除 32 位 hex 命名的任务目录，不触碰 eval/ 等
        其他产物；未到终态的任务永不清理。
        """
        days = self._c.settings.retention_days if retention_days is None else retention_days
        cutoff = utcnow() - timedelta(days=days)
        removed: list[str] = []
        for task_id, state in list(self.states.items()):
            if state.task.status not in TERMINAL_TASK_STATUSES:
                continue
            if state.task.updated_at >= cutoff:
                continue
            await self.delete(task_id)
            removed.append(task_id)
        # 孤儿产物目录（任务记录已不存在）与过期记忆条目也纳入周期清理
        orphans = await asyncio.to_thread(
            purge_orphan_task_dirs,
            self._c.settings.artifacts_dir,
            set(self.states),
            older_than=cutoff.timestamp(),
        )
        if orphans:
            logger.info("periodic gc removed orphan artifact dirs", dirs=[p.name for p in orphans])
        purged = await self._c.longterm_memory.purge_expired()
        if purged:
            logger.info("periodic gc removed expired memory items", count=purged)
        replay_purged = await asyncio.to_thread(
            purge_expired_replay_records,
            self._c.settings.llm_replay_file,
            self._c.settings.replay_retention_days,
        )
        if replay_purged:
            logger.info("periodic gc removed expired replay records", count=replay_purged)
        return {
            "removed": removed,
            "retention_days": days,
            "replay_purged": replay_purged,
        }

    async def readyz(self) -> dict[str, Any]:
        """依赖就绪 = DB 可写 + 总线 writer 存活；失败经 /readyz 503 暴露."""
        db_writable = await self._c.repository.writable()
        writer = self.bus.health()
        ready = db_writable and bool(writer["ready"]) and self._persistence_healthy
        return {
            "status": "ready" if ready else "not_ready",
            "version": __version__,
            "checks": {
                "db_writable": db_writable,
                "bus_writer": writer,
                "task_persistence": self._persistence_healthy,
            },
        }

    # ---- 生命周期 ----

    async def create(  # noqa: PLR0913 -- 任务创建参数含可选 Agent 选择
        self,
        title: str,
        goal: str,
        mode: Literal["run", "research"],
        *,
        agent_id: str | None = None,
        agent_version: int | None = None,
        role_agents: dict[WorkRole, tuple[str, int | None]] | None = None,
        owner_id: str = DEFAULT_OWNER_ID,
    ) -> Task:
        task = Task(title=title, goal=goal, mode=mode, owner_id=owner_id)
        if mode == "run":
            if role_agents:
                raise AgentValidationError("role_agents is only supported in research mode")
            if agent_id is not None:
                task.agent = await self._c.agent_service.resolve_snapshot(
                    agent_id, agent_version, owner_id
                )
        else:
            if agent_id is not None or agent_version is not None:
                raise AgentValidationError(
                    "agent_id is only supported in run mode; use role_agents in research mode"
                )
            for role, (definition_id, version) in (role_agents or {}).items():
                snapshot = await self._c.agent_service.resolve_snapshot(
                    definition_id, version, owner_id
                )
                task.role_agents[role] = snapshot
        state = State(task=task)
        self.states[task.id] = state
        await self._c.repository.save(state)
        return state.task

    def running_agent_ids(self) -> set[str]:
        """当前被运行中任务引用的 Agent 定义 id（删除保护）."""
        ids: set[str] = set()
        for task_id, runner in self.runners.items():
            if runner is None or runner.done():
                continue
            state = self.states.get(task_id)
            if state is None:
                continue
            if state.task.agent is not None:
                ids.add(state.task.agent.definition_id)
            for snapshot in state.task.role_agents.values():
                ids.add(snapshot.definition_id)
        return ids

    async def start(self, task_id: str, owner_id: str | None = None) -> Task:
        lock = self._task_locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            state = self.get(task_id, owner_id)
            if state.task.status is not TaskStatus.PENDING:
                raise TaskConflict("task already started")
            # Own the transition before the first await: a second caller sees RUNNING.
            state.set_status(TaskStatus.RUNNING)
            state.task.run = self.bus.begin_run(task_id)
            try:
                await self._c.repository.save(state)
                structlog.contextvars.bind_contextvars(task_id=task_id)
                self._launch(state)
            except Exception as exc:
                await self._fail_launch(state, exc)
                raise TaskLaunchError(f"task launch failed: {type(exc).__name__}: {exc}") from exc
            return state.task

    def active_task_ids(self) -> frozenset[str]:
        """当前确有活跃 runner 的任务 id（供审批恢复判断）."""
        return frozenset(tid for tid in self.runners if self.is_running(tid))

    async def resume(self, task_id: str, owner_id: str | None = None) -> Task:
        """从仓库加载 plan/results，只续跑未完成的子任务."""
        # M10：并发调用串行化——若已在续跑中则直接冲突，避免第二个 runner 覆盖
        if task_id in self._resuming:
            raise TaskConflict("task resume already in progress")
        self._resuming.add(task_id)
        lock = self._task_locks.setdefault(task_id, asyncio.Lock())
        try:
            await lock.acquire()
        except BaseException:
            self._resuming.discard(task_id)
            raise
        try:
            current = self.get(task_id, owner_id)
            runner = self.runners.get(task_id)
            if runner is not None and not runner.done():
                raise TaskConflict("task is running")
            if current.task.status is TaskStatus.FAILED:
                if not current.task.error_retryable:
                    raise TaskConflict("task failure is not retryable")
            elif current.task.status is not TaskStatus.INTERRUPTED:
                raise TaskConflict("task is not interrupted")
            # 中断任务遗留的待审批项一律作废；续跑由编排循环重新发起审批
            await self._c.gate.discard_task(task_id)
            await self._c.repository.delete_approvals_for_task(task_id)
            persisted = await self._c.repository.load(task_id)
            if persisted is None:
                raise TaskNotFound("task not found")
            state = await self._resolve_resume_state(persisted)
            state.phase = AgentPhase.PENDING
            state.error = None
            state.task.error_retryable = False
            try:
                await self._c.repository.save(state)
            except Exception as exc:
                state.set_status(TaskStatus.INTERRUPTED)
                raise TaskLaunchError(f"task resume failed: {type(exc).__name__}: {exc}") from exc
            state.set_status(TaskStatus.RUNNING)
            state.task.run = self.bus.begin_run(task_id)
            self.bus.reopen(task_id)
            self.states[task_id] = state
            try:
                await self._c.repository.save(state)
                structlog.contextvars.bind_contextvars(task_id=task_id)
                self._launch(state)
            except Exception as exc:
                await self._fail_launch(state, exc)
                raise TaskLaunchError(f"task resume failed: {type(exc).__name__}: {exc}") from exc
            return state.task
        finally:
            lock.release()
            self._resuming.discard(task_id)

    async def _fail_launch(self, state: State, exc: Exception) -> None:
        """启动/续跑初始化失败统一收口：任务落 FAILED、持久化并发布结束事件."""
        task_id = state.task.id
        await self._close_task_providers(task_id)
        state.error = f"launch failed: {type(exc).__name__}: {exc}"
        state.task.error_retryable = True
        state.set_status(TaskStatus.FAILED)
        try:
            await self._save_with_retries(state)
        except Exception:
            logger.exception("launch failure could not be persisted", task_id=task_id)
        await self._publish_fallback_terminal(
            task_id, EventType.TASK_FAILED, {"error": state.error}
        )

    async def _publish_fallback_terminal(
        self, task_id: str, event_type: EventType, payload: dict[str, Any]
    ) -> None:
        """补发终态事件（仅在尚未发布时）；失败只记录，不影响调用方."""
        if self.bus.terminal_published(task_id):
            return
        try:
            await self.bus.publish(task_id, event_type, payload=payload)
        except Exception:
            logger.exception("failed to publish fallback terminal event", task_id=task_id)

    async def _resolve_resume_state(self, persisted: State) -> State:
        """选出恢复用的权威快照。

        checkpoint 保存完整 State（plan / results / review / messages / agent_stats /
        quality_status），任务仓库只是生命周期索引且更新时机与 checkpoint 不完全一致
        （例如规划完成后只写 checkpoint）。因此恢复时以最新 checkpoint 为执行内容
        权威来源；任务标识与生命周期状态取仓库行（已由 mark_interrupted 标为
        INTERRUPTED）。没有 checkpoint（如单 Agent 模式）时回退仓库行。
        """
        snapshot = await self._c.checkpoint.latest(persisted.task.id)
        if snapshot is None or snapshot.task.id != persisted.task.id:
            return persisted
        # 任务元数据与生命周期以仓库为准；质量结论只增不减，优先保留快照里的终态结论
        task = persisted.task.model_copy()
        if snapshot.task.quality_status is not QualityStatus.NOT_EVALUATED:
            task.quality_status = snapshot.task.quality_status
        snapshot.task = task
        return snapshot

    def cancel(self, task_id: str, owner_id: str | None = None) -> None:
        state = self.get(task_id, owner_id)
        runner = self.runners.get(task_id)
        if runner is None or runner.done():
            raise TaskConflict("task not running")
        # L25：标记用户主动取消，_on_runner_done 据此保持 CANCELLED 而非覆盖为 interrupted
        state._user_cancel_requested = True
        self._user_cancelled.add(task_id)
        runner.cancel()

    async def approve(
        self,
        task_id: str,
        approval_id: str,
        approved: bool,
        *,
        owner_id: str | None = None,
        operator: str | None = None,
    ) -> bool:
        """审批决策。operator 由服务端认证面推导，调用方不能自报身份.

        中断任务的待审批项不可再批准：清理残留记录并返回明确冲突，续跑后重新发起。
        """
        state = self.get(task_id, owner_id)
        if state.task.status is TaskStatus.INTERRUPTED:
            await self._c.gate.discard_task(task_id)
            await self._c.repository.delete_approvals_for_task(task_id)
            raise TaskConflict("task is interrupted; resume it to request approval again")
        if state.task.status is not TaskStatus.RUNNING:
            await self._c.gate.discard_task(task_id)
            await self._c.repository.delete_approvals_for_task(task_id)
            return False
        if operator is None:
            operator = "api-key" if self._c.settings.api_key is not None else "local-user"
        ok = self._c.gate.decide(task_id, approval_id, approved, operator=operator)
        if not ok:
            # 清理可能残留的持久化行（例如过期/已结束请求）
            await self._c.repository.delete_approval(approval_id)
        return ok

    async def aclose(self) -> None:
        """关停：取消在跑任务并等待收尾落盘（interrupted 可续跑）."""
        await self.stop_gc()
        for runner in self.runners.values():
            runner.cancel()
        if self.runners:
            await asyncio.gather(*self.runners.values(), return_exceptions=True)
        # Task done callbacks run on the next loop turn and register the finalizers.
        # Yield once before snapshotting the set, otherwise shutdown can close SQLite
        # while a just-created finalizer is still writing on its worker thread.
        await asyncio.sleep(0)
        if self._finalizers:
            await asyncio.gather(*tuple(self._finalizers), return_exceptions=True)

    # ---- H3：周期 gc（保留策略随启动/关停自动调度） ----

    def start_gc(self) -> None:
        """启动周期 gc：延迟 1 分钟后跑一次，之后每小时一次."""
        if self._gc_task is None:
            self._gc_task = asyncio.create_task(self._gc_loop())

    async def stop_gc(self) -> None:
        """取消周期 gc 并等待其真正退出，避免关停时残留后台任务."""
        task = self._gc_task
        self._gc_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("periodic gc task failed during shutdown")

    async def _gc_loop(self) -> None:
        try:
            await asyncio.sleep(60)  # 启动后延迟 1 分钟，避免与 load_persisted 竞争
            while True:
                try:
                    result = await self.gc()
                    if result["removed"]:
                        logger.info("periodic gc removed tasks", removed=result["removed"])
                except Exception as exc:  # noqa: BLE001 -- periodic GC must stay alive
                    logger.error("periodic gc failed", error=str(exc))
                await asyncio.sleep(3600)  # 每小时一次
        except asyncio.CancelledError:
            return

    # ---- 编排装配 ----

    def _build_custom_provider(
        self, task_id: str, effective: Settings, mode: str
    ) -> tuple[LLMProvider, str]:
        """为自定义模型配置创建独立 provider（任务收尾时关闭），返回 (provider, model)."""
        provider = self._c.provider_factory(effective, mode)
        if provider is not self._c.shared_provider:
            tracked = self._task_providers.setdefault(task_id, [])
            if not any(existing is provider for existing in tracked):
                tracked.append(provider)
        return provider, effective.llm_model

    def _memory_base_for(self, owner_id: str | None) -> LongTermMemory:
        """返回指定归属用户的长期记忆基础存储（default/单用户沿用全局命名空间）.

        默认用户沿用 user_id=None 的全局基础命名空间，迁移前的历史记忆仍可见；
        其他用户使用 `user:<id>` 命名空间，与默认用户及其他用户互相隔离。
        """
        if owner_id is None or owner_id == DEFAULT_OWNER_ID:
            return self._c.longterm_memory
        return self._c.longterm_memory.scoped(f"user:{owner_id}")

    def _build_worker(  # noqa: PLR0913, PLR0917 -- 构建 worker 的运行时参数
        self,
        role: WorkRole,
        snapshot: AgentSnapshot,
        task_id: str,
        mode: str,
        settings: Settings,
        owner_id: str = DEFAULT_OWNER_ID,
    ) -> Any:
        """按快照构建替换工作角色（researcher/coder/reviewer）的 Agent 实例."""
        spec = snapshot.spec
        try:
            resolve_model_provider(spec.model, settings)
            effective = effective_settings(settings, spec.model)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        raw_provider, model = self._build_custom_provider(task_id, effective, mode)
        provider = TimedProvider(raw_provider, task_id, self._c.llm_metrics, model=model)
        store = memory_store_for(
            self._memory_base_for(owner_id), spec.memory.namespace, spec.memory.enabled
        )
        # 与单 Agent run 模式保持同一口径：定义内 token_budget 与部署 budget_tokens
        # 同时生效，实际上限取两者较小值；模型覆盖参数也传给 worker 以便预算估算。
        common: dict[str, Any] = {
            "system_prompt": compose_custom_system_prompt(spec.system_prompt, role),
            "allowed_tools": frozenset(spec.tools),
            "agent_ref": agent_ref(snapshot, role),
            "step_limit": min(effective.research_max_steps, spec.max_steps),
            "token_budget": min(settings.budget_tokens, spec.token_budget),
            "memory": store,
        }
        if role == "researcher":
            return Researcher(
                provider, self._c.registry, self.bus, effective, self._c.gate, **common
            )
        if role == "coder":
            return Coder(provider, self._c.registry, self.bus, effective, self._c.gate, **common)
        return Reviewer(provider, self._c.registry, self.bus, effective, self._c.gate, **common)

    def _build_stack(self, mode: str, task_id: str) -> Supervisor | Orchestrator:
        settings = self._c.settings
        state = self.states.get(task_id)
        if state is None:
            raise RuntimeError("task state not found for launch")
        task = state.task
        if mode == "run" and task.agent is not None:
            snapshot = task.agent
            spec = snapshot.spec
            try:
                resolve_model_provider(spec.model, settings)
                effective = effective_settings(settings, spec.model)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from exc
            effective = effective.model_copy(
                update={
                    # 定义内上限与部署上限同时生效：实际取两者较小值
                    "max_steps": min(settings.max_steps, spec.max_steps),
                    "budget_tokens": min(settings.budget_tokens, spec.token_budget),
                }
            )
            raw_provider, model = self._build_custom_provider(task_id, effective, mode)
            provider: LLMProvider = TimedProvider(
                raw_provider, task_id, self._c.llm_metrics, model=model
            )
            store = memory_store_for(
                self._memory_base_for(task.owner_id),
                spec.memory.namespace,
                spec.memory.enabled,
            )

            async def _pre(state_: State, messages: list[Message]) -> list[Message]:
                return await custom_pre_messages(store, state_, messages)

            return Orchestrator(
                provider,
                self._c.registry,
                self.bus,
                effective,
                self._c.gate,
                checkpoint=self._c.checkpoint,
                terminal_persist=self._persist_terminal,
                system_prompt=compose_custom_system_prompt(spec.system_prompt, "supervisor"),
                allowed_tools=frozenset(spec.tools),
                agent_ref=agent_ref(snapshot, "agent"),
                pre_messages=_pre if store is not None else None,
                on_complete=(
                    make_persist_callback(store, snapshot.name) if store is not None else None
                ),
            )
        base = self._c.shared_provider or self._c.provider_factory(settings, mode)
        provider = TimedProvider(base, task_id, self._c.llm_metrics, model=settings.llm_model)
        if mode == "research":
            workers: dict[str, Any] = {}
            researcher_snapshot = task.role_agents.get("researcher")
            workers["researcher"] = (
                Researcher(provider, self._c.registry, self.bus, settings, self._c.gate)
                if researcher_snapshot is None
                else self._build_worker(
                    "researcher", researcher_snapshot, task_id, mode, settings, task.owner_id
                )
            )
            coder_snapshot = task.role_agents.get("coder")
            workers["coder"] = (
                Coder(provider, self._c.registry, self.bus, settings, self._c.gate)
                if coder_snapshot is None
                else self._build_worker(
                    "coder", coder_snapshot, task_id, mode, settings, task.owner_id
                )
            )
            reviewer_snapshot = task.role_agents.get("reviewer")
            reviewer: Reviewer = (
                Reviewer(provider, self._c.registry, self.bus, settings, self._c.gate)
                if reviewer_snapshot is None
                else self._build_worker(
                    "reviewer", reviewer_snapshot, task_id, mode, settings, task.owner_id
                )
            )
            return Supervisor(
                provider,
                self._c.registry,
                self.bus,
                settings,
                self._c.gate,
                Scheduler(workers, settings.concurrency, on_result=self._on_subtask_result),
                reviewer,
                self._c.checkpoint,
                self._memory_base_for(task.owner_id),
                terminal_persist=self._persist_terminal,
            )
        return Orchestrator(
            provider,
            self._c.registry,
            self.bus,
            settings,
            self._c.gate,
            checkpoint=self._c.checkpoint,
            terminal_persist=self._persist_terminal,
        )

    def _launch(self, state: State) -> None:
        task_id = state.task.id
        # 排队任务上限——此前 _queued 无界增长，无限创建可耗尽内存
        pending_cap = self._c.settings.max_pending_tasks
        if len(self._queued) >= pending_cap:
            raise TaskLaunchError(f"task queue is full ({pending_cap} pending tasks)")
        stack = self._build_stack(state.task.mode, task_id)

        async def _run_in_slot() -> State:
            self._queued[task_id] = time.monotonic()
            try:
                async with self._run_slots:
                    waited = time.monotonic() - self._queued.pop(task_id, time.monotonic())
                    self._queue_wait_total_s += waited
                    self._queue_wait_count += 1
                    return await stack.run(state)
            finally:
                self._queued.pop(task_id, None)

        runner = asyncio.create_task(_run_in_slot())

        def _on_done(t: asyncio.Task[State], tid: str = task_id) -> None:
            self._on_runner_done(tid, t)

        runner.add_done_callback(_on_done)
        self.runners[task_id] = runner

    async def _on_subtask_result(self, state: State, result: Result) -> None:
        """Scheduler 回调：每个子任务完成即落 checkpoint + 任务仓库."""
        lock = self._task_locks.setdefault(state.task.id, asyncio.Lock())
        async with lock:
            for path in result.artifacts:
                if path not in state.artifacts:
                    state.artifacts.append(path)
            await self._c.checkpoint.save(state)
            await self._c.repository.save(state)

    def _on_runner_done(self, task_id: str, runner: asyncio.Task[State]) -> None:
        terminal: tuple[EventType, dict[str, Any]] | None = None
        if runner.cancelled():
            # L25：用户主动取消 → 保持 CANCELLED（RunContext.cancel 已落态）；
            # 进程关闭/崩溃 → 持久化为 interrupted，允许 resume（且不发布
            # task.cancelled 终态事件，见 RunContext.cancel）。
            state = self.states.get(task_id)
            if task_id not in self._user_cancelled:
                # 非用户取消（关停/内部取消）必须落 INTERRUPTED（可 resume）。
                # COMPLETED/FAILED 是真实终态，取消收尾不得改写（AW2-P1-002）。
                if state is not None and state.task.status not in (
                    TaskStatus.COMPLETED,
                    TaskStatus.FAILED,
                ):
                    state.set_status(TaskStatus.INTERRUPTED)
            elif state is not None and state.task.status not in TERMINAL_TASK_STATUSES:
                # 在并发槽排队阶段就被取消：RunContext.cancel 尚未执行，这里补齐终态
                state.set_status(TaskStatus.CANCELLED)
                if not self.bus.terminal_published(task_id):
                    terminal = (EventType.TASK_CANCELLED, {})
        else:
            exc = runner.exception()
            if exc is not None:
                logger.error(
                    "task runner escaped without terminal state", task_id=task_id, error=str(exc)
                )
                # 兜底：runner 逃逸异常也必须落到终态，不能留下永久 RUNNING
                state = self.states.get(task_id)
                if state is not None and state.task.status not in TERMINAL_TASK_STATUSES:
                    state.error = f"runner crashed: {type(exc).__name__}: {exc}"
                    state.task.error_retryable = isinstance(
                        exc, (RetryableTaskError, ConnectionError, TimeoutError)
                    )
                    state.set_status(TaskStatus.FAILED)
                    if not self.bus.terminal_published(task_id):
                        terminal = (EventType.TASK_FAILED, {"error": state.error})
        if terminal is not None:
            self._pending_terminal[task_id] = terminal
        self._user_cancelled.discard(task_id)
        finalize = asyncio.create_task(self._finalize(task_id))
        self._finalizers.add(finalize)

        def _on_finalize_done(t: asyncio.Task[None], tid: str = task_id) -> None:
            self._finalizers.discard(t)
            if not t.cancelled():
                exc = t.exception()
                if exc is not None:
                    logger.error("finalize persistence failed", task_id=tid, error=str(exc))

        finalize.add_done_callback(_on_finalize_done)

    async def _persist_terminal(self, state: State) -> None:
        """终态原子提交点：终态事件发布前，用终态快照带重试落库.

        落库耗尽重试会置 not-ready 并抛出；RunContext 捕获后仍发布终态事件，
        runner 结束时的 _finalize 再兜底重试，保证「事件可见 ⇒ 已尽力持久化」。
        """
        lock = self._task_locks.setdefault(state.task.id, asyncio.Lock())
        async with lock:
            await self._save_with_retries(state)

    async def _close_task_providers(self, task_id: str) -> None:
        """关闭任务自建 provider（共享 provider 由容器负责关闭）."""
        providers = self._task_providers.pop(task_id, [])
        for provider in providers:
            try:
                await provider.aclose()
            except Exception:
                logger.exception("failed to close task provider", task_id=task_id)

    async def _finalize(self, task_id: str) -> None:
        state = self.states.get(task_id)
        if state is None:
            await self._close_task_providers(task_id)
            return
        lock = self._task_locks.setdefault(task_id, asyncio.Lock())
        try:
            async with lock:
                await self._save_with_retries(state)
                terminal = self._pending_terminal.pop(task_id, None)
                if terminal is not None:
                    event_type, payload = terminal
                    await self._publish_fallback_terminal(task_id, event_type, payload)
        finally:
            await self._close_task_providers(task_id)

    async def _save_with_retries(self, state: State) -> None:
        """checkpoint + 任务仓库的带重试落库；耗尽重试置 not-ready 并抛出."""
        for attempt in range(_FINALIZE_ATTEMPTS):
            try:
                await self._c.checkpoint.save(state)
                await self._c.repository.save(state)
            except Exception as exc:
                if attempt == _FINALIZE_ATTEMPTS - 1:
                    self._persistence_healthy = False
                    logger.critical(
                        "terminal state persistence exhausted retries",
                        task_id=state.task.id,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    raise
                await asyncio.sleep(0.05 * (2**attempt))
            else:
                self._persistence_healthy = True
                return

    # ---- 长期记忆管理 ----

    async def _agent_memory_namespaces(
        self, owner_id: str | None = None
    ) -> dict[str, list[dict[str, str]]]:
        """收集当前用户可见的自定义 Agent 定义版本中已启用的独立记忆命名空间及所属 Agent.

        owner_id 非空时只看该用户自己的定义（内置预设使用 default 命名空间，不在此列）；
        单用户模式传 default，与迁移前的行为一致.
        """
        namespaces: dict[str, list[dict[str, str]]] = {}
        for row in await self._c.agent_repository.list_definitions(owner_id=owner_id):
            versions = await self._c.agent_repository.list_versions(row.id)
            used = {
                version.content.spec.memory.namespace
                for version in versions
                if version.content.spec.memory.enabled
                and version.content.spec.memory.namespace != "default"
            }
            for name in sorted(used):
                namespaces.setdefault(name, []).append({"id": row.id, "name": row.name})
        return namespaces

    async def _memory_store(self, namespace: str | None, owner_id: str | None) -> LongTermMemory:
        """解析记忆管理接口要操作的存储：先按用户隔离，再按 Agent 命名空间隔离.

        default 命名空间即该用户的基础存储；其他命名空间必须是该用户自己的 Agent 定义里
        已启用的合法标签，并映射到 `agent:<namespace>`（非 default 用户带 `user:<id>:` 前缀）.
        """
        label = (namespace or "default").strip()
        base = self._memory_base_for(owner_id)
        if label == "default":
            return base
        if not _MEMORY_NAMESPACE_RE.fullmatch(label):
            raise MemoryNamespaceError(
                "namespace must be 'default' or a valid agent memory namespace label"
            )
        available = await self._agent_memory_namespaces(owner_id)
        if label not in available:
            raise MemoryNamespaceError(
                f"memory namespace '{label}' is not used by any agent definition"
            )
        store = memory_store_for(base, label, True)
        if store is None:  # pragma: no cover - longterm store is always configured
            raise MemoryNamespaceError("long-term memory is not configured")
        return store

    async def list_memory_namespaces(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        """列出自定义 Agent 已启用的独立记忆命名空间及所属 Agent（按用户归属）."""
        namespaces = await self._agent_memory_namespaces(owner_id)
        return [
            {"namespace": name, "agents": agents} for name, agents in sorted(namespaces.items())
        ]

    async def list_memories(
        self, namespace: str | None = None, owner_id: str | None = None
    ) -> list[dict[str, Any]]:
        store = await self._memory_store(namespace, owner_id)
        items = await store.all()
        return [item.model_dump(mode="json") for item in items]

    async def delete_memory(
        self, memory_id: str, namespace: str | None = None, owner_id: str | None = None
    ) -> bool:
        store = await self._memory_store(namespace, owner_id)
        return await store.remove(memory_id)

    async def clear_memories(
        self, namespace: str | None = None, owner_id: str | None = None
    ) -> int:
        store = await self._memory_store(namespace, owner_id)
        return await store.clear()

    # ---- 任务回放：按任务导出可审计执行步骤 ----

    async def replay_steps(  # noqa: PLR0915 -- 步骤聚合逻辑集中在一处
        self, task_id: str, owner_id: str | None = None
    ) -> dict[str, Any]:
        """导出工具调用与模型调用的时间、耗时、token 明细（脱敏后）.

        新任务以 model.called 事件为准（覆盖 Supervisor 规划/汇总、Reviewer 与 worker
        的全部模型调用）；没有 model.called 的历史任务回退到 agent.step 事件。
        """
        state = self.get(task_id, owner_id)
        events = await self.replay(task_id, 0, owner_id=owner_id)
        has_model_events = any(e.type is EventType.MODEL_CALLED for e in events)
        steps: list[dict[str, Any]] = []
        tool_calls: dict[str, dict[str, Any]] = {}
        model_calls = 0
        tool_count = 0
        tokens_total = 0
        input_total = 0
        output_total = 0
        model_duration_ms = 0
        tool_duration_ms = 0
        agent_definitions: dict[str, dict[str, Any]] = {}
        for event in events:
            payload = event.payload
            definition = payload.get("agent_definition")
            if isinstance(definition, dict):
                key = f"{definition.get('id')}@{definition.get('version')}:{definition.get('role')}"
                agent_definitions.setdefault(key, definition)
            is_model_event = event.type is EventType.MODEL_CALLED or (
                event.type is EventType.AGENT_STEP and not has_model_events
            )
            if is_model_event:
                model_calls += 1
                tokens = payload.get("tokens")
                input_tokens = payload.get("input_tokens")
                output_tokens = payload.get("output_tokens")
                duration_ms = payload.get("duration_ms")
                if isinstance(tokens, int):
                    tokens_total += tokens
                if isinstance(input_tokens, int):
                    input_total += input_tokens
                if isinstance(output_tokens, int):
                    output_total += output_tokens
                if isinstance(duration_ms, int):
                    model_duration_ms += duration_ms
                steps.append(
                    {
                        "seq": event.seq,
                        "kind": "model_call",
                        "ts": event.ts.isoformat(),
                        "agent": event.agent,
                        "model": payload.get("model"),
                        "step": payload.get("step"),
                        "duration_ms": duration_ms,
                        "tokens": tokens,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "tool_calls": payload.get("tool_calls", []),
                        "agent_definition": definition if isinstance(definition, dict) else None,
                    }
                )
            elif event.type is EventType.TOOL_CALLED:
                tool_count += 1
                call_id = str(payload.get("tool_call_id") or "")
                step = {
                    "seq": event.seq,
                    "kind": "tool_call",
                    "ts": event.ts.isoformat(),
                    "agent": event.agent,
                    "tool_call_id": call_id,
                    "name": payload.get("name"),
                    "arguments": redact_event_payload(payload.get("arguments", {})),
                    "status": "called",
                    "duration_ms": None,
                    "completed_ts": None,
                    "error": None,
                    "error_code": None,
                    "risk_level": payload.get("risk_level"),
                    "approval": payload.get("approval"),
                    "agent_definition": definition if isinstance(definition, dict) else None,
                }
                tool_calls[call_id] = step
                steps.append(step)
            elif event.type in (EventType.TOOL_RESULT, EventType.TOOL_FAILED):
                call_id = str(payload.get("tool_call_id") or "")
                outcome = tool_calls.get(call_id)
                if outcome is None:
                    continue
                duration_ms = payload.get("duration_ms")
                if isinstance(duration_ms, int):
                    outcome["duration_ms"] = duration_ms
                    tool_duration_ms += duration_ms
                outcome["completed_ts"] = event.ts.isoformat()
                outcome["status"] = "ok" if event.type is EventType.TOOL_RESULT else "failed"
                outcome["error"] = redact_event_payload(payload.get("error"))
                outcome["error_code"] = payload.get("error_code")
                outcome["risk_level"] = payload.get("risk_level", outcome["risk_level"])
                outcome["approval"] = payload.get("approval", outcome["approval"])
        return {
            "task_id": task_id,
            "exported_at": utcnow().isoformat(),
            "task": state.task.model_dump(mode="json"),
            "steps": steps,
            "summary": {
                "model_calls": model_calls,
                "tool_calls": tool_count,
                "tokens": tokens_total,
                "input_tokens": input_total,
                "output_tokens": output_total,
                "model_duration_ms": model_duration_ms,
                "tool_duration_ms": tool_duration_ms,
                "events_total": len(events),
                "agent_definitions": list(agent_definitions.values()),
            },
        }

    # ---- 统计（事件侧全部来自总线增量计数器，不再扫描历史） ----

    def _cost_kwargs(self) -> dict[str, float]:
        settings = self._c.settings
        return {
            "cost_input_per_1k": settings.cost_input_per_1k_tokens,
            "cost_output_per_1k": settings.cost_output_per_1k_tokens,
            "cost_per_1k": settings.cost_per_1k_tokens,
        }

    def _degradations(self) -> list[dict[str, str]]:
        settings = self._c.settings
        notes = self._c.runtime_health.snapshot()
        items: list[dict[str, str]] = []
        if settings.llm_api_key is None and settings.llm_mode != "replay":
            items.append(
                {
                    "code": "mock_llm",
                    "message": "模拟模式：当前结果由脚本生成的演示数据，不是真实模型的输出。",
                }
            )
        if settings.llm_mode == "replay":
            items.append(
                {
                    "code": "replay_llm",
                    "message": "模型调用降级：当前处于录制回放模式，不调用真实模型。",
                }
            )
        if settings.browser_mode == "fake":
            items.append(
                {
                    "code": "fake_browser",
                    "message": "浏览器降级：使用内置假浏览器（fixture），不抓取真实网页。",
                }
            )
        if settings.sandbox_mode == "local":
            items.append(
                {
                    "code": "local_sandbox",
                    "message": "沙箱降级：本地模式运行，没有网络与文件系统隔离。",
                }
            )
        if "browser" in notes:
            items.append(
                {
                    "code": "browser_unavailable",
                    "message": f"真实浏览器不可用：{notes['browser']}",
                }
            )
        if "sandbox" in notes:
            items.append(
                {
                    "code": "sandbox_unavailable",
                    "message": f"沙箱不可用：{notes['sandbox']}",
                }
            )
        return items

    def _agent_definition_usage(
        self, states: list[State] | None = None
    ) -> dict[str, dict[str, Any]]:
        """按 Agent 定义版本聚合任务用量（指标中区分使用了哪个定义）."""
        usage: dict[str, dict[str, Any]] = {}
        for state in self.states.values() if states is None else states:
            entries: list[tuple[AgentSnapshot, str]] = []
            if state.task.agent is not None:
                entries.append((state.task.agent, "agent"))
            for role_key, snapshot in state.task.role_agents.items():
                entries.append((snapshot, str(role_key)))
            for snapshot, role in entries:
                key = f"{snapshot.definition_id}@{snapshot.version}"
                slot = usage.setdefault(
                    key,
                    {
                        "id": snapshot.definition_id,
                        "name": snapshot.name,
                        "version": snapshot.version,
                        "roles": [],
                        "tasks": 0,
                        "tokens": 0,
                    },
                )
                if role not in slot["roles"]:
                    slot["roles"].append(role)
                slot["tasks"] += 1
                slot["tokens"] += state.tokens_used
        return usage

    def stats(self, owner_id: str | None = None, *, global_view: bool = False) -> dict[str, Any]:
        """steps/tokens 仍取 State 预算记账（权威来源，O(任务数)）.

        总线计数器里的 steps/tokens 是事件侧观测值（agent.step 条数 /
        每调用 tokens 合计），经 bus.totals 暴露；两者语义不同，勿混用。
        开启用户体系后非管理员只看到自己归属的任务与事件计数。
        """
        settings = self._c.settings
        if owner_id is None or global_view:
            states = list(self.states.values())
            task_ids: set[str] | None = None
        else:
            states = [s for s in self.states.values() if s.task.owner_id == owner_id]
            task_ids = {s.task.id for s in states}
        statuses = [s.task.status.value for s in states]
        totals = self.bus.totals(task_ids)
        tokens = sum(s.tokens_used for s in states)
        status_counts = {status.value: statuses.count(status.value) for status in TaskStatus}
        llm_summary = self._c.llm_metrics.summary(task_ids=task_ids, **self._cost_kwargs())
        return {
            "tasks": len(states),
            "completed": statuses.count("completed"),
            "running": statuses.count("running"),
            "failed": statuses.count("failed"),
            "status_counts": status_counts,
            "tokens": tokens,
            "steps": sum(s.steps for s in states),
            "events": totals["events"],
            "tool_calls": totals["tool_calls"],
            "injections": totals["injections"],
            "egress_blocked": totals["egress_blocked"],
            "approvals": totals["approvals"],
            "approvals_pending": self._c.gate.pending_count(task_ids),
            "approval_timeouts": totals["approval_timeout"],
            "budget_exceeded": totals["budget_exceeded"],
            "per_agent": self.bus.per_agent(task_ids),
            "agent_definitions": self._agent_definition_usage(states),
            "latencies": self.bus.latencies(task_ids),
            "recent": self.bus.recent_events(task_ids),
            "uptime_s": round(time.monotonic() - self._c.started_at, 1),
            "memory_bytes": process_memory_bytes(),
            "sse_connections": self.bus.active_subscribers(),
            "queued_tasks": len(self._queued),
            "avg_queue_wait_ms": round(
                (self._queue_wait_total_s / self._queue_wait_count * 1000)
                if self._queue_wait_count
                else 0.0,
                2,
            ),
            "budget_tokens": settings.budget_tokens,
            "max_steps": settings.max_steps,
            "concurrency": settings.concurrency,
            # 运行模式标记（不含任何密钥）：前端据此显示模拟/降级提示条
            "mock_llm": settings.llm_api_key is None and settings.llm_mode != "replay",
            "llm_mode": settings.llm_mode,
            "llm_provider": settings.llm_provider,
            "llm_model": settings.llm_model,
            "browser_mode": settings.browser_mode,
            "sandbox_mode": settings.sandbox_mode,
            "sandbox_image": settings.sandbox_image,
            "runtime_health": self._c.runtime_health.snapshot(),
            "degradations": self._degradations(),
            "approval_timeout_s": settings.approval_timeout_s,
            # LLM 每调用延迟/token 明细 + 成本估算
            "llm": llm_summary,
            "cost_per_1k_tokens": settings.cost_per_1k_tokens,
            "cost_input_per_1k_tokens": settings.cost_input_per_1k_tokens,
            "cost_output_per_1k_tokens": settings.cost_output_per_1k_tokens,
            "cost_estimate": llm_summary["cost_estimate"],
            "http": self._c.http_metrics.snapshot(),
        }

    def metrics(self, owner_id: str | None = None, *, global_view: bool = False) -> str:
        if owner_id is None or global_view:
            states = list(self.states.values())
            task_ids: set[str] | None = None
        else:
            states = [s for s in self.states.values() if s.task.owner_id == owner_id]
            task_ids = {s.task.id for s in states}
        statuses = [s.task.status.value for s in states]
        totals = self.bus.totals(task_ids)
        writer = self.bus.health()
        llm = self._c.llm_metrics.summary(task_ids=task_ids, **self._cost_kwargs())
        models = self._c.llm_metrics.model_totals(task_ids)
        pending_approvals = self._c.gate.pending_count(task_ids)
        lines = [
            "# HELP aw_up 1 if the AgentWorkbench process is running",
            "# TYPE aw_up gauge",
            "aw_up 1",
            "# HELP aw_tasks Tasks known to this process",
            "# TYPE aw_tasks gauge",
            f"aw_tasks {len(states)}",
            "# HELP aw_tasks_by_status Tasks by lifecycle status",
            "# TYPE aw_tasks_by_status gauge",
        ]
        lines.extend(
            f'aw_tasks_by_status{{status="{status.value}"}} {statuses.count(status.value)}'
            for status in TaskStatus
        )
        lines.extend(
            [
                "# HELP aw_tasks_completed Completed tasks (compat gauge)",
                "# TYPE aw_tasks_completed gauge",
                f"aw_tasks_completed {statuses.count('completed')}",
                "# HELP aw_tasks_running Running tasks (compat gauge)",
                "# TYPE aw_tasks_running gauge",
                f"aw_tasks_running {statuses.count('running')}",
                "# HELP aw_tasks_failed Failed tasks (compat gauge)",
                "# TYPE aw_tasks_failed gauge",
                f"aw_tasks_failed {statuses.count('failed')}",
                "# HELP aw_tokens_used Total tokens recorded on task states",
                "# TYPE aw_tokens_used counter",
                f"aw_tokens_used {sum(s.tokens_used for s in states)}",
                "# HELP aw_steps Total agent steps recorded on task states",
                "# TYPE aw_steps counter",
                f"aw_steps {sum(s.steps for s in states)}",
                "# HELP aw_events Total events published",
                "# TYPE aw_events counter",
                f"aw_events {totals['events']}",
                "# HELP aw_event_write_failures Total event persistence failures",
                "# TYPE aw_event_write_failures counter",
                f"aw_event_write_failures {writer['failures']}",
                "# HELP aw_event_write_failures_consecutive Consecutive persistence failures",
                "# TYPE aw_event_write_failures_consecutive gauge",
                f"aw_event_write_failures_consecutive {writer['consecutive_failures']}",
                "# HELP aw_event_write_retries Event persistence retries",
                "# TYPE aw_event_write_retries counter",
                f"aw_event_write_retries {writer['retries']}",
                "# HELP aw_events_dropped Events dropped from write queue",
                "# TYPE aw_events_dropped counter",
                f"aw_events_dropped {writer['dropped']}",
                "# HELP aw_sse_connections Active event stream subscriptions",
                "# TYPE aw_sse_connections gauge",
                f"aw_sse_connections {self.bus.active_subscribers()}",
                "# HELP aw_tasks_queued Tasks waiting for a global concurrency slot",
                "# TYPE aw_tasks_queued gauge",
                f"aw_tasks_queued {len(self._queued)}",
                "# HELP aw_task_queue_wait_seconds_sum Total time tasks waited in queue",
                "# TYPE aw_task_queue_wait_seconds_sum counter",
                f"aw_task_queue_wait_seconds_sum {round(self._queue_wait_total_s, 6)}",
                "# HELP aw_task_queue_wait_seconds_count Tasks that passed the queue",
                "# TYPE aw_task_queue_wait_seconds_count counter",
                f"aw_task_queue_wait_seconds_count {self._queue_wait_count}",
                "# HELP aw_task_queue_wait_seconds_avg Average queue wait time in seconds",
                "# TYPE aw_task_queue_wait_seconds_avg gauge",
                "aw_task_queue_wait_seconds_avg "
                + str(
                    round(self._queue_wait_total_s / self._queue_wait_count, 6)
                    if self._queue_wait_count
                    else 0.0
                ),
                "# HELP aw_approvals_pending Pending high-risk approval requests",
                "# TYPE aw_approvals_pending gauge",
                f"aw_approvals_pending {pending_approvals}",
                "# HELP aw_approvals_timed_out_total Approval requests that timed out",
                "# TYPE aw_approvals_timed_out_total counter",
                f"aw_approvals_timed_out_total {totals['approval_timeout']}",
                "# HELP aw_budget_exceeded_total Task budget exceeded occurrences",
                "# TYPE aw_budget_exceeded_total counter",
                f"aw_budget_exceeded_total {totals['budget_exceeded']}",
                "# HELP aw_llm_calls Total LLM calls",
                "# TYPE aw_llm_calls counter",
                f"aw_llm_calls {llm['calls']}",
                "# HELP aw_llm_tokens_total Total LLM tokens",
                "# TYPE aw_llm_tokens_total counter",
                f"aw_llm_tokens_total {llm['tokens']}",
                "# HELP aw_llm_input_tokens_total Total LLM input tokens",
                "# TYPE aw_llm_input_tokens_total counter",
                f"aw_llm_input_tokens_total {llm['input_tokens']}",
                "# HELP aw_llm_output_tokens_total Total LLM output tokens",
                "# TYPE aw_llm_output_tokens_total counter",
                f"aw_llm_output_tokens_total {llm['output_tokens']}",
                "# HELP aw_llm_estimated_cost Estimated LLM cost since process start",
                "# TYPE aw_llm_estimated_cost gauge",
                f"aw_llm_estimated_cost {llm['cost_estimate']}",
            ]
        )
        if models:
            lines.extend(
                [
                    "# HELP aw_llm_model_calls Total LLM calls by model",
                    "# TYPE aw_llm_model_calls counter",
                ]
            )
            for model, slot in models.items():
                lines.append(f'aw_llm_model_calls{{model="{_prom_label(model)}"}} {slot["calls"]}')
            lines.extend(
                [
                    "# HELP aw_llm_model_tokens_total Total LLM tokens by model",
                    "# TYPE aw_llm_model_tokens_total counter",
                ]
            )
            for model, slot in models.items():
                lines.append(
                    f'aw_llm_model_tokens_total{{model="{_prom_label(model)}"}} {slot["tokens"]}'
                )
            lines.extend(
                [
                    "# HELP aw_llm_model_duration_seconds_sum Total LLM call duration by model",
                    "# TYPE aw_llm_model_duration_seconds_sum counter",
                    "# HELP aw_llm_model_duration_seconds_count LLM call count by model",
                    "# TYPE aw_llm_model_duration_seconds_count counter",
                ]
            )
            for model, slot in models.items():
                escaped = _prom_label(model)
                lines.append(
                    f'aw_llm_model_duration_seconds_sum{{model="{escaped}"}} '
                    f"{round(slot['total_ms'] / 1000, 6)}"
                )
                lines.append(
                    f'aw_llm_model_duration_seconds_count{{model="{escaped}"}} {slot["calls"]}'
                )
        usage = self._agent_definition_usage(states)
        if usage:
            lines.extend(
                [
                    "# HELP aw_agent_definition_tasks Tasks using a custom agent definition",
                    "# TYPE aw_agent_definition_tasks counter",
                ]
            )
            lines.extend(
                f'aw_agent_definition_tasks{{id="{_prom_label(str(slot["id"]))}",'
                f'name="{_prom_label(str(slot["name"]))}",'
                f'version="{_prom_label(str(slot["version"]))}"}} {slot["tasks"]}'
                for slot in usage.values()
            )
            lines.extend(
                [
                    "# HELP aw_agent_definition_tokens Tokens used by tasks per agent definition",
                    "# TYPE aw_agent_definition_tokens counter",
                ]
            )
            lines.extend(
                f'aw_agent_definition_tokens{{id="{_prom_label(str(slot["id"]))}",'
                f'name="{_prom_label(str(slot["name"]))}",'
                f'version="{_prom_label(str(slot["version"]))}"}} {slot["tokens"]}'
                for slot in usage.values()
            )
        lines.extend(
            [
                "# HELP aw_process_memory_bytes Resident memory of this process in bytes",
                "# TYPE aw_process_memory_bytes gauge",
                f"aw_process_memory_bytes {process_memory_bytes()}",
                "# HELP aw_process_uptime_seconds Seconds since process start",
                "# TYPE aw_process_uptime_seconds gauge",
                f"aw_process_uptime_seconds {round(time.monotonic() - self._c.started_at, 3)}",
            ]
        )
        lines.extend(self._c.http_metrics.render())
        return "\n".join(lines) + "\n"
