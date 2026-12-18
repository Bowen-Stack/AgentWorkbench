"""测试公共设施：本地 fixture HTTP server / 环境可用性探测."""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@contextmanager
def fixture_server(pages: dict[str, str], redirects: dict[str, str] | None = None) -> Iterator[str]:
    redirects = redirects or {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = pages.get(self.path)
            if body is None:
                self.send_error(404)
                return
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join()


def chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            return os.path.exists(p.chromium.executable_path)
    except Exception:  # noqa: BLE001 -- 探测函数：任何失败即不可用
        return False


def docker_available() -> bool:
    try:
        import docker

        return docker.from_env().ping()
    except Exception:  # noqa: BLE001 -- 探测函数：任何失败即不可用
        return False


async def wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float = 10.0,
    interval_s: float = 0.02,
) -> None:
    """轮询直到同步谓词为真，超过 ``timeout_s`` 抛 ``TimeoutError``.

    替代 ``for _ in range(N): ... await asyncio.sleep(0.02)`` 的固定次数轮询——
    那种写法的总等待窗口会随 runner 快慢漂移：任务完成态在
    ``run_context.complete()`` 里是「先写 final_output → 持久化落库 → 才置
    ``TaskStatus.COMPLETED``」，慢机器上落库尚未完成时固定次数已耗尽，产生 flaky。
    本 helper 用绝对超时（默认 10s）+ 小步轮询，等待窗口不随机器速度缩放。
    """
    async with asyncio.timeout(timeout_s):
        while not predicate():  # noqa: ASYNC110 -- poll real async state transition
            await asyncio.sleep(interval_s)
