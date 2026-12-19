"""评测 harness 确定性回归：离线 golden set 门禁 + 引用回访核验 + 卫生."""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx

from agent_workbench.config import Settings
from agent_workbench.core.models import Citation, LLMResponse, QualityStatus, Result, ToolCall
from agent_workbench.eval.fixtures import serve_pages
from agent_workbench.eval.golden import GOLDEN_SET, GoldenTask, make_script
from agent_workbench.eval.judge import OfflineJudge, verify_citations
from agent_workbench.eval.runner import (
    CaseReport,
    cleanup_eval_artifacts,
    gate,
    localize_task,
    run_case,
    run_offline,
)
from agent_workbench.eval.urls import citation_urls_match, normalize_citation_url
from agent_workbench.llm.mock import MockProvider


async def test_offline_golden_gate(tmp_path: Path) -> None:
    reports = await run_offline(tmp_path)
    assert len(reports) == len(GOLDEN_SET) >= 5
    assert all(r.completed for r in reports)
    # 评审通过才计入 task_success；golden 脚本评审 approved=true
    assert all(r.quality_status is QualityStatus.PASSED for r in reports)
    assert all(r.task_success for r in reports)
    assert all(r.judge.score == 1.0 for r in reports)
    assert all(r.citations_total > 0 and r.citations_verified == r.citations_total for r in reports)
    assert gate(reports)


def test_gate_rejects_quality_failed_even_when_execution_completed() -> None:
    """核心回归：评审失败的任务即便 execution=COMPLETED 也不得计入成功/过门禁。"""
    base = CaseReport(
        task_id="g-fail",
        completed=True,
        judge=OfflineJudge().score(GOLDEN_SET[0], GOLDEN_SET[0].goal),
        citations_verified=1,
        citations_total=1,
        quality_status=QualityStatus.FAILED,
        task_success=False,
    )
    assert base.completed is True  # 执行轴：跑完了
    assert base.task_success is False  # 质量轴：不算成功
    assert not gate([base])

    # 只验证双轴口径本身，不叠加 judge 均分门槛（min_mean=0）
    passed = base.model_copy(update={"quality_status": QualityStatus.PASSED, "task_success": True})
    assert gate([passed], min_mean=0.0)


def test_golden_set_is_diverse() -> None:
    """任务形态不再单一——多页依赖链与列表结构化页面必须在场."""
    assert len({t.goal for t in GOLDEN_SET}) == len(GOLDEN_SET)
    assert any(len(t.required_citations) > 1 for t in GOLDEN_SET)
    assert any("<li>" in html for t in GOLDEN_SET for html in t.pages.values())
    multi = next(t for t in GOLDEN_SET if len(t.required_citations) > 1)
    script = make_script(multi)
    fetches = [
        c for r in script["researcher"] for c in r.tool_calls if c.name == "browser.fetch_page"
    ]
    assert [c.arguments["url"] for c in fetches] == multi.required_citations


def test_citation_verification_rejects_mismatch() -> None:
    task = GOLDEN_SET[0]
    good = Result(
        subtask_id="s1",
        agent="researcher",
        summary="s",
        content="c",
        citations=[
            Citation(
                url=task.required_citations[0],
                excerpt=(
                    '<untrusted_source url="x">\n'
                    "2026 年 LLM Agent 框架趋势：多 Agent 监督式协作\n"
                    "</untrusted_source>"
                ),
            )
        ],
    )
    verified, total = verify_citations(task, [good])
    assert (verified, total) == (1, 1)

    bad = good.model_copy(
        update={
            "citations": [
                Citation(url=task.required_citations[0], excerpt="完全不存在的摘录内容_xyz")
            ]
        }
    )
    verified, total = verify_citations(task, [bad])
    assert (verified, total) == (0, 1)


def test_gate_rejects_incomplete() -> None:
    reports = []
    assert not gate(reports)


def test_citation_verification_normalizes_rendered_whitespace() -> None:
    """真实浏览器 inner_text 的换行块边界 vs 解析器空格连接：归一后仍须核验通过."""
    task = GOLDEN_SET[4]
    rendered = (
        "检索召回评测指标\nrecall@k：前 k 条结果覆盖相关文档的比例\n"
        "precision@k：前 k 条结果中相关文档的占比"
    )
    result = Result(
        subtask_id="s1",
        agent="researcher",
        summary="s",
        content="c",
        citations=[
            Citation(
                url=task.required_citations[0],
                excerpt=f'<untrusted_source url="x">\n{rendered}\n</untrusted_source>',
            )
        ],
    )
    assert verify_citations(task, [result]) == (1, 1)


def test_offline_judge_partial() -> None:
    task = GOLDEN_SET[0]
    score = OfflineJudge().score(task, "只有 多 Agent 一个词")
    assert score.score == 0.5


def test_localize_task_rewrites_urls() -> None:
    task = GOLDEN_SET[3]
    local = localize_task(task, "http://127.0.0.1:9999")
    assert all(u.startswith("http://127.0.0.1:9999/") for u in local.pages)
    assert local.required_citations == [
        "http://127.0.0.1:9999/eval-offline",
        "http://127.0.0.1:9999/eval-online",
    ]
    assert (
        local.pages["http://127.0.0.1:9999/eval-offline"]
        == task.pages["https://example.com/eval-offline"]
    )


def test_serve_pages_roundtrip() -> None:
    with serve_pages({"https://example.com/x": "<p>伺服内容</p>"}) as base:
        resp = httpx.get(f"{base}/x")
        assert resp.status_code == 200
        assert "伺服内容" in resp.text
        assert httpx.get(f"{base}/missing").status_code == 404


def test_serve_pages_ignores_query_parameters() -> None:
    """AW-N2: a model may append query params when fetching a fixture page."""
    with serve_pages({"https://example.com/x": "<p>伺服内容</p>"}) as base:
        for query in ("?utm_source=model", "?a=1&b=2"):
            resp = httpx.get(f"{base}/x{query}")
            assert resp.status_code == 200
            assert "伺服内容" in resp.text
        assert httpx.get(f"{base}/missing?utm_source=model").status_code == 404


def test_normalize_citation_url_contract() -> None:
    """忽略查询参数/片段、协议与主机大小写、末尾斜杠；其他差异仍不匹配."""
    assert (
        normalize_citation_url("HTTPS://EXAMPLE.COM:8443/x/?utm=1#frag")
        == "https://example.com:8443/x"
    )
    assert citation_urls_match("https://example.com/x/?a=1#f", "https://example.com/x")
    assert citation_urls_match("https://example.com/", "https://example.com")
    assert not citation_urls_match("https://example.com/y?a=1", "https://example.com/x")
    assert not citation_urls_match("https://other.example/x?a=1", "https://example.com/x")
    assert not citation_urls_match("http://example.com/x", "https://example.com/x")
    assert not citation_urls_match("https://example.com/X", "https://example.com/x")


def test_verify_citations_matches_fixture_page_ignoring_query_and_fragment() -> None:
    task = GOLDEN_SET[0]
    query_url = task.required_citations[0] + "?task_id=abc#section"
    result = Result(
        subtask_id="s1",
        agent="researcher",
        summary="s",
        content="c",
        citations=[
            Citation(
                url=query_url,
                excerpt=(
                    '<untrusted_source url="x">\n'
                    "2026 年 LLM Agent 框架趋势：多 Agent 监督式协作\n"
                    "</untrusted_source>"
                ),
            )
        ],
    )
    assert verify_citations(task, [result]) == (1, 1)


async def test_run_case_accepts_query_param_citation_for_required_url(tmp_path: Path) -> None:
    """AW-N2 残留回归：引用 URL 带查询参数/片段仍计入必引 URL 成功判定."""
    base_url = "https://example.com/x"
    query_url = base_url + "?task_id=abc#section"
    page = "<html><body><p>测试关键词与引用内容。</p></body></html>"
    task = GoldenTask(
        id="q-url",
        goal="调研测试关键词",
        pages={base_url: page, query_url: page},
        required_keywords=["测试关键词"],
        required_citations=[base_url],
    )
    plan = (
        '{"subtasks": [{"id": "s1", "kind": "research", "description": "抓取", '
        '"assignee": "researcher"}], "termination_criterion": "完成"}'
    )
    script = {
        "supervisor": [
            LLMResponse(content=plan, tokens=1),
            LLMResponse(content=f"# 报告\n\n测试关键词。\n\n引用：{base_url}", tokens=1),
        ],
        "researcher": [
            LLMResponse(
                tool_calls=[ToolCall(name="browser.fetch_page", arguments={"url": query_url})],
                tokens=1,
            ),
            LLMResponse(content="测试关键词结论", tokens=1),
        ],
    }
    settings = Settings(
        _env_file=None,
        artifacts_dir=tmp_path / "q-url",
        checkpoint_db=tmp_path / "q-url" / "ck.db",
        llm_api_key=None,
    )
    report = await run_case(task, settings, MockProvider(by_role=script), OfflineJudge())
    assert report.completed is True
    assert report.quality_status is QualityStatus.PASSED
    assert report.task_success is True
    assert report.citations_verified == report.citations_total == 1


def test_cleanup_eval_artifacts_retention(tmp_path: Path) -> None:
    now = time.time()
    for i in range(7):
        run = tmp_path / f"eval-2026010{i}-000000"
        run.mkdir()
        (run / "trace.jsonl").write_text("{}", encoding="utf-8")
        age = (7 - i) * 86_400  # 最旧 7 天
        os.utime(run, (now - age, now - age))
    other = tmp_path / "not-eval"
    other.mkdir()

    removed = cleanup_eval_artifacts(tmp_path, keep_last=5, max_age_days=7)
    # 超出 keep_last 的 2 个 + 超龄的 1 个（与超量重叠）→ 最旧 2 个被清理
    assert len(removed) == 2
    assert not (tmp_path / "eval-20260100-000000").exists()
    assert (tmp_path / "eval-20260106-000000").exists()
    assert other.exists()
    assert cleanup_eval_artifacts(tmp_path / "missing") == []
