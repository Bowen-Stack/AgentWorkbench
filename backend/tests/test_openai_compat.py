"""真实模型适配层测试：respx 模拟 OpenAI 兼容端点，离线覆盖双通道."""

from __future__ import annotations

import json
import re

import httpx
import openai
import pytest
import respx

from agent_workbench.core.models import Message, ToolCall
from agent_workbench.llm.openai_compat import OpenAICompatibleProvider

BASE = "https://llm.example.test/v1"


def _completion(content=None, tool_calls=None, usage=True):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    body = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    }
    if usage:
        body["usage"] = {"prompt_tokens": 10, "completion_tokens": 32, "total_tokens": 42}
    return body


def _tool_call(name="browser_fetch_page", arguments='{"url": "https://x.example"}'):
    return {"id": "c1", "type": "function", "function": {"name": name, "arguments": arguments}}


@respx.mock
async def test_native_tool_calls_and_request_wiring() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion(tool_calls=[_tool_call()]))
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    messages = [
        Message(role="system", content="s"),
        Message(role="user", content="g"),
        Message(
            role="assistant",
            content="",
            tool_calls=[ToolCall(id="c0", name="builtin.list_artifacts", arguments={})],
        ),
        Message(role="tool", content="ok", tool_call_id="c0"),
    ]
    response = await provider.generate(
        messages, tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}]
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    assert response.tool_calls[0].arguments == {"url": "https://x.example"}
    assert response.tokens == 42

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "m"
    assert body["tools"][0]["function"]["name"] == "browser_fetch_page"
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert body["messages"][3]["tool_call_id"] == "c0"
    assert route.calls.last.request.headers["authorization"] == "Bearer k"


@respx.mock
async def test_native_two_round_tool_call_uses_wire_name_in_history() -> None:
    """第二轮 assistant 历史必须与 tools 定义使用同一个 wire 工具名."""
    route = respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[
            httpx.Response(200, json=_completion(tool_calls=[_tool_call()])),
            httpx.Response(200, json=_completion(content="done")),
        ]
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    tools = [{"type": "function", "function": {"name": "browser.fetch_page"}}]
    first = await provider.generate([Message(role="user", content="g")], tools=tools)
    assert first.tool_calls[0].wire_name == "browser_fetch_page"
    await provider.generate(
        [
            Message(role="user", content="g"),
            Message(role="assistant", tool_calls=first.tool_calls),
            Message(role="tool", content="ok", tool_call_id="c1"),
        ],
        tools=tools,
    )
    body = json.loads(route.calls.last.request.content)
    assert body["messages"][1]["tool_calls"][0]["function"]["name"] == "browser_fetch_page"


async def test_wire_name_collision_is_rejected() -> None:
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(ValueError, match="collide"):
        await provider.generate(
            [Message(role="user", content="g")],
            tools=[
                {"type": "function", "function": {"name": "a.b_c"}},
                {"type": "function", "function": {"name": "a.b.c"}},
            ],
        )


@respx.mock
async def test_native_final_answer_without_tools() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion(content="最终回答"))
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate([Message(role="user", content="g")])
    assert response.content == "最终回答"
    assert response.tool_calls == []


@respx.mock
async def test_json_channel_injects_schema_and_parses_call() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json=_completion(content='{"name": "browser_fetch_page", "arguments": {"url": "u"}}'),
        )
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE, protocol="json")
    response = await provider.generate(
        [Message(role="user", content="g")],
        tools=[{"type": "function", "function": {"name": "browser.fetch_page"}}],
    )
    assert response.tool_calls[0].name == "browser.fetch_page"
    body = json.loads(route.calls.last.request.content)
    assert "tools" not in body
    assert body["messages"][0]["role"] == "system"
    assert "browser_fetch_page" in body["messages"][0]["content"]


@respx.mock
async def test_json_channel_plain_answer_is_not_a_tool_call() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion(content="普通回答，不是 JSON"))
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE, protocol="json")
    response = await provider.generate([Message(role="user", content="g")])
    assert response.tool_calls == []
    assert response.content == "普通回答，不是 JSON"


@respx.mock
async def test_missing_usage_counts_zero() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_completion(content="x", usage=False))
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate([Message(role="user", content="g")])
    assert response.tokens == 0


@respx.mock
async def test_auth_error_propagates() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(401, json={"error": {"message": "bad key", "type": "auth"}})
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    with pytest.raises(openai.AuthenticationError):
        await provider.generate([Message(role="user", content="g")])


@respx.mock
async def test_wire_tool_names_match_endpoint_pattern() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json=_completion(
                tool_calls=[_tool_call(name="sandbox_run_python", arguments='{"code": "print(1)"}')]
            ),
        )
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate(
        [],
        tools=[
            {"type": "function", "function": {"name": "sandbox.run_python"}},
            {"type": "function", "function": {"name": "builtin.read_artifact"}},
        ],
    )
    body = json.loads(route.calls.last.request.content)
    for tool in body["tools"]:
        assert re.fullmatch(r"[a-zA-Z0-9_-]+", tool["function"]["name"])
    assert response.tool_calls[0].name == "sandbox.run_python"


@respx.mock
async def test_native_non_object_arguments_become_invalid_arguments() -> None:
    """C-H-006：合法 JSON 但非对象（数组/字符串/null）不得让任务失败."""
    for bad in ('["url"]', '"url"', "null"):
        respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(
                200, json=_completion(tool_calls=[_tool_call(arguments=bad)])
            )
        )
        provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
        response = await provider.generate(
            [Message(role="user", content="g")],
            tools=[{"type": "function", "function": {"name": "browser_fetch_page"}}],
        )
        assert response.tool_calls[0].arguments == {}
        assert "must be a JSON object" in (response.tool_calls[0].error or "")


@respx.mock
async def test_stream_non_object_arguments_become_invalid_arguments() -> None:
    bad = '["url"]'
    chunks = (
        "data: "
        + json.dumps(
            _stream_chunk(
                delta_tool_call={
                    "index": 0,
                    "id": "c1",
                    "function": {"name": "browser_fetch_page", "arguments": bad},
                }
            )
        )
        + "\n\n"
        + "data: "
        + json.dumps(_stream_chunk(usage={"total_tokens": 7}))
        + "\n\n"
        + "data: [DONE]\n\n"
    )
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, content=chunks))
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate_stream([Message(role="user", content="g")])
    assert response.tool_calls[0].arguments == {}
    assert "must be a JSON object" in (response.tool_calls[0].error or "")


# ---- H2：流式 token 记账（stream_options include_usage） ----


def _stream_chunk(
    content: str | None = None,
    usage: dict | None = None,
    delta_tool_call: dict | None = None,
) -> dict:
    body: dict = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    if content is not None:
        body["choices"] = [{"index": 0, "delta": {"content": content}, "finish_reason": None}]
    elif delta_tool_call is not None:
        body["choices"] = [
            {
                "index": 0,
                "delta": {"tool_calls": [delta_tool_call]},
                "finish_reason": None,
            }
        ]
    else:
        body["choices"] = []
    if usage is not None:
        body["usage"] = usage
    return body


@respx.mock
async def test_stream_requests_usage_and_counts_tokens() -> None:
    """H2：流式默认请求 include_usage，末段 usage 计入 tokens."""
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            content=(
                "data: "
                + json.dumps(_stream_chunk(content="你"))
                + "\n\n"
                + "data: "
                + json.dumps(_stream_chunk(content="好"))
                + "\n\n"
                + "data: "
                + json.dumps(
                    _stream_chunk(
                        usage={"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
                    )
                )
                + "\n\n"
                + "data: [DONE]\n\n"
            ),
        )
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE)
    response = await provider.generate_stream([Message(role="user", content="g")])
    assert response.content == "你好"
    assert response.tokens == 7

    body = json.loads(route.calls.last.request.content)
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}


@respx.mock
async def test_stream_usage_off_omits_stream_options() -> None:
    """H2：stream_usage=off 时不带 stream_options（老端点兼容）."""
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            content="data: " + json.dumps(_stream_chunk(content="x")) + "\n\ndata: [DONE]\n\n",
        )
    )
    provider = OpenAICompatibleProvider(api_key="k", model="m", base_url=BASE, stream_usage="off")
    await provider.generate_stream([Message(role="user", content="g")])
    body = json.loads(route.calls.last.request.content)
    assert "stream_options" not in body
