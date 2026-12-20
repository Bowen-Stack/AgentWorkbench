"""record/replay：把 LLM 轨迹录为 fixture，离线确定性回归.

索引键 = agent 角色 + 角色内步序 + messages_hash；消息归一化时把随机
tool_call id 映射为序号，保证跨运行哈希稳定。回放严格匹配，miss 即报错。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from agent_workbench.core.models import LLMResponse, Message, utcnow
from agent_workbench.llm.provider import LLMProvider

_ROLE_TAG = re.compile(r"\[role:(\w+)\]")


class ReplayMissError(Exception):
    pass


def role_of(messages: list[Message]) -> str:
    if messages and messages[0].role == "system":
        match = _ROLE_TAG.search(messages[0].content)
        if match:
            return match.group(1)
    return "generic"


_TASK_ID = re.compile(r"task_id=[0-9a-f]{32}")


def messages_hash(messages: list[Message]) -> str:
    id_map: dict[str, str] = {}
    normalized: list[dict[str, Any]] = []
    for message in messages:
        item: dict[str, Any] = {
            "role": message.role,
            "content": _TASK_ID.sub("task_id=<run>", message.content),
        }
        if message.tool_calls:
            item["tool_calls"] = [
                {"name": c.name, "arguments": c.arguments} for c in message.tool_calls
            ]
            for index, call in enumerate(message.tool_calls):
                id_map[call.id] = f"call_{index}"
        if message.tool_call_id:
            item["tool_call_id"] = id_map.get(message.tool_call_id, message.tool_call_id)
        normalized.append(item)
    payload = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class RecordingProvider(LLMProvider):
    def __init__(self, inner: LLMProvider, path: Path) -> None:
        self._inner = inner
        self._path = Path(path)
        self._counters: dict[str, int] = {}

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        response = await self._inner.generate(messages, tools)
        role = role_of(messages)
        step = self._counters.get(role, 0) + 1
        self._counters[role] = step
        record = {
            "role": role,
            "step": step,
            "messages_hash": messages_hash(messages),
            "response": json.loads(response.model_dump_json()),
            "ts": utcnow().isoformat(),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return response


class ReplayProvider(LLMProvider):
    def __init__(self, path: Path) -> None:
        self._index: dict[tuple[str, int, str], LLMResponse] = {}
        self._counters: dict[str, int] = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            key = (record["role"], record["step"], record["messages_hash"])
            self._index[key] = LLMResponse.model_validate(record["response"])

    async def generate(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        role = role_of(messages)
        step = self._counters.get(role, 0) + 1
        self._counters[role] = step
        key = (role, step, messages_hash(messages))
        if key not in self._index:
            raise ReplayMissError(f"no recorded response for {key}")
        return self._index[key]
