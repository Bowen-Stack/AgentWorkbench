"""FastAPI 入口：唯一常驻业务进程，编排核心只活在这里.

依赖装配在 AppContainer，业务逻辑在 TaskService，路由适配在
routes.py；本模块只负责应用组装（中间件 / lifespan / 静态托管）。
任务持久化 + interrupted + resume 由服务层提供。
"""

from __future__ import annotations

import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from agent_workbench import __version__
from agent_workbench.api.agent_routes import register_agent_routes
from agent_workbench.api.auth import AuthMiddleware, register_auth_routes
from agent_workbench.api.container import AppContainer
from agent_workbench.api.routes import (
    register_admin_routes,
    register_event_routes,
    register_misc_routes,
    register_output_routes,
    register_task_routes,
)
from agent_workbench.config import Settings, get_settings
from agent_workbench.observability.logging import configure_logging
from agent_workbench.observability.metrics import MetricsMiddleware
from agent_workbench.observability.tracing import configure_tracing, shutdown_tracing
from agent_workbench.security.http import (
    BodySizeLimitMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
)

logger = structlog.get_logger()


def _log_runtime_mode(settings: Settings) -> None:
    # 数据目录已在 Settings 中解析为绝对路径（相对仓库根目录），启动时打印
    logger.info(
        "data directories",
        artifacts_dir=settings.artifacts_dir.name,
        state_db=settings.state_db.name if settings.state_db is not None else None,
        checkpoint_db=settings.checkpoint_db.name,
    )
    if settings.llm_api_key is not None:
        logger.info(
            "llm mode: real model", model=settings.llm_model, base_url=settings.llm_base_url
        )
    else:
        logger.warning(
            "LLM MODE: scripted MockProvider (offline demo, not real model output); "
            "set AW_LLM_API_KEY + AW_LLM_BASE_URL to go live"
        )
    if settings.auth_enabled:
        logger.info(
            "auth enabled",
            registration_open=settings.auth_allow_registration,
            api_key_bound=settings.api_key is not None,
        )
    if settings.sandbox_mode == "local":
        logger.warning(
            "SANDBOX DEGRADED: local mode has no network/filesystem isolation; "
            "model-generated code runs with the current user's privileges"
        )


def create_app(settings: Settings | None = None) -> FastAPI:  # noqa: PLR0915
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    configure_tracing(
        settings.otel_enabled,
        endpoint=settings.otel_endpoint,
        sample_ratio=settings.otel_sample_ratio,
    )
    _log_runtime_mode(settings)
    container = AppContainer(settings)
    service = container.service

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await container.startup()
        try:
            yield
        finally:
            await container.shutdown()
            # 关闭时先 force_flush 再 shutdown，确保批量导出器里未发送的 span 尽量发出
            shutdown_tracing()

    # 开启用户体系时关闭 /docs 与 /openapi.json——公开的交互式 API 文档会暴露
    # 内部契约（任务/审批/自定义 Agent 端点），多用户部署下不应匿名可读。单用户本地模式保留。
    app = FastAPI(
        title="AgentWorkbench",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.auth_enabled else "/docs",
        redoc_url=None,
        openapi_url=None if settings.auth_enabled else "/openapi.json",
    )
    app.state.settings = settings
    app.state.container = container
    app.state.service = service
    app.state.bus = container.bus
    app.state.states = service.states
    app.state.gate = container.gate
    app.state.agent_service = container.agent_service

    # 限流放在最内层（先鉴权再限流）：未认证请求由外层 API key 中间件直接 401，
    # 不会消耗已认证客户端的配额；仅拦任务创建/启动/恢复的 POST。
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=settings.rate_limit_per_minute,
        window_s=60.0,
        trusted_proxies=settings.trusted_proxies,
        auth_max_requests=settings.auth_rate_limit_per_minute if settings.auth_enabled else 0,
        auth_window_s=60.0,
    )

    if settings.auth_enabled:
        # 用户体系：解析会话令牌 / 绑定用户的 API key，并在 scope 写入限流键；
        # 加在限流中间件之后（更外层），限流按用户计数。
        app.add_middleware(AuthMiddleware, settings=settings, user_store=container.user_store)
    elif settings.api_key is not None:
        expected_key = settings.api_key.get_secret_value()

        @app.middleware("http")
        async def require_api_key(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            # SEC：/metrics 暴露任务数/token 用量等业务指标，与 /api/ 同样需认证；
            # 探针（/healthz /livez /readyz）保持免认证，供编排系统探测存活/就绪。
            if request.url.path.startswith("/api/") or request.url.path == "/metrics":
                supplied = (
                    request.headers.get("x-api-key")
                    or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                )
                # L6：API key 用常量时间比较，避免时序侧信道
                if supplied is None or not secrets.compare_digest(supplied, expected_key):
                    return JSONResponse({"detail": "invalid or missing API key"}, status_code=401)
            return await call_next(request)

    extra_hosts = [host.strip() for host in settings.extra_trusted_hosts.split(",") if host.strip()]
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[settings.api_host, "localhost", "127.0.0.1", *extra_hosts],
    )
    # 全局反点击劫持 + 报告响应禁外链图片
    app.add_middleware(SecurityHeadersMiddleware)

    @app.middleware("http")
    async def bind_request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid4().hex
        started = time.perf_counter()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
            logger.info(
                "http_request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            response.headers["X-Request-ID"] = request_id
            return response
        except Exception:
            logger.exception(
                "http_request_failed",
                method=request.method,
                path=request.url.path,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            raise
        finally:
            structlog.contextvars.unbind_contextvars("request_id")

    # SEC：请求体大小限制（4MB），防极端滥用；单字段上限（goal 32KB）由 pydantic 兜底。
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=4 * 1_048_576)
    # HTTP 指标最外层：所有响应（含 401/413/429/500）都计入请求量与延迟分布。
    app.add_middleware(MetricsMiddleware, metrics=container.http_metrics)

    register_misc_routes(app, service)
    register_auth_routes(app, settings, container.user_store)
    register_task_routes(app, service)
    register_agent_routes(app, container.agent_service)
    register_output_routes(app, service)
    register_event_routes(app, service, container.bus)
    register_admin_routes(app, service)

    @app.get("/api/{path:path}", include_in_schema=False)
    async def api_not_found(path: str) -> JSONResponse:
        """未知 /api/* GET 返回 JSON 404，而不是落到 SPA 的 index.html."""
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    dist_candidates = [
        Path(__file__).resolve().parents[3] / "frontend" / "dist",
        Path.cwd() / "frontend" / "dist",
        Path("/app/frontend/dist"),
    ]
    dist = next((p for p in dist_candidates if p.is_dir()), dist_candidates[0])
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


# 导入本模块不再有任何副作用（不读配置、不建实例、不配日志）。
# 推荐入口：`uvicorn --factory agent_workbench.api.main:create_app`。
# 兼容旧式 `uvicorn agent_workbench.api.main:app`：属性首次被访问时才惰性构建（PEP 562）。
@lru_cache(maxsize=1)
def _legacy_app() -> FastAPI:
    return create_app()


def __getattr__(name: str) -> Any:
    if name == "app":
        return _legacy_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
