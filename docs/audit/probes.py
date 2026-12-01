"""AgentWorkbench 体检探针（只读）——2026-11-26 深度体检所用，结果见 docs/AUDIT.md 附录 A。

用途
    把 AUDIT.md 中靠"动态验证"坐实的问题，用一段可重放的脚本固定下来。
    修复对应问题之后，应当把这里的现象反过来写成 backend/tests 里的回归用例。

运行
    在仓库根目录、已激活 .venv 的环境下执行：

        python docs/audit/probes.py

    需要 agent-workbench 已以可编辑模式安装（pip install -e ".[dev]"）。
    P8 / P8b 需要已执行 `playwright install chromium`；缺少时这两项显示 skipped，不影响其余探针。

安全
    - 所有产物写入系统临时目录下新建的 aw_probe_* 目录，脚本正常结束时删除；不写入项目目录。
    - P1 会故意触发沙箱的路径穿越，但穿越目标仍位于上述临时目录之内。
    - P7 只读取 approval.required 事件的载荷；被审批的代码不会执行（审批超时设为 0，fail-closed）。
    - P8 读取的"机密文件"是脚本自己生成的一段标记文本。

编号沿用编写探针时的原始标签，因此不连续（没有 P12 / P14 / P15 / P18）。

兼容性说明
    本脚本基于 2026-11-26 的代码结构编写。ARCH-02 / FUNC-04 之后，内部结构已演进
    （如 AppContainer、TaskService、TaskRepository）。直接复跑前请确认与当前
    `api/main.py` / `AppContainer` 的兼容性；已修复的问题建议优先在 backend/tests/
    中维护正式回归用例。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

results: list[tuple[str, str]] = []


def rec(name: str, finding: str) -> None:
    results.append((name, finding))


async def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="aw_probe_"))
    # 工作目录切到临时目录：任何按相对路径落盘的副作用都留在这里。
    os.chdir(tmp)

    import agent_workbench.api.main as m
    from agent_workbench.agents.base import WorkerAgent
    from agent_workbench.agents.coder import Coder
    from agent_workbench.agents.researcher import Researcher
    from agent_workbench.agents.reviewer import Reviewer
    from agent_workbench.agents.supervisor import Supervisor
    from agent_workbench.config import Settings
    from agent_workbench.core.bus import MessageBus
    from agent_workbench.core.loop import Orchestrator
    from agent_workbench.core.models import EventType, Result, ReviewVerdict, Task, ToolCall
    from agent_workbench.core.scheduler import Scheduler
    from agent_workbench.core.state import State
    from agent_workbench.llm.mock import MockProvider, research_script
    from agent_workbench.core.models import LLMResponse
    from agent_workbench.llm.provider import LLMProvider, parse_json_tool_calls
    from agent_workbench.security.egress import egress_check
    from agent_workbench.core.approval import ApprovalGate
    from agent_workbench.security.sanitize import sanitize_html
    from agent_workbench.tools import default_registry
    from agent_workbench.tools.builtin.artifacts import resolve_safe
    from agent_workbench.tools.sandbox.runner import SandboxRunPythonTool

    quiet = Settings(artifacts_dir=tmp / "s", llm_api_key=None, log_level="CRITICAL")

    # ---------- P2: run mode, unexpected provider exception ----------
    class Boom(LLMProvider):
        async def generate(self, messages, tools=None):
            raise ConnectionError("simulated LLM network failure")

    m.build_provider = lambda settings, mode="run": Boom()
    settings = quiet.model_copy(update={"artifacts_dir": tmp / "p2", "checkpoint_db": tmp / "p2" / "ck.db"})
    app = m.create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v1/tasks", json={"title": "t", "goal": "g"})
            tid = created.json()["id"]
            await client.post(f"/api/v1/tasks/{tid}/start")
            await asyncio.sleep(0.4)
            state = app.state.states[tid]
            types = [e.type.value for e in app.state.bus.history(tid)]
            rec(
                "P2 run-mode unexpected LLM exception",
                f"status={state.task.status.value} events={types}",
            )
            await asyncio.sleep(1.2)
            rec("P2 after +1.2s", f"status={app.state.states[tid].task.status.value}")

            # ---------- P4: non-numeric Last-Event-ID ----------
            async with client.stream(
                "GET", f"/api/v1/tasks/{tid}/events", headers={"Last-Event-ID": "abc"}
            ) as resp:
                rec("P4 non-numeric Last-Event-ID", f"HTTP {resp.status_code}")

            # ---------- P20: unbounded goal size accepted ----------
            big = await client.post("/api/v1/tasks", json={"title": "t", "goal": "x" * 2_000_000})
            rec("P20 2MB goal accepted", f"HTTP {big.status_code}")
    m.build_provider = lambda settings, mode="run": MockProvider()

    # ---------- P1: sandbox task_id path traversal ----------
    root = tmp / "artifacts"
    try:
        tool = SandboxRunPythonTool(root, mode="local", timeout_s=5)
        await tool.run(task_id="../outside", code="print('probe')")
        escaped = (tmp / "outside" / "sandbox" / "code.py").is_file()
        rec("P1 sandbox.run_python task_id traversal", f"code.py written OUTSIDE artifacts root: {escaped}")
    except Exception as exc:  # noqa: BLE001
        rec("P1 sandbox.run_python task_id traversal", f"exception {type(exc).__name__}: {exc}")

    # ---------- P3: plan that uses assignee=reviewer (allowed by the prompt schema) ----------
    settings = quiet.model_copy(update={"artifacts_dir": tmp / "p3"})
    bus = MessageBus(tmp / "p3")
    await bus.start()
    provider = MockProvider(
        by_role={
            "supervisor": [
                LLMResponse(
                    content=(
                        '{"subtasks": [{"id": "s1", "kind": "review", "description": "d",'
                        ' "assignee": "reviewer"}], "termination_criterion": "x"}'
                    ),
                    tokens=10,
                )
            ]
        }
    )
    registry = default_registry(tmp / "p3")
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    workers = {
        "researcher": Researcher(provider, registry, bus, settings, gate),
        "coder": Coder(provider, registry, bus, settings, gate),
    }
    sup = Supervisor(
        provider, registry, bus, settings, gate, Scheduler(workers, 2),
        Reviewer(provider, registry, bus, settings, gate),
    )
    state = State(task=Task(title="t", goal="g", mode="research"))
    await sup.run(state)
    rec("P3 plan with assignee=reviewer", f"status={state.task.status.value} error={state.error}")
    await bus.stop()

    # ---------- P5: does the Coder ever see Researcher output? ----------
    settings = quiet.model_copy(update={"artifacts_dir": tmp / "p5"})
    bus = MessageBus(tmp / "p5")
    await bus.start()
    provider = MockProvider(by_role=research_script())
    registry = default_registry(tmp / "p5")
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    workers = {
        "researcher": Researcher(provider, registry, bus, settings, gate),
        "coder": Coder(provider, registry, bus, settings, gate),
    }
    sup = Supervisor(
        provider, registry, bus, settings, gate, Scheduler(workers, 2),
        Reviewer(provider, registry, bus, settings, gate),
    )
    state = State(task=Task(title="t", goal="g", mode="research"))
    await sup.run(state)
    coder_views = [
        msgs for msgs, _ in provider.requests
        if msgs and msgs[0].role == "system" and "[role:coder]" in msgs[0].content
    ]
    dataset_line = next((x.content for x in coder_views[0] if "输入数据集" in x.content), "?")
    order = [(e.agent, e.type.value) for e in bus.history(state.task.id) if e.type is EventType.AGENT_STARTED]
    rec("P5 coder input dataset", dataset_line.replace("\n", " "))
    rec("P5 agent start order", str(order))
    await bus.stop()

    # ---------- P6: sanitize_html edge cases ----------
    rec("P6 unclosed <script>", repr(sanitize_html("<p>ok</p><script>evil()", 1000)))
    rec("P6 malformed close tag", repr(sanitize_html("<p>ok</p><script>evil2()</script >", 1000)))

    # ---------- P7: what does the human see when approving? ----------
    settings = quiet.model_copy(update={"artifacts_dir": tmp / "p7", "approval_timeout_s": 0})
    bus = MessageBus(tmp / "p7")
    await bus.start()
    provider = MockProvider(
        script=[
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        name="sandbox.run_python",
                        arguments={"task_id": "t7", "code": "import os; print(os.environ)"},
                    )
                ],
                tokens=10,
            )
        ]
    )
    from agent_workbench.tools import build_registry

    orch = Orchestrator(
        provider, build_registry(settings.model_copy(update={"sandbox_mode": "local"})),
        bus, settings, ApprovalGate(bus, 0), role="coder",
    )
    state = State(task=Task(title="t", goal="g"))
    await orch.run(state)
    ev = next(e for e in bus.history(state.task.id) if e.type is EventType.APPROVAL_REQUIRED)
    rec("P7 approval.required payload", json.dumps(ev.payload, ensure_ascii=False))
    await bus.stop()

    # ---------- P9: egress heuristic false positives ----------
    rec("P9 sha256 literal in code", repr(egress_check("digest = '" + "ab" * 32 + "'")))
    rec("P9 1100 chars of plain prose", repr(egress_check("Thequickbrownfox" * 70)))

    # ---------- P10: fenced JSON structured output ----------
    try:
        ReviewVerdict.model_validate_json('```json\n{"approved": true, "comments": ""}\n```')
        rec("P10 fenced JSON verdict", "parsed OK")
    except Exception as exc:  # noqa: BLE001
        rec("P10 fenced JSON verdict", f"{type(exc).__name__}")

    # ---------- P19: json channel misreads data as tool call ----------
    try:
        calls = parse_json_tool_calls('[{"name": "Alice", "age": 30}]')
        rec("P19 json channel on JSON answer", f"tool_calls={[c.name for c in calls]}")
    except Exception as exc:  # noqa: BLE001
        rec("P19 json channel on JSON answer", f"{type(exc).__name__}")

    # ---------- P11: sibling workers after one subtask crashes ----------
    class FastFail(WorkerAgent):
        role = "researcher"

        async def run_subtask(self, state, subtask):
            raise RuntimeError("worker crashed")

    class SlowOk(WorkerAgent):
        role = "coder"

        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.finished = False

        async def run_subtask(self, state, subtask):
            await asyncio.sleep(0.6)
            self.finished = True
            return Result(subtask_id=subtask.id, agent=self.role, summary="s", content="c")

    settings = quiet.model_copy(update={"artifacts_dir": tmp / "p11"})
    bus = MessageBus(tmp / "p11")
    await bus.start()
    provider = MockProvider(
        by_role={
            "supervisor": [
                LLMResponse(
                    content=(
                        '{"subtasks": [{"id": "s1", "kind": "research", "description": "d",'
                        ' "assignee": "researcher"}, {"id": "s2", "kind": "code",'
                        ' "description": "d", "assignee": "coder"}], "termination_criterion": "x"}'
                    ),
                    tokens=10,
                )
            ]
        }
    )
    registry = default_registry(tmp / "p11")
    gate = ApprovalGate(bus, settings.approval_timeout_s)
    slow = SlowOk(provider, registry, bus, settings, gate)
    sup = Supervisor(
        provider, registry, bus, settings, gate,
        Scheduler({"researcher": FastFail(provider, registry, bus, settings, gate), "coder": slow}, 2),
        Reviewer(provider, registry, bus, settings, gate),
    )
    state = State(task=Task(title="t", goal="g", mode="research"))
    await sup.run(state)
    rec(
        "P11 sibling worker after task.failed",
        f"status={state.task.status.value}; sibling still running right after failure: {not slow.finished}",
    )
    await asyncio.sleep(0.9)
    hist = bus.history(state.task.id)
    idx = next(i for i, e in enumerate(hist) if e.type is EventType.TASK_FAILED)
    after = [e.type.value for e in hist[idx + 1:]]
    rec("P11 after +0.9s", f"sibling finished={slow.finished}; events AFTER terminal event: {after}")
    await bus.stop()

    # ---------- P13: settings validation ----------
    try:
        bad = Settings(
            concurrency=0, max_steps=-5, budget_tokens=-1,
            llm_api_key="k", llm_base_url="", artifacts_dir=tmp / "s",
        )
        rec("P13 nonsense settings", f"accepted: concurrency={bad.concurrency} max_steps={bad.max_steps} base_url={bad.llm_base_url!r}")
    except Exception as exc:  # noqa: BLE001
        rec("P13 nonsense settings", f"rejected: {type(exc).__name__}")

    # ---------- P16/P17: cross-task artifact access ----------
    root = tmp / "cross"
    (root / "task-B").mkdir(parents=True)
    (root / "task-B" / "trace.jsonl").write_text('{"goal": "another users private goal"}', encoding="utf-8")
    (root / "checkpoints.db").write_bytes(b"SQLite format 3\x00 fake")
    registry = default_registry(root)
    call = await registry.call(
        "researcher", ToolCall(name="builtin.read_artifact", arguments={"path": "task-B/trace.jsonl"})
    )
    rec("P16 read other task trace", f"error={call.error!r} result={call.result!r}")
    call = await registry.call("researcher", ToolCall(name="builtin.list_artifacts", arguments={}))
    rec("P16 list artifacts root", (call.result or call.error or "").replace("\n", " "))
    rec("P17 resolve_safe('checkpoints.db')", str(resolve_safe(root, "checkpoints.db")).replace(str(tmp), "<tmp>"))
    try:
        resolve_safe(root, "../outside.txt")
        rec("P17 resolve_safe('../..')", "ACCEPTED (bad)")
    except ValueError as exc:
        rec("P17 resolve_safe('../..')", f"rejected: {exc}")

    # ---------- P8: browser tool scheme / redirect handling ----------
    try:
        from agent_workbench.tools.browser.playwright import PlaywrightBrowser, PlaywrightFetchPageTool

        marker = "AW_AUDIT_MARKER_7f3a9c"
        secret = tmp / "secret_probe.txt"
        secret.write_text(marker, encoding="utf-8")
        browser = PlaywrightBrowser(headless=True)
        try:
            out = await PlaywrightFetchPageTool(browser, 20_000).run(url=secret.as_uri())
            rec("P8 fetch_page file:// local file", f"local file content returned to model: {marker in out}")
        except Exception as exc:  # noqa: BLE001
            rec("P8 fetch_page file:// local file", f"blocked: {type(exc).__name__}: {str(exc)[:160]}")

        redirect_marker = "REDIRECT_TARGET_SECRET_91bd"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/redir":
                    self.send_response(302)
                    self.send_header(
                        "Location", f"http://127.0.0.1:{self.server.server_address[1]}/secret"
                    )
                    self.end_headers()
                    return
                body = redirect_marker.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        try:
            tool = PlaywrightFetchPageTool(browser, 20_000, allowlist="localhost")
            out = await tool.run(url=f"http://localhost:{port}/redir")
            rec(
                "P8b allowlist vs redirect",
                f"allowlist=localhost only; redirected to 127.0.0.1; non-allowlisted content returned: {redirect_marker in out}",
            )
        except Exception as exc:  # noqa: BLE001
            rec("P8b allowlist vs redirect", f"blocked: {type(exc).__name__}: {str(exc)[:160]}")
        finally:
            server.shutdown()
            await browser.close()
    except Exception as exc:  # noqa: BLE001
        rec("P8 browser probes", f"skipped: {type(exc).__name__}: {str(exc)[:160]}")

    # 正常结束才清理；中途抛异常时保留临时目录便于排查。
    await asyncio.to_thread(shutil.rmtree, tmp, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
    width = max(len(name) for name, _ in results)
    for name, finding in results:
        print(f"{name.ljust(width)} | {finding}")
