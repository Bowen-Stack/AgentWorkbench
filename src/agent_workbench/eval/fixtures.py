"""评测用本地 fixture 伺服：真实 Playwright 抓取路径的离线端点.

nightly 在 AW_BROWSER_MODE=playwright 时用真浏览器抓本地伺服的 golden 页面，
使「真实抓取 + 净化 + framing」链路进入门禁覆盖，而不是永远走 fake 浏览器。
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse


@contextmanager
def serve_pages(pages: dict[str, str]) -> Iterator[str]:
    """按 URL path 伺服页面，yield 本地 base URL（http://127.0.0.1:port）."""
    by_path = {urlparse(url).path: html for url, html in pages.items()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # Lookup ignores query strings: models sometimes append tracking or
            # cache-busting parameters to fixture URLs (AW-N2).
            body = by_path.get(urlparse(self.path).path)
            if body is None:
                self.send_error(404)
                return
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
