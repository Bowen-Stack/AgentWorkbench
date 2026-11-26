"""查询 OSV（osv.dev）中已安装 Python 包的已知漏洞——只读，不改任何文件。

用法（仓库根目录、已激活 .venv）：

    python -m pip list --format=json > pkgs.json
    python docs/audit/osv_check.py pkgs.json

阳性对照（确认查询链路有效；应当报告至少 1 条通告）：

    echo '[{"name":"jinja2","version":"2.10.0"}]' > control.json
    python docs/audit/osv_check.py control.json

pkgs.json / control.json 描述的是本机环境，不要提交。
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path


def post(url: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def main(path: str) -> None:
    pkgs = json.loads(Path(path).read_text(encoding="utf-8"))
    queries = [
        {"package": {"name": p["name"], "ecosystem": "PyPI"}, "version": p["version"]}
        for p in pkgs
        if p["name"] != "agent-workbench"
    ]
    batch = post("https://api.osv.dev/v1/querybatch", {"queries": queries})
    hits = []
    for q, res in zip(queries, batch["results"]):
        vulns = res.get("vulns", [])
        if vulns:
            hits.append((q["package"]["name"], q["version"], [v["id"] for v in vulns]))

    print(f"checked {len(queries)} packages against OSV; packages with advisories: {len(hits)}")
    for name, version, ids in hits:
        print(f"- {name}=={version}: {', '.join(ids)}")
        for vid in ids[:4]:
            try:
                detail = post(
                    "https://api.osv.dev/v1/query",
                    {"package": {"name": name, "ecosystem": "PyPI"}, "version": version},
                )
                vuln = next((v for v in detail.get("vulns", []) if v["id"] == vid), None)
                if not vuln:
                    continue
                sev = (vuln.get("database_specific") or {}).get("severity", "?")
                fixed = sorted(
                    {
                        e["fixed"]  # 修复版本挂在 range 的 event 条目上，而不是 range 本身
                        for a in vuln.get("affected", [])
                        for r in a.get("ranges", [])
                        for e in r.get("events", [])
                        if "fixed" in e
                    }
                )
                aliases = [a for a in vuln.get("aliases", []) if a.startswith("CVE")]
                print(
                    f"    {vid} sev={sev} fixed_in={fixed[-1] if fixed else '?'} "
                    f"{aliases[:1]} :: {vuln.get('summary', '')[:110]}"
                )
            except Exception as exc:  # noqa: BLE001 -- 明细查询失败不应中断整体结果
                print(f"    {vid}: detail lookup failed ({type(exc).__name__})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    main(sys.argv[1])
