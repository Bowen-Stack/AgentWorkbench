"""安全收口回归：任务内可见 / 报告版本化 / 容器加固 / 绑定护栏."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import docker
import httpx
import pytest
from pydantic import ValidationError

from agent_workbench.api.main import create_app
from agent_workbench.config import Settings
from agent_workbench.core.models import ToolCall
from agent_workbench.core.registry import ToolContext, ToolRegistry
from agent_workbench.security.redact import redact_storage_payload
from agent_workbench.tools.builtin.artifacts import (
    ListArtifactsTool,
    ReadArtifactTool,
    resolve_safe,
)
from agent_workbench.tools.builtin.write_report import WriteReportTool
from agent_workbench.tools.sandbox.runner import SandboxRunPythonTool

TASK_A = "a" * 32
TASK_B = "b" * 32


def _artifact_registry(tmp_path: Path) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(ReadArtifactTool(tmp_path))
    registry.register(ListArtifactsTool(tmp_path))
    registry.register(WriteReportTool(tmp_path))
    return registry


def test_resolve_safe_tolerates_windows_extended_length_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows resolve() 对已存在路径可能带 \\\\?\\ 前缀，不应被误判为越界."""
    real_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        resolved = real_resolve(self, strict)
        if self.name == "sandbox":
            return Path("\\\\?\\" + str(resolved))
        return resolved

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    target = resolve_safe(tmp_path, "task/sandbox")
    assert target == tmp_path.resolve() / "task" / "sandbox"


async def test_read_artifact_scoped_to_task(tmp_path: Path) -> None:
    (tmp_path / TASK_A).mkdir(parents=True)
    (tmp_path / TASK_B).mkdir(parents=True)
    (tmp_path / TASK_A / "data.txt").write_text("own", encoding="utf-8")
    (tmp_path / TASK_B / "secret.txt").write_text("other-task", encoding="utf-8")
    (tmp_path / TASK_A / "trace.jsonl").write_text("{}", encoding="utf-8")
    (tmp_path / "checkpoints.db").write_bytes(b"x")
    registry = _artifact_registry(tmp_path)
    ctx = ToolContext(task_id=TASK_A, role="researcher")

    ok = await registry.call(
        "researcher", ToolCall(name="builtin.read_artifact", arguments={"path": "data.txt"}), ctx
    )
    assert ok.result == "own"

    cross = await registry.call(
        "researcher",
        ToolCall(name="builtin.read_artifact", arguments={"path": f"../{TASK_B}/secret.txt"}),
        ctx,
    )
    assert cross.error is not None
    assert "escapes" in cross.error

    internal = await registry.call(
        "researcher", ToolCall(name="builtin.read_artifact", arguments={"path": "trace.jsonl"}), ctx
    )
    assert internal.error is not None
    assert "internal" in internal.error

    listed = await registry.call(
        "researcher", ToolCall(name="builtin.list_artifacts", arguments={}), ctx
    )
    assert listed.result == "data.txt"


async def test_write_report_versioned_and_confined(tmp_path: Path) -> None:
    registry = _artifact_registry(tmp_path)
    ctx = ToolContext(task_id=TASK_A, role="supervisor")
    first = await registry.call(
        "supervisor", ToolCall(name="builtin.write_report", arguments={"content": "v1"}), ctx
    )
    second = await registry.call(
        "supervisor", ToolCall(name="builtin.write_report", arguments={"content": "v2"}), ctx
    )
    assert first.error is None and second.error is None
    report_dir = tmp_path / TASK_A / "report"
    assert sorted(p.name for p in report_dir.iterdir()) == ["report-v001.md", "report-v002.md"]
    assert (report_dir / "report-v001.md").read_text(encoding="utf-8") == "v1"

    escape = await registry.call(
        "supervisor",
        ToolCall(
            name="builtin.write_report",
            arguments={"content": "x", "filename": "../../evil.md"},
        ),
        ctx,
    )
    assert escape.error is None
    assert (report_dir / "evil-v001.md").is_file()
    assert not (tmp_path / "evil.md").exists()


async def test_write_report_masks_secret_material(tmp_path: Path) -> None:
    registry = _artifact_registry(tmp_path)
    ctx = ToolContext(task_id=TASK_A, role="supervisor")
    secret = "synthetic-report-secret"
    outcome = await registry.call(
        "supervisor",
        ToolCall(
            name="builtin.write_report",
            arguments={"content": f"凭据=api_key = {secret}", "filename": "secret.md"},
        ),
        ctx,
    )
    assert outcome.error is None
    stored = (tmp_path / TASK_A / "report" / "secret-v001.md").read_text(encoding="utf-8")
    assert secret not in stored
    assert "api_key=***redacted***" in stored


async def test_docker_container_hardened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    class FakeContainer:
        def start(self) -> None:
            pass

        def wait(self, timeout: int) -> dict:
            return {"StatusCode": 0}

        def logs(self, **kwargs) -> bytes:
            return b""

        def put_archive(self, path: str, data: bytes) -> bool:
            captured["archive_path"] = path
            captured["archive_size"] = len(data)
            return True

        def get_archive(self, path: str) -> tuple:
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w"):
                pass
            return io.BytesIO(buffer.getvalue()), {}

        def exec_run(self, command: list[str], demux: bool = False):
            captured["exec_command"] = command
            return type("ExecResult", (), {"exit_code": 0, "output": (b"", b"")})()

        def remove(self, force: bool = False) -> None:
            pass

    class FakeVolume:
        def remove(self, force: bool = False) -> None:
            pass

    class FakeVolumes:
        @staticmethod
        def create(name: str):
            captured["volume_name"] = name
            return FakeVolume()

    class FakeContainers:
        def create(self, image, **kwargs):
            captured.update(kwargs, image=image)
            return FakeContainer()

    class FakeImages:
        @staticmethod
        def get(image: str) -> None:
            return None

        @staticmethod
        def pull(image: str) -> None:
            return None

    class FakeClient:
        containers = FakeContainers()
        images = FakeImages()
        volumes = FakeVolumes()

    monkeypatch.setattr(docker, "from_env", FakeClient)
    tool = SandboxRunPythonTool(tmp_path, mode="docker", timeout_s=5)
    await tool.run(task_id=TASK_A, code="print(1)")
    assert captured["network_mode"] == "none"
    assert captured["read_only"] is True
    assert captured["user"] == "65534:65534"
    assert captured["cap_drop"] == ["ALL"]
    assert captured["pids_limit"] == 128
    assert captured["security_opt"] == ["no-new-privileges"]
    # IPC 命名空间隔离 + 文件句柄/进程数上限
    assert captured["ipc_mode"] == "private"
    assert captured["ulimits"][0]["name"] == "nofile"
    # C-E-002：仅使用随机命名卷，不得把宿主机 bind 路径交给 daemon
    volume_name = captured["volume_name"]
    assert volume_name.startswith("aw-sandbox-")
    assert captured["volumes"] == {volume_name: {"bind": "/tmp", "mode": "rw"}}
    assert captured["archive_path"] == "/tmp"
    assert captured["archive_size"] > 0


def test_non_loopback_bind_requires_api_key() -> None:
    with pytest.raises(ValidationError, match="AW_API_KEY"):
        Settings(api_host="0.0.0.0", llm_api_key=None)
    # 对外绑定 + 显式接受离线 mock 时才允许无 LLM key
    settings = Settings(api_host="0.0.0.0", api_key="k", llm_api_key=None, allow_mock=True)
    assert settings.api_key is not None
    # 对外绑定、有入站 key 但无 LLM key 且未显式允许 mock：启动拒绝
    with pytest.raises(ValidationError, match="AW_ALLOW_MOCK"):
        Settings(api_host="0.0.0.0", api_key="k", llm_api_key=None)


async def test_api_key_middleware(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            artifacts_dir=tmp_path,
            checkpoint_db=tmp_path / "ck.db",
            llm_api_key=None,
            api_key="secret-key",
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/healthz")).status_code == 200
            assert (await client.get("/api/v1/tasks")).status_code == 401
            assert (
                await client.get("/api/v1/tasks", headers={"X-API-Key": "wrong"})
            ).status_code == 401
            ok = await client.get("/api/v1/tasks", headers={"X-API-Key": "secret-key"})
            assert ok.status_code == 200
            bearer = await client.get(
                "/api/v1/tasks", headers={"Authorization": "Bearer secret-key"}
            )
            assert bearer.status_code == 200


def test_storage_redaction_masks_secrets_not_counters() -> None:
    payload = {"api_key": "sk-x", "tokens_used": 5, "content": "x" * 9000}
    out = redact_storage_payload(payload)
    assert out["api_key"] == "***redacted***"
    assert out["tokens_used"] == 5
    assert len(out["content"]) == 9000
