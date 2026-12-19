#!/usr/bin/env python3
"""汇总本地已安装的 Python 依赖与前端 npm 依赖许可证，生成 THIRD-PARTY-LICENSES.md。

用法（仓库根目录）：
    python ops/gen-third-party-licenses.py
    python ops/gen-third-party-licenses.py --site-packages /path/to/site-packages

Python 部分读取 site-packages/*.dist-info/METADATA（默认 .venv/Lib/site-packages；
Linux/macOS 为 .venv/lib/pythonX.Y/site-packages，可用 --site-packages 指定）；
前端部分读取 frontend/package-lock.json 中每个包的 license 字段。
.venv 与 node_modules 是本机的 gitignored 产物，本脚本只是「可复现地汇总」的工具，不是 CI 门禁；
带版本与哈希的权威清单是 .github/workflows/sbom.yml 产出的可下载 SBOM artifact。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SITE_PACKAGES = ROOT / ".venv" / "Lib" / "site-packages"
FRONTEND_LOCK = ROOT / "frontend" / "package-lock.json"
PROJECT = "AgentWorkbench"
PROJECT_LICENSE = "MIT License（见 LICENSE）"
OWN_DISTS = {"agent-workbench", "agent_workbench"}
OUTPUT = ROOT / "THIRD-PARTY-LICENSES.md"


def license_of(metadata: Path) -> str:
    if not metadata.is_file():
        return "未声明（见发行包内 LICENSE）"
    text = metadata.read_text(encoding="utf-8", errors="replace")
    expr = re.search(r"^License-Expression:\s*(.+)$", text, re.M)
    if expr:
        return expr.group(1).strip()
    classifiers = re.findall(r"^Classifier:\s*License :: (.+)$", text, re.M)
    if classifiers:
        return classifiers[-1].split(" :: ")[-1].strip()
    plain = re.search(r"^License:\s*(.*)$", text, re.M)
    if plain:
        value = plain.group(1).strip()
        if value and len(value) < 80:
            return value
    return "未声明（见发行包内 LICENSE）"


def _frontend_packages() -> dict[str, list[tuple[str, str]]]:
    """Read frontend/package-lock.json v2/v3 'packages' entries."""
    buckets: dict[str, list[tuple[str, str]]] = defaultdict(list)
    if not FRONTEND_LOCK.is_file():
        return buckets
    data = json.loads(FRONTEND_LOCK.read_text(encoding="utf-8"))
    seen: set[tuple[str, str]] = set()
    for key, meta in (data.get("packages") or {}).items():
        if not key or "node_modules/" not in key:
            continue
        name = key.rsplit("node_modules/", 1)[-1]
        version = str(meta.get("version") or "")
        if not name or not version or (name, version) in seen:
            continue
        seen.add((name, version))
        lic = str(meta.get("license") or "").strip()
        buckets[lic or "未声明（见发行包内 LICENSE）"].append((name, version))
    return buckets


def _append_bucket_section(lines: list[str], heading: str, buckets: dict[str, list[tuple[str, str]]]) -> None:
    for lic in sorted(buckets, key=str.lower):
        entries = sorted(buckets[lic])
        lines += [f"{heading} {lic}（{len(entries)}）", "", "| 组件 | 版本 |", "| --- | --- |"]
        lines += [f"| `{name}` | `{version}` |" for name, version in entries]
        lines.append("")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site-packages",
        type=Path,
        default=DEFAULT_SITE_PACKAGES,
        help="已安装 Python 包的 site-packages 目录（默认 .venv/Lib/site-packages）",
    )
    args = parser.parse_args()
    site_packages: Path = args.site_packages
    if not site_packages.is_dir():
        print(f"未找到 {site_packages}；请先创建本地 .venv 并安装依赖，或用 --site-packages 指定。", file=sys.stderr)
        return 1
    buckets: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for info in sorted(site_packages.glob("*.dist-info")):
        stem = info.name[: -len(".dist-info")]
        if "-" not in stem:
            continue
        name, version = stem.split("-", 1)
        if name.replace("_", "-").lower() in OWN_DISTS:
            continue
        buckets[license_of(info / "METADATA")].append((name.replace("_", "-"), version))
    total = sum(len(v) for v in buckets.values())
    fe_buckets = _frontend_packages()
    fe_total = sum(len(v) for v in fe_buckets.values())
    lines = [
        f"# Third-Party Licenses — {PROJECT}",
        "",
        f"本仓库自身采用 {PROJECT_LICENSE}。",
        "",
        "本清单由 `ops/gen-third-party-licenses.py` 生成：",
        "",
        "```bash",
        "python ops/gen-third-party-licenses.py                    # 默认读取 .venv/Lib/site-packages",
        "python ops/gen-third-party-licenses.py --site-packages <site-packages 路径>",
        "```",
        "",
        "- Python 部分从 site-packages 的 `*.dist-info/METADATA` 实际读取 `License-Expression` /",
        "  License Classifier / `License` 字段，按许可证类别分组；",
        "- 前端部分从 `frontend/package-lock.json` 的 `packages[*].license` 字段读取，按许可证类别分组。",
        "",
        "**权威且带版本与哈希的清单**是 `.github/workflows/sbom.yml` 产出的可下载 SBOM artifact；",
        "若此处与发行包内 `LICENSE` / `METADATA` 不一致，以发行包内文本为准。",
        "本文件不构成法律意见。",
        "",
        f"共识别 {total} 个 Python 第三方发行包（{len(buckets)} 类许可证声明）"
        f"、{fe_total} 个前端 npm 包（{len(fe_buckets)} 类许可证声明）。",
        "",
        "## Python 依赖",
        "",
    ]
    _append_bucket_section(lines, "###", buckets)
    lines += ["## 前端依赖（npm）", ""]
    if fe_buckets:
        _append_bucket_section(lines, "###", fe_buckets)
    else:
        lines += ["未找到 `frontend/package-lock.json`。", ""]
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"wrote {OUTPUT} ({total} python packages, {fe_total} npm packages, "
        f"{len(buckets)}+{len(fe_buckets)} license groups)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
