"""CODE-07：显式把 backend/ 加入 sys.path.

`tests.helpers` / `app` 的导入不再依赖 pytest 恰好把 backend/ 插入 sys.path
（从任意 cwd、任意调用方式启动都成立）。
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import httpx2
import pytest
import respx

_BACKEND = str(Path(__file__).resolve().parents[1])
_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
sys.path.insert(0, _SRC)

from agent_workbench.llm import openai_compat  # noqa: E402 -- test path bootstrap comes first


@pytest.fixture(autouse=True)
async def _bridge_openai_httpx2_to_respx(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[None]:
    """Keep respx HTTP assertions real after OpenAI 3 moved to httpx2.

    The SDK officially accepts an AsyncClient. Only tests with registered respx
    routes receive a mock transport; every request still passes through the SDK.
    """
    real_client = openai_compat.AsyncOpenAI

    async def handle(request2: httpx2.Request) -> httpx2.Response:
        request = httpx.Request(
            request2.method,
            str(request2.url),
            headers=request2.headers,
            content=request2.content,
        )
        try:
            response = await respx.mock.async_handler(request)
        except httpx.HTTPError as exc:
            error_type = getattr(httpx2, type(exc).__name__)
            raise error_type(str(exc), request=request2) from exc
        return httpx2.Response(
            response.status_code,
            headers=response.headers,
            content=response.content,
            request=request2,
        )

    def client(**kwargs):  # type: ignore[no-untyped-def]
        if respx.mock.routes:
            kwargs["http_client"] = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
        return real_client(**kwargs)

    monkeypatch.setattr(openai_compat, "AsyncOpenAI", client)
    yield
