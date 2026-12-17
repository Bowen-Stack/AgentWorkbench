# ruff: noqa: T201 —— 探针脚本的职责就是把观测结果打到终端
"""验证 fake 浏览器能否取到对照任务里的真实文档页（决定「模型是否真的读到了语料」）。"""

import asyncio

from agent_workbench.config import Settings
from agent_workbench.eval.compare import REAL_TASKS
from agent_workbench.tools import default_registry


async def main() -> None:
    task = REAL_TASKS[6]  # t07: INDEX.md + CONTRIBUTING.md
    settings = Settings(_env_file=None, llm_api_key=None, artifacts_dir="artifacts/probe-fetch")
    registry = default_registry(settings.artifacts_dir, browser_pages=task.pages)
    fetch = registry.get("browser.fetch_page")
    print("tool:", type(fetch).__name__)
    for url in task.required_citations:
        result = await fetch.run(url=url) if hasattr(fetch, "run") else None
        if result is None:
            print("no run()", url)
            continue
        text = getattr(result, "content", None) or getattr(result, "text", None) or str(result)
        print(url, "->", len(text), "chars |", text[:80].replace("\n", " "))


if __name__ == "__main__":
    asyncio.run(main())
