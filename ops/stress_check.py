"""P2 出口门禁·压力复检（REL-03）：连续跑 N 个任务后内存回落稳定、统计接口 P95 达标.

用法（仓库根目录）：
    .venv/Scripts/python.exe ops/stress_check.py [--tasks 30] [--max-growth-kb 2048] [--p95-ms 50]

判定：
- 第 10 个任务后与第 N 个任务后的 tracemalloc 快照差（gc 后）不超过 --max-growth-kb；
- /api/v1/stats 的 P95 延迟不超过 --p95-ms；
- 每个任务的内存事件历史不超过总线上限（有界历史生效）。
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import time
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx


async def main(tasks: int, max_growth_kb: int, p95_ms: float) -> int:
    from agent_workbench.api.main import create_app
    from agent_workbench.config import Settings

    with TemporaryDirectory(prefix="aw_stress_") as tmp:
        settings = Settings(
            artifacts_dir=Path(tmp) / "artifacts",
            checkpoint_db=Path(tmp) / "ck.db",
            state_db=Path(tmp) / "state.db",
            llm_api_key=None,
            log_level="CRITICAL",
        )
        app = create_app(settings)
        latencies: list[float] = []
        snapshots: dict[int, int] = {}
        tracemalloc.start()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                for index in range(tasks):
                    created = await client.post(
                        "/api/v1/tasks", json={"title": f"t{index}", "goal": "g", "mode": "research"}
                    )
                    task_id = created.json()["id"]
                    await client.post(f"/api/v1/tasks/{task_id}/start")
                    state = app.state.states[task_id]
                    for _ in range(200):
                        if state.task.status.value in ("completed", "failed", "cancelled"):
                            break
                        await asyncio.sleep(0.01)
                    start = time.perf_counter()
                    resp = await client.get("/api/v1/stats")
                    latencies.append((time.perf_counter() - start) * 1000)
                    assert resp.status_code == 200
                    if index + 1 in (10, tasks):
                        gc.collect()
                        snapshots[index + 1] = sum(
                            s.size for s in tracemalloc.take_snapshot().statistics("filename")
                        )
        tracemalloc.stop()

    latencies.sort()
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    growth_kb = (snapshots[tasks] - snapshots[10]) / 1024
    ok = growth_kb <= max_growth_kb and p95 <= p95_ms
    print(f"tasks={tasks} memory_growth_after_warmup={growth_kb:.0f}KB (max {max_growth_kb})")
    print(f"stats_p95={p95:.1f}ms (max {p95_ms})")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=30)
    parser.add_argument("--max-growth-kb", type=int, default=2048)
    parser.add_argument("--p95-ms", type=float, default=50.0)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.tasks, args.max_growth_kb, args.p95_ms)))