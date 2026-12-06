# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_workflow  # noqa: E402
from test_audit_workflow import (  # noqa: E402
    _fixture_contract_response, _fixture_group_plan, _fixture_group_ruleset, _pending_summary,
    _project, _summary,
)


def _contract_response(raw: str, prompt: str, materials: list[dict], ruleset=None) -> str:
    """Attach a valid deterministic contract to a fake stage-final response."""
    from _rules import load_rules
    return _fixture_contract_response(raw, prompt, ruleset or load_rules(), materials)


def _group_review_fixture(prompt: str, finding_id: str | None = None,
                          omit_rule: str | None = None) -> tuple[str, object]:
    from _rules import load_rules

    ruleset = _fixture_group_ruleset(prompt, load_rules())
    rule_ids = [rule_id for rule_id in ruleset.ids if rule_id != omit_rule]
    rows = "\n".join(
        f"| {rule_id} | 待复核 | Fixture checked the assigned group scope. |"
        for rule_id in rule_ids
    )
    issue = (
        "\n\n### 跨项目问题\n"
        + f"### {finding_id} [B] Fixture cross-project candidate（{rule_ids[0]}）\n"
        + f"- **规则号**：`{rule_ids[0]}`\n- **等级**：`B · 主要`\n- **页码**：1\n"
        + "- **原文上下文**：fixture cross evidence\n\nFixture comparison."
        if finding_id and rule_ids else
        "\n\n### 跨项目问题\n无（fixture 检视了全部分组范围）。"
    )
    raw = (
        "## 独立跨项目核查组\n\n### 跨项目覆盖\n"
        "| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        + rows + issue
    )
    return raw, ruleset


def _install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit_workflow, "_load_builders", lambda: (
        lambda report, count, **kwargs: f"INDEX {count}\n{report}",
        lambda project, text, frontmatter, materials, index, **kwargs:
            f"PROJECT {index} {project['id']}\n{text}",
        lambda report, materials, count, reviews, **kwargs:
            "# 本次任务：全局审核与汇总\n" + json.dumps({
                "report": report,
                "materials": [{k: v for k, v in m.items() if k != "content"} for m in materials],
                "reviews": reviews,
                "cross_review": kwargs.get("cross_review"),
                "coverage": kwargs.get("coverage"),
            }, ensure_ascii=False),
    ))


def _index(*projects: tuple[str, int, int]) -> str:
    return json.dumps({"projects": [
        {"id": project_id, "title": project_id, "page_start": start, "page_end": end}
        for project_id, start, end in projects
    ], "no_projects_reason": "" if projects else "没有独立项目"}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_multiple_same_reference_queries_survive_format_retry_and_keep_raw_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    index = _index(("6.1", 1, 1))
    source = "alpha evidence value\nseparator row\nbeta evidence value\nsource end\ngamma evidence value"
    first_bad = _project("6.1", "F-001001", ("evidence.txt",)).replace("### 核查依据", "### 错误依据")
    final_project = _project("6.1", "F-001001", ("evidence.txt",)) + '\n示例：{"ordinary": true}'
    p_calls = 0
    observed_repair: list[str] = []
    raw_project_responses: list[str] = []
    materials = [{"filename": "evidence.txt", "kind": "supporting", "content": source}]

    async def submit(prompt: str) -> str:
        nonlocal p_calls
        if prompt.startswith("INDEX"):
            return index
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "PROJECT 1 6.1" in prompt:
            p_calls += 1
            if p_calls == 1:
                return json.dumps({"evidence_requests": [{"reference_id": "M01", "operation": "search", "terms": ["alpha"]}]})
            if p_calls == 2:
                return json.dumps({"evidence_requests": [{"reference_id": "M01", "operation": "search", "terms": ["beta"]}]})
            if p_calls == 3:
                response = _contract_response(first_bad, prompt, materials)
                raw_project_responses.append(response)
                return response
            if p_calls == 4:
                observed_repair.append(prompt)
                return json.dumps({"evidence_requests": [{"reference_id": "M01", "operation": "search", "terms": ["gamma"]}]})
            observed_repair.append(prompt)
            response = _contract_response(final_project, prompt, materials)
            raw_project_responses.append(response)
            return response
        if "# 本次任务：独立跨项目核查组" in prompt:
            raw, ruleset = _group_review_fixture(prompt)
            return _contract_response(raw, prompt, materials, ruleset)
        if "# 本次任务：全局审核与汇总" in prompt:
            return _summary()
        raise AssertionError(prompt[:160])

    result = await audit_workflow.execute_audit(
        "## Page 1\nreport page", materials, 1, submit, tmp_path,
    )
    assert "# 审核报告" in result
    assert len(observed_repair) == 2
    repair = observed_repair[0]
    assert "alpha evidence value" in repair and "beta evidence value" in repair
    assert "line 1" in repair and "line 3" in repair
    assert "gamma evidence value" in observed_repair[1] and "line 5" in observed_repair[1]

    files = sorted((tmp_path / "evidence").rglob("*.json"))
    assert len(files) == 3
    evidence = [json.loads(path.read_text(encoding="utf-8")) for path in files]
    assert {tuple(item["request"]["terms"]) for item in evidence} == {("alpha",), ("beta",), ("gamma",)}
    assert all(item["reference_id"] == "M01" and item["status"] == "ok" for item in evidence)
    assert all(item["locations"] and "line_start" in item["locations"][0] for item in evidence)

    raw_files = sorted((tmp_path / "raw-responses").glob("*"))
    raw_files += sorted((tmp_path / "index" / "raw-responses").glob("*"))
    assert len(raw_files) == len({p.name for p in raw_files})
    hashes = {hashlib.sha256(path.read_bytes()).hexdigest() for path in raw_files}
    request_records = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))["requests"]
    assert {r["response_sha256"] for r in request_records} <= hashes
    assert (tmp_path / "projects/001-raw.md").read_text(encoding="utf-8") == raw_project_responses[0]
    assert (tmp_path / "projects/001-retry-raw.md").read_text(encoding="utf-8") == raw_project_responses[1]
    assert final_project.endswith('{"ordinary": true}')
    paths = [str(path.relative_to(tmp_path)).replace("\\", "/") for path in files]
    assert len(paths) == len(set(paths))
    assert any("retry" in path for path in paths) and any("retry" not in path for path in paths)


@pytest.mark.asyncio
async def test_repeated_request_after_no_progress_fails_project_and_continues_independent_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    calls = 0
    cross_calls = 0
    summary_calls = 0
    request = '{"evidence_requests":[{"reference_id":"M01","operation":"search","terms":["needle"]}]}'

    async def submit(prompt: str) -> str:
        nonlocal calls, cross_calls, summary_calls
        if prompt.startswith("INDEX"):
            return _index(("6.1", 1, 1))
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "PROJECT 1 6.1" in prompt:
            calls += 1
            return request
        if "# 本次任务：独立跨项目核查组" in prompt:
            cross_calls += 1
            raw, ruleset = _group_review_fixture(prompt)
            return _contract_response(raw, prompt, [], ruleset)
        if "# 本次任务：全局审核与汇总" in prompt:
            summary_calls += 1
            return _pending_summary()
        raise AssertionError(prompt[:160])

    result = await audit_workflow.execute_audit(
        "## Page 1\nbody", [{"filename": "x.txt", "content": "needle value"}], 1, submit, tmp_path,
    )
    assert calls == 3
    assert cross_calls > 0 and summary_calls > 0
    assert "审核报告" in result and "待复核" in result
    assert "**总评：通过**" not in result
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["evidence_protocol_errors"][0]["error"] == "model_repeated_request_after_no_new_content_notice"
    assert manifest["projects"][0]["status"] == "failed"
    assert manifest["unavailable_project_scopes"][0]["scope_id"] == "project:6.1"
    assert manifest["unavailable_project_scopes"][0]["request_sequences"]
    assert manifest["cross_group_plan"]["status"] == "complete"
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    project_stage = coverage["project_stages"]["6.1"]
    assert project_stage["status"] == "failed"
    assert project_stage["returned"] and not project_stage["validated"]
    assert all(request["status"] == "received" for request in coverage["pages"][0]["project_requests"])


@pytest.mark.asyncio
async def test_concurrent_project_raw_responses_have_unique_paths_and_correct_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    peak = 0
    active = 0

    async def submit(prompt: str) -> str:
        nonlocal active, peak
        if prompt.startswith("INDEX"):
            return _index(("6.1", 1, 1), ("6.2", 2, 2))
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "# 本次任务：独立跨项目核查组" in prompt:
            raw, ruleset = _group_review_fixture(prompt)
            return _contract_response(raw, prompt, [], ruleset)
        if "# 本次任务：全局审核与汇总" in prompt:
            return _summary()
        match = re.search(r"PROJECT (\d+) (6\.\d)", prompt)
        assert match, prompt[:100]
        active += 1
        peak = max(peak, active)
        number, project_id = int(match.group(1)), match.group(2)
        await asyncio.sleep(0.03 if number == 1 else 0.01)
        active -= 1
        return _contract_response(_project(project_id, f"F-{number:03d}001", ()), prompt, [])

    await audit_workflow.execute_audit("## Page 1\none\n## Page 2\ntwo", [], 2, submit, tmp_path)
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["cross_group_plan"]["status"] == "complete"
    assert manifest["cross_review"]["status"] == "complete"
    assert manifest["cross_review"]["groups"][0]["status"] == "complete"
    records = [r for r in manifest["requests"] if r["stage"].startswith("project-review")]
    raw_names = [r["raw_response_file"] for r in records]
    assert peak == 2
    assert len(raw_names) == len(set(raw_names)) == 2
    for request in records:
        body = (tmp_path / request["raw_response_file"]).read_bytes()
        assert hashlib.sha256(body).hexdigest() == request["response_sha256"]
        assert body.decode("utf-8").startswith("## 项目")


@pytest.mark.asyncio
async def test_no_project_cross_review_reads_all_pages_and_summary_gets_no_raw_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary_inputs: list[str] = []
    monkeypatch.setattr(audit_workflow, "_load_builders", lambda: (
        lambda report, count, **kwargs: f"INDEX {count}\n{report}",
        lambda *args, **kwargs: "unused project prompt",
        lambda report, materials, count, reviews, **kwargs: (
            summary_inputs.append(json.dumps({
                "report": report,
                "materials": [{k: v for k, v in m.items() if k != "content"} for m in materials],
                "reviews": reviews,
                "cross_review": kwargs.get("cross_review"),
                "coverage": kwargs.get("coverage"),
            }, ensure_ascii=False)) or "SUMMARY"),
    ))
    prompts: list[str] = []
    cross_calls = 0
    report = "## Page 1\nREPORT-SECRET-PAGE-ONE\n### detail\nPage one detail.\n## Page 2\nREPORT-SECRET-PAGE-TWO\nPage two detail."
    source = "SOURCE-SECRET\nneedle source fact\nsource tail"

    async def submit(prompt: str) -> str:
        nonlocal cross_calls
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return _index()
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "# 本次任务：独立跨项目核查组" in prompt:
            cross_calls += 1
            if cross_calls == 1:
                return json.dumps({"evidence_requests": [{
                    "reference_id": "REPORT", "operation": "read", "page_start": 1, "page_end": 2,
                }]}, ensure_ascii=False)
            assert "REPORT-SECRET-PAGE-ONE" in prompt and "REPORT-SECRET-PAGE-TWO" in prompt
            raw, ruleset = _group_review_fixture(prompt)
            return _contract_response(raw, prompt, [
                {"filename": "source.txt", "kind": "supporting", "content": source},
            ], ruleset)
        if "SUMMARY" in prompt:
            return _summary()
        raise AssertionError(prompt[:100])

    await audit_workflow.execute_audit(
        report, [{"filename": "source.txt", "kind": "supporting", "content": source}], 2, submit, tmp_path,
    )
    initial_cross = next(p for p in prompts if "# 本次任务：独立跨项目核查组" in p)
    assert "REPORT-SECRET-PAGE-ONE" in initial_cross and "REPORT-SECRET-PAGE-TWO" in initial_cross
    summary = summary_inputs[0]
    assert "REPORT-SECRET-PAGE-ONE" not in summary and "REPORT-SECRET-PAGE-TWO" not in summary
    assert "SOURCE-SECRET" not in summary and "source tail" not in summary
    assert "source.txt" in summary
    assert cross_calls == 2
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    assert coverage["cross_review_pages"] == [[1, 2]]
    assert coverage["rule_ids"]


@pytest.mark.asyncio
async def test_cross_finding_namespace_is_summary_candidate_and_missing_rule_stays_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    from _rules import load_rules

    missing_rule = load_rules().ids[0]
    captured_summary: list[str] = []
    monkeypatch.setattr(audit_workflow, "_load_builders", lambda: (
        lambda report, count, **kwargs: f"INDEX {count}\n{report}",
        lambda project, text, frontmatter, materials, index, **kwargs: f"PROJECT {index} {project['id']}\n{text}",
        lambda report, materials, count, reviews, **kwargs: (
            captured_summary.append("# 本次任务：全局审核与汇总\n" + str(kwargs.get("cross_review")) + "\n" + str(kwargs.get("coverage")))
            or "SUMMARY"
        ),
    ))

    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return _index(("6.1", 1, 1))
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "PROJECT 1 6.1" in prompt:
            return _project("6.1", "F-001001", ())
        if "# 本次任务：独立跨项目核查组" in prompt:
            result, ruleset = _group_review_fixture(
                prompt, finding_id="F-002-001", omit_rule=missing_rule,
            )
            return _contract_response(result, prompt, [], ruleset)
        if "SUMMARY" in prompt:
            return _summary().replace("F-000001", "F-R01-0001")
        raise AssertionError(prompt[:100])

    result = await audit_workflow.execute_audit("## Page 1\nbody", [], 1, submit, tmp_path)
    assert "F-002-001" in captured_summary[0] and "F-R01-0001" in result
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["cross_review"]["finding_ids"] == ["F-002-001"]
    assert manifest["cross_review"]["groups"][0]["status"] == "needs_review"
    assert f"cross_review_rule_missing:{missing_rule}" in manifest["cross_review"]["rule_warnings"]
    assert manifest["cross_review"]["rule_responses"].get(missing_rule, {}).get("status") != "responded"
    assert f"| {missing_rule} |" in result and "待复核" in result
    assert f"| {missing_rule} | 模块 | 检查项 | B | 通过 | 证据 |" not in result
