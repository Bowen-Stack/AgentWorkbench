"""分模块覆盖率门禁（TEST-01 / P1 出口）：整体 ≥85，core 与 security ≥95，适配层 ≥80.

读取 pytest --cov-report=json 产出的 coverage.json；CI 与本地复检共用。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

TARGETS = {
    "agent_workbench/core": 95.0,
    "agent_workbench/security": 95.0,
    "agent_workbench/llm/openai_compat.py": 80.0,
}
OVERALL = 85.0


def main(path: Path) -> int:
    report = json.loads(path.read_text(encoding="utf-8"))
    totals = report["totals"]
    ok = totals["percent_covered"] >= OVERALL
    print(f"{'ok' if ok else 'FAIL'} overall: {totals['percent_covered']:.2f}% (min {OVERALL}%)")
    files = {
        n.replace("\\", "/").removeprefix("src/"): f for n, f in report["files"].items()
    }
    for prefix, minimum in TARGETS.items():
        matched = [f for n, f in files.items() if n == prefix or n.startswith(prefix + "/")]
        stmts = sum(f["summary"]["num_statements"] for f in matched)
        covered = sum(f["summary"]["covered_lines"] for f in matched)
        pct = 100.0 * covered / stmts if stmts else 0.0
        good = bool(matched) and pct >= minimum
        print(f"{'ok' if good else 'FAIL'} {prefix}: {pct:.2f}% (min {minimum}%)")
        ok = ok and good
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "coverage.json")))