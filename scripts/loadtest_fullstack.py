# ruff: noqa: T201 —— 压测脚本的职责就是把结果打到终端
"""真实 uvicorn 进程的 HTTP 压测：并发任务生命周期 + 列表读.

用法（仓库根目录，后端已启动）：
    .venv/Scripts/python.exe scripts/loadtest_fullstack.py \\
        --base-url http://127.0.0.1:8000 --concurrency 20 --tasks 60 --reads 200 --json

前置（避免压测被限流 / 并发上限挡住，且不触达真实模型）：
    AW_ALLOW_MOCK=true AW_BROWSER_MODE=fake AW_MAX_CONCURRENT_TASKS=20 \\
    AW_RATE_LIMIT_PER_MINUTE=1000 .venv/Scripts/python.exe -m uvicorn \\
        --factory agent_workbench.api.main:create_app --host 127.0.0.1 --port 8000

口径：每个任务 = `POST /api/v1/tasks` + `POST /api/v1/tasks/{id}/start` + 轮询
`GET /api/v1/tasks/{id}` 到终态；MockProvider 无真实模型延迟，只量化 HTTP + 状态机开销。
"""

from __future__ import annotations

import argparse
import json
import math
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

TERMINAL = frozenset({"completed", "failed", "cancelled"})


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return round(ordered[min(rank, len(ordered)) - 1], 2)


def stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"samples": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0}
    return {
        "samples": len(values),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "mean": round(sum(values) / len(values), 2),
    }


def execute_task(client: httpx.Client, index: int, args: argparse.Namespace) -> tuple[float, float]:
    """创建并启动一个任务，轮询到终态；返回 (提交耗时, 端到端耗时) 毫秒."""

    begin = time.perf_counter()
    created = client.post(
        "/api/v1/tasks", json={"title": f"bench-{index}", "goal": "offline benchmark task"}
    )
    created.raise_for_status()
    task_id = created.json()["id"]
    started = client.post(f"/api/v1/tasks/{task_id}/start")
    started.raise_for_status()
    submit_ms = (time.perf_counter() - begin) * 1000.0

    deadline = time.perf_counter() + args.task_timeout
    while True:
        polled = client.get(f"/api/v1/tasks/{task_id}")
        polled.raise_for_status()
        if polled.json()["status"] in TERMINAL:
            break
        if time.perf_counter() > deadline:
            raise TimeoutError(f"task {task_id} did not finish within {args.task_timeout}s")
        time.sleep(args.poll_interval)
    e2e_ms = (time.perf_counter() - begin) * 1000.0
    return submit_ms, e2e_ms


def run_tasks(args: argparse.Namespace, token: str | None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    pending: queue.Queue[int] = queue.Queue()
    for index in range(args.tasks):
        pending.put(index)
    submit_samples: list[float] = []
    e2e_samples: list[float] = []
    errors: list[str] = []
    succeeded = 0
    lock = threading.Lock()

    def worker() -> None:
        nonlocal succeeded
        with httpx.Client(
            base_url=args.base_url, timeout=args.request_timeout, headers=headers
        ) as client:
            while True:
                try:
                    index = pending.get_nowait()
                except queue.Empty:
                    return
                try:
                    submit_ms, e2e_ms = execute_task(client, index, args)
                except Exception as exc:  # noqa: BLE001 —— 压测需收集任意失败样本
                    with lock:
                        errors.append(f"{type(exc).__name__}: {exc}"[:200])
                    continue
                with lock:
                    succeeded += 1
                    submit_samples.append(submit_ms)
                    e2e_samples.append(e2e_ms)

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for _ in range(args.concurrency):
            pool.submit(worker)
    wall = time.perf_counter() - started
    return {
        "requested": args.tasks,
        "succeeded": succeeded,
        "failed": len(errors),
        "errors": errors,
        "wall_seconds": round(wall, 3),
        "throughput_per_s": round(succeeded / wall, 2) if wall > 0 else 0.0,
        "submit_ms": stats(submit_samples),
        "e2e_ms": stats(e2e_samples),
    }


def run_reads(args: argparse.Namespace, token: str | None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    pending: queue.Queue[int] = queue.Queue()
    for index in range(args.reads):
        pending.put(index)
    samples: list[float] = []
    errors: list[str] = []
    succeeded = 0
    lock = threading.Lock()

    def worker() -> None:
        nonlocal succeeded
        with httpx.Client(
            base_url=args.base_url, timeout=args.request_timeout, headers=headers
        ) as client:
            while True:
                try:
                    pending.get_nowait()
                except queue.Empty:
                    return
                begin = time.perf_counter()
                try:
                    resp = client.get("/api/v1/tasks", params={"limit": 50})
                    resp.raise_for_status()
                except Exception as exc:  # noqa: BLE001 —— 压测需收集任意失败样本
                    with lock:
                        errors.append(f"{type(exc).__name__}: {exc}"[:200])
                    continue
                elapsed = (time.perf_counter() - begin) * 1000.0
                with lock:
                    succeeded += 1
                    samples.append(elapsed)

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for _ in range(args.concurrency):
            pool.submit(worker)
    wall = time.perf_counter() - started
    return {
        "requested": args.reads,
        "succeeded": succeeded,
        "failed": len(errors),
        "errors": errors,
        "wall_seconds": round(wall, 3),
        "requests_per_s": round(succeeded / wall, 2) if wall > 0 else 0.0,
        "latency_ms": stats(samples),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--api-key", default=None, help="服务配置了 AW_API_KEY 时提供")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--tasks", type=int, default=60)
    parser.add_argument("--reads", type=int, default=200)
    parser.add_argument("--warmup-tasks", type=int, default=2)
    parser.add_argument("--read-warmup", type=int, default=20)
    parser.add_argument("--poll-interval", type=float, default=0.01)
    parser.add_argument("--task-timeout", type=float, default=60.0)
    parser.add_argument("--request-timeout", type=float, default=30.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    token = args.api_key

    with httpx.Client(base_url=args.base_url, timeout=args.request_timeout) as client:
        ready = client.get("/readyz")
        if not ready.is_success:
            print(f"server not ready: {ready.status_code} {ready.text[:200]}", file=sys.stderr)
            return 1
        for index in range(args.warmup_tasks):
            execute_task(client, -1 - index, args)
        for _ in range(args.read_warmup):
            client.get("/api/v1/tasks", params={"limit": 50}).raise_for_status()

    report = {
        "base_url": args.base_url,
        "concurrency": args.concurrency,
        "tasks": run_tasks(args, token),
        "reads": run_reads(args, token),
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        task_stats = report["tasks"]
        read_stats = report["reads"]
        print(
            f"tasks {task_stats['succeeded']}/{task_stats['requested']} "
            f"failed={task_stats['failed']} {task_stats['throughput_per_s']} tasks/s"
        )
        print(f"  submit_ms {task_stats['submit_ms']}")
        print(f"  e2e_ms {task_stats['e2e_ms']}")
        print(
            f"reads {read_stats['succeeded']}/{read_stats['requested']} "
            f"{read_stats['requests_per_s']} req/s"
        )
        print(f"  latency_ms {read_stats['latency_ms']}")
    return 0 if report["tasks"]["failed"] == 0 and report["reads"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
