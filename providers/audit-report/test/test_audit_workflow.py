# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest
import pymupdf

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_workflow  # noqa: E402
from review_reason import normalize_review_coverage_reasons  # noqa: E402
from run_document_audit import normalize_publishable_report, validate_markdown  # noqa: E402


_ORIGINAL_EXECUTE_AUDIT = audit_workflow.execute_audit


def test_contract_demotion_reads_rule_from_finding_body_and_scopes_reasons() -> None:
    markdown = "\n".join([
        "| 规则号 | 结果 | 说明 |", "| --- | --- | --- |",
        "| R01 | 通过 | 已确认 |", "| R02 | 通过 | 已确认 |", "",
        "### F-001-001 [B] 风险一", "- **规则号**：`R01`", "详情。", "",
        "### F-001-002 [B] 风险二", "- **规则号**：`R02`", "详情。",
    ])
    errors = {
        "R01": ["rule:R01: PASS requires evidence"],
        "R02": ["rule:R02: evidence range not exposed to stage"],
    }

    result = audit_workflow._demote_contract_affected(
        markdown, errors, errors["R01"] + errors["R02"], "项目审核",
    )

    assert "### F-001-001 [B] 风险一 [待复核：来源位置尚未核实]" in result
    assert "### F-001-002 [B] 风险二 [待复核：来源位置尚未核实]" in result
    assert "| R01 | 待复核 |" in result
    assert "| R02 | 待复核 |" in result
    assert audit_workflow._contract_affected_finding_ids(result) == ["F-001-001", "F-001-002"]
    assert result.index("F-001-001") < result.index("来源位置尚未核实")
    # The per-finding note follows the source-validation error for its own rule.
    first_note = result.split("### F-001-001", 1)[1].split("### F-001-002", 1)[0]
    second_note = result.split("### F-001-002", 1)[1]
    assert "没有列出可核对的来源位置" in first_note
    assert "不在本次实际提交给审核的原文范围内" in second_note


def test_contract_error_rules_resolves_fact_ids_containing_colons() -> None:
    fact = {"id": "asset:serial:7", "rule_ids": ["R01"]}
    result = audit_workflow._contract_error_rules(
        ["fact:asset:serial:7: invalid or unknown evidence range"],
        {"facts": [fact]}, ["R01", "R02"],
        {"R01": "通过", "R02": "通过"},
    )

    assert list(result) == ["R01"]


def test_stage_evidence_persists_exact_rule_definition_metadata(tmp_path: Path) -> None:
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    stage = StageEvidence("cross-group-001", EvidenceStore([], "", 0))
    rule_definitions = {
        "rule_ids": ["R07"], "definitions_sha256": "expected-hash",
        "source_refs": [{"rule_id": "R07", "source_document_id": "doc-7",
                         "source_position": "Sheet1:9"}],
    }
    manifest: dict = {}

    evidence_file = audit_workflow._save_stage_evidence(
        tmp_path, stage, manifest, rule_definitions,
    )

    persisted = json.loads((tmp_path / evidence_file).read_text(encoding="utf-8"))
    assert persisted["rule_definitions"] == rule_definitions
    assert manifest["stage_provenance"]["cross-group-001"]["rule_definitions"] == rule_definitions


def test_coverage_uses_actual_requests_and_stage_state_not_placeholders() -> None:
    ruleset = type("Rules", (), {"ids": ["R01"]})()
    projects = [{"id": "P1", "page_start": 1, "page_end": 1, "status": "failed",
                 "failure_kind": "execution_error", "source_materials": ["M01"],
                 "failure_scope": {"project_id": "P1", "page_ranges": [[1, 1]],
                                   "rule_ids": ["R01"], "material_ids": ["M01"]}}]
    planner_only = [{"stage": "cross-group-plan", "sequence": 1,
                     "source_pages": [2], "status": "received"}]
    placeholder = audit_workflow._coverage_ledger(
        3, projects, ruleset, {}, "### 分组结果\n待复核", requests=planner_only,
        cross_review_record={"status": "needs_review", "groups": []},
    )
    assert placeholder["pages"][1]["submitted_to_cross"] is False
    assert placeholder["pages"][1]["cross_review"]["status"] == "not_submitted"
    assert placeholder["pages"][1]["cross_review"]["validated"] is False
    assert placeholder["pages"][0]["submitted_to_project"] == []
    assert placeholder["project_stages"]["P1"]["validated"] is False

    requests = planner_only + [
        {"stage": "project-review:P1", "scope_id": "project-review:P1", "project_id": "P1",
         "sequence": 2, "source_pages": [1], "status": "received"},
        {"stage": "project-review:P1:evidence-001", "scope_id": "project-review:P1",
         "project_id": "P1", "sequence": 3, "source_pages": [1], "status": "received"},
        {"stage": "cross-group-1000:evidence-001", "scope_id": "cross-group-1000",
         "sequence": 4, "source_pages": [2], "status": "received"},
        {"stage": "cross-group-1001", "scope_id": "cross-group-1001",
         "sequence": 5, "source_pages": [2], "status": "received"},
        {"stage": "cross-group-1000:evidence-002", "scope_id": "cross-group-1000",
         "sequence": 6, "source_pages": [2, 3], "status": "received"},
    ]
    actual = audit_workflow._coverage_ledger(
        5, projects, ruleset, {}, requests=requests,
        cross_review_record={"groups": [
            {"group": {"id": "G1", "unassigned_pages": [2]},
             "stage_id": "cross-group-1000", "status": "needs_review"},
            {"group": {"id": "G2", "unassigned_pages": [2]},
             "stage_id": "cross-group-1001", "status": "complete"},
            {"group": {"id": "G3", "project_ids": ["P1"]},
             "stage_id": "cross-group-1002", "status": "complete"},
        ]},
        stage_provenance={"cross-group-1000": {"resolved_source_pages": [3, 5]}},
    )
    assert actual["pages"][0]["submitted_to_project"] == ["P1"]
    assert len(actual["pages"][0]["project_requests"]) == 2
    assert actual["pages"][1]["submitted_to_cross"] is True
    assert actual["pages"][1]["cross_review"]["validated"] is False
    assert actual["pages"][1]["cross_review"]["validated_group_ids"] == ["G2"]
    assert actual["pages"][1]["cross_review"]["failed_group_ids"] == ["G1"]
    assert actual["pages"][0]["cross_review"]["validated"] is False
    assert actual["pages"][0]["cross_review"]["failed_group_ids"] == ["G3"]
    assert actual["pages"][2]["submitted_to_cross"] is True
    assert actual["pages"][4]["submitted_to_cross"] is False
    assert [group["request_sequences"] for group in actual["cross_groups"]] == [[4, 6], [5], []]

    before_continuation = audit_workflow._coverage_ledger(
        5, projects, ruleset, {}, requests=requests[:-1],
        cross_review_record={"groups": [{
            "group": {"id": "G1", "unassigned_pages": [2]},
            "stage_id": "cross-group-1000", "status": "complete",
        }]},
        stage_provenance={"cross-group-1000": {"resolved_source_pages": [3, 5]}},
    )
    assert before_continuation["pages"][2]["submitted_to_cross"] is False
    assert before_continuation["pages"][4]["submitted_to_cross"] is False

    ambiguous = audit_workflow._coverage_ledger(
        2,
        [{"id": "A", "page_start": 1, "page_end": 1, "status": "failed"},
         {"id": "A:B", "page_start": 2, "page_end": 2, "status": "failed"}],
        ruleset, {}, requests=[{
            "stage": "project-review:A:B", "scope_id": "project-review:A:B",
            "project_id": "A:B", "sequence": 10, "source_pages": [2], "status": "received",
        }],
    )
    assert ambiguous["project_stages"]["A"]["request_sequences"] == []
    assert ambiguous["project_stages"]["A"]["returned"] is False
    assert ambiguous["project_stages"]["A:B"]["request_sequences"] == [10]
    assert ambiguous["project_stages"]["A:B"]["returned"] is True


def test_group_inherits_only_related_project_failure_traces_without_exposing_sources() -> None:
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    store = EvidenceStore([
        {"reference_id": "M02", "kind": "standard", "content": "standard text"},
        {"reference_id": "M03", "kind": "ledger", "content": "ledger text"},
    ], "", 0)
    no_match_request = {"reference_id": "M02", "operation": "search", "terms": ["missing"]}
    no_match = store.resolve(no_match_request)
    no_match["request"] = no_match_request
    ok_request = {"reference_id": "M02", "operation": "read", "line_start": 1, "line_end": 1}
    successful_read = store.resolve(ok_request)
    successful_read["request"] = ok_request
    unrelated_request = {"reference_id": "M03", "operation": "search", "terms": ["unrelated"]}
    unrelated = store.resolve(unrelated_request)
    unrelated["request"] = unrelated_request
    manifest = {"stage_provenance": {
        "project-review:P1": {"snapshot": {"resolutions": [no_match, successful_read]}},
        "project-review:P2": {"snapshot": {"resolutions": [unrelated]}},
    }}
    stage = StageEvidence("cross-group-001", store)

    errors = audit_workflow._record_related_upstream_failures(stage, manifest, {"P1"})

    traces = stage.catalog()["upstream_resolutions"]
    assert not errors
    assert len(traces) == 1
    assert traces[0]["source_stage"] == "project-review:P1"
    assert traces[0]["reference_id"] == "M02"
    assert traces[0]["status"] == "no_match"
    assert "content" not in traces[0]
    assert not stage.snapshot()["exposed_ranges"]


def test_eager_material_exposure_keeps_submitted_blank_lines_without_exposing_page_gaps() -> None:
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    source = "### Page 1\nline one\n\nline two\n### Page 2\nnot submitted\n### Page 3\nline three"
    submitted = "### Page 1\nline one\n\nline two\n\n### Page 3\nline three"
    store = EvidenceStore([{
        "reference_id": "M01", "kind": "visual", "content": source,
    }], "", 0)
    stage = StageEvidence("project-review:P1", store)

    audit_workflow._expose_material_body(
        stage, store, {"reference_id": "M01", "content": submitted},
    )

    ranges = stage.catalog()["exposed_ranges"]
    assert any(item["line_start"] <= 3 <= item["line_end"] for item in ranges)
    assert not any(item["line_start"] <= 6 <= item["line_end"] for item in ranges)
    assert any(item["line_start"] <= 7 <= item["line_end"] for item in ranges)


def _fixture_contract_response(raw: str, prompt: str, ruleset, materials) -> str:
    """Return a structurally valid contract for deterministic fake-model responses."""
    if not raw.strip().startswith("#") or "evidence_requests" in raw:
        return raw
    exposure_match = re.search(r"EXPOSURE_MAP\s+(\{[^\n]*\})", prompt)
    if exposure_match:
        exposed = json.loads(exposure_match.group(1)).get("exposed_ranges", [])
    else:
        locator_heading = prompt.find("## Evidence locator map for this stage")
        locator_tail = prompt[locator_heading:] if locator_heading >= 0 else ""
        array_start = re.search(r"(?m)^\s*\[", locator_tail)
        if array_start:
            try:
                exposed, _end = json.JSONDecoder().raw_decode(locator_tail[array_start.start():].lstrip())
            except json.JSONDecodeError:
                exposed = []
        else:
            exposed = []
    citation = next(({
        "reference_id": span["reference_id"], "line_start": span["line_start"],
        "line_end": span["line_end"],
    } for span in exposed if span.get("reference_id") == "REPORT"), None)
    responses = audit_workflow._extract_rule_responses(raw, ruleset)
    rules = []
    for rule_id in ruleset.ids:
        result = responses.get(rule_id, {}).get("result", "待复核")
        evidence = [citation] if citation else []
        rules.append({"rule_id": rule_id, "evidence": evidence, "reason": "Deterministic workflow fixture."})
    material_entries = [
        {"reference_id": str(item.get("reference_id") or f"M{index:02d}"),
         "status": "not_applicable", "rule_ids": [],
         "reason": "Deterministic fixture supplies no material-dependent finding.", "evidence": []}
        for index, item in enumerate(materials, 1)
    ]
    contract = {
        "schema_version": 1, "rules": rules, "materials": material_entries,
        "facts": [], "facts_reason": "No cross-project fact is present in this deterministic fixture.",
    }
    return raw.rstrip() + "\n\n```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```\n"


def _fixture_group_plan(prompt: str) -> str:
    def section(label: str):
        match = re.search(rf"(?m)^{re.escape(label)}\s*(\[[^\n]*\])$", prompt)
        assert match, f"planner prompt is missing compact {label} JSON"
        return json.loads(match.group(1))

    projects = section("Projects:")
    facts = section("Validated fact index:")
    rules = section("Enabled rule definitions:")
    pages = section("Unassigned pages and their original text:")
    unavailable = section("Unavailable project scopes from failed or cancelled work. These are missing review dependencies, not evidence that facts or findings are absent:")

    def escape(value: str) -> str:
        return value.replace("%", "%25").replace(":", "%3A")

    rule_ids = [rule["id"] for rule in rules]
    scopes = []
    scope_groups = []
    for fact in facts:
        fact_key = f"{escape(fact['project_id'])}::{escape(fact['id'])}"
        for rule_id in fact.get("rule_ids", []):
            scope_id = f"S{len(scopes) + 1}"
            scopes.append({"id": scope_id, "rule_id": rule_id, "fact_ids": [fact_key],
                           "reason": "Fixture comparison scope for this fact and rule."})
            scope_groups.append({"id": f"fixture-{scope_id}", "rule_ids": [rule_id],
                                 "scope_ids": [scope_id], "fact_ids": [fact_key],
                                 "project_ids": [fact["project_id"]], "unassigned_pages": []})
    page_groups = [{"id": f"fixture-pages-{rule_id}", "rule_ids": [rule_id], "scope_ids": [],
                    "fact_ids": [], "project_ids": [],
                    "unassigned_pages": [page["page"] for page in pages]}
                   for rule_id in rule_ids if pages]
    compared_rules = {scope["rule_id"] for scope in scopes}
    if not scopes and projects:
        for rule_id in rule_ids:
            scope_id = f"PROJECT-{rule_id}"
            scopes.append({"id": scope_id, "rule_id": rule_id, "fact_ids": [],
                           "project_ids": [project["id"] for project in projects],
                           "unassigned_pages": [],
                           "reason": "Fixture compares completed project results under this rule."})
            compared_rules.add(rule_id)
    grouped_scope_ids = [scope["id"] for scope in scopes]
    grouped_rule_ids = rule_ids if pages else sorted({scope["rule_id"] for scope in scopes})
    grouped_fact_ids = sorted({fact_id for scope in scopes for fact_id in scope["fact_ids"]})
    grouped_projects = sorted({project_id for scope in scopes for project_id in scope.get("project_ids", [])}
                              | {project["id"] for project in projects if any(
                                  fact.get("project_id") == project["id"] for fact in facts
                              )})
    fixture_groups = []
    if scopes or pages:
        fixture_groups.append({
            "id": "fixture-group", "rule_ids": grouped_rule_ids, "scope_ids": grouped_scope_ids,
            "fact_ids": grouped_fact_ids, "project_ids": grouped_projects,
            "unassigned_pages": [page["page"] for page in pages],
        })
    plan = {
        "schema_version": 2,
        "comparison_scopes": scopes,
        "groups": fixture_groups if fixture_groups else scope_groups + page_groups,
        "rule_dispositions": [{
            "rule_id": rule_id, "disposition": "cross" if rule_id in compared_rules else "project_only",
            "reason": "The deterministic fixture assigns this rule to its declared comparison or page-only scope.",
        } for rule_id in rule_ids],
        "excluded_fact_rules": [],
        "unavailable_project_acknowledgements": [
            {"project_id": scope["project_id"], "reason": "Fixture retains failed scope as unknown."}
            for scope in unavailable
        ],
    }
    return "```audit_group_plan\n" + json.dumps(plan, ensure_ascii=False, separators=(",", ":")) + "\n```"


def _fixture_group_ruleset(prompt: str, ruleset):
    from _rules import RuleSet

    label = "Enabled rules for this group:"
    start = prompt.index("[", prompt.index(label))
    depth = 0
    in_string = escaped = False
    for end in range(start, len(prompt)):
        char = prompt[end]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                break
    selected = json.loads(prompt[start:end + 1])
    rule_ids = [item["id"] for item in selected]
    return RuleSet(
        rules={rule_id: ruleset.rules[rule_id] for rule_id in rule_ids},
        packs=ruleset.packs, skipped_drafts=ruleset.skipped_drafts,
        builtin_ids=[rule_id for rule_id in rule_ids if rule_id in ruleset.builtin_ids],
        selection_mode=ruleset.selection_mode,
    )


@pytest.fixture(autouse=True)
def _attach_contracts_to_fake_model_workflows(monkeypatch):
    """Upgrade legacy fake-model workflow fixtures with explicit stage contracts."""
    from audit_summary_test_support import add_summary_contract, finding_rules_from_markdown


    async def execute_with_contract_fixtures(*args, **kwargs):
        report_text, materials, _page_count, submit = args[:4]
        ruleset = kwargs.get("ruleset")
        if ruleset is None:
            from _rules import load_rules
            ruleset = load_rules(kwargs.get("rules_dir")) if kwargs.get("rules_dir") else load_rules()

        upstream_findings: dict[str, str] = {}

        async def submit_with_contract(prompt: str) -> str:
            if "# 本次任务：跨项目分组规划" in prompt:
                return _fixture_group_plan(prompt)
            raw = await submit(prompt)
            if prompt.startswith("PROJECT") or "# 本次任务：一个项目的完整审核" in prompt:
                upstream_findings.update(finding_rules_from_markdown(raw))
                return _fixture_contract_response(raw, prompt, ruleset, materials)
            if "# 本次任务：独立跨项目核查" in prompt:
                upstream_findings.update(finding_rules_from_markdown(raw))
                stage_rules = (_fixture_group_ruleset(prompt, ruleset)
                               if "# 本次任务：独立跨项目核查组" in prompt else ruleset)
                return _fixture_contract_response(raw, prompt, stage_rules, materials)
            if prompt.startswith("SUMMARY") or "# 本次任务：全局审核与汇总" in prompt:
                return add_summary_contract(raw, prompt, ruleset, upstream_findings)
            return raw

        return await _ORIGINAL_EXECUTE_AUDIT(
            *args[:3], submit_with_contract, *args[4:], **kwargs,
        )

    monkeypatch.setattr(audit_workflow, "execute_audit", execute_with_contract_fixtures)


def _project(project_id: str, issue_id: str, filenames: tuple[str, ...]) -> str:
    ledger_section = "\n".join(
        f"- M{index:02d} {name}：已逐项核查。" for index, name in enumerate(filenames, 1)
    ) or "无设备台账资料或设备记录。"
    return (
        f"## 项目 {project_id} 项目核查\n"
        "### 核查依据\n报告第2页。\n"
        "### 数值核查\n完整列出本项目数值。\n"
        "### 设备台账\n" + ledger_section + "\n### 项目问题\n"
        + f"### {issue_id} [A] 核查说明（R10）\n- **规则号**：`R10`\n- **等级**：`A · 严重`\n问题详情。\n"
    )


def _summary() -> str:
    from _rules import load_rules

    rows = [
        "# 审核报告", "**总评：通过**", "## 检查覆盖表",
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |", "| --- | --- | --- | --- | --- | --- |",
    ]
    rows.extend(f"| {rule} | 模块 | 检查项 | B | 通过 | 证据 |" for rule in load_rules().ids)
    rows.extend([
        "## 复核结果", "| FID | 复核结果 | 最终等级 | 理由/依据 |", "| --- | --- | --- | --- |",
        "| F-000001 | 成立 | B | 已核实 |", "## 全局问题", "### F-000001 [B] 全局问题（R01）",
                 "- **规则号**：`R01`", "- **等级**：`B · 主要`", "详情。"])
    return "\n".join(rows)


def _pending_summary() -> str:
    """Build an explicit unresolved summary for failure-path workflows."""
    from _rules import load_rules

    rows = [
        "# 审核报告", "**总评：待复核**", "## 检查覆盖表",
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |", "| --- | --- | --- | --- | --- | --- |",
    ]
    rows.extend(f"| {rule} | 模块 | 检查项 | B | 待复核 | 项目审核范围未完整覆盖 |"
                for rule in load_rules().ids)
    rows.extend([
        "## 复核结果", "| FID | 复核结果 | 最终等级 | 理由/依据 |", "| --- | --- | --- | --- |",
        "## 全局问题",
    ])
    return "\n".join(rows)


def _install_builders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        audit_workflow,
        "_load_builders",
        lambda: (
            lambda report, count, **kwargs: f"INDEX {count}\n{report}",
            lambda project, text, frontmatter, materials, index, **kwargs: (
                f"PROJECT {index} {project['id']}\n{text}\nFRONT\n{frontmatter}\n"
                + "EXPOSURE_MAP " + json.dumps(kwargs.get("exposure_map", {}), ensure_ascii=False) + "\n"
                + "CATALOG " + json.dumps(kwargs.get("material_catalog", []), ensure_ascii=False) + "\n"
                + "\n".join(item["reference_id"] + " " + item["filename"] + "\n" + item["content"] for item in materials)
            ),
            lambda report, materials, count, reviews, **kwargs: (
                f"SUMMARY {count}\n{report}\n"
                + "\n".join(item["reference_id"] + " " + item["filename"] + "\n" + item["content"] for item in materials)
                + "\n".join(review["markdown"] for review in reviews)
                + "\nSUMMARY_CATALOG " + json.dumps(
                    kwargs.get("summary_provenance_catalog", []), ensure_ascii=False,
                )
                + "\nSUMMARY_COVERAGE " + json.dumps(
                    kwargs.get("coverage", {}), ensure_ascii=False,
                )
            ),
        ),
    )


@pytest.mark.asyncio
async def test_execute_audit_adopts_validated_index_artifact_without_resubmitting_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules
    from audit_index import build_index_artifact

    _install_builders(monkeypatch)
    report = "## Page 1\nSample report"
    index_raw = json.dumps({
        "projects": [{"id": "P1", "title": "样品", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    }, ensure_ascii=False)

    async def build_submit(prompt: str) -> str:
        assert prompt.startswith("INDEX")
        return index_raw

    artifact = await build_index_artifact(
        report, 1, build_submit, tmp_path, ruleset=load_rules(),
    )
    review_prompts: list[str] = []
    ruleset = load_rules()

    async def review_submit(prompt: str) -> str:
        review_prompts.append(prompt)
        if prompt.startswith("PROJECT"):
            return _project("P1", "F-001001", ())
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        if prompt.startswith("SUMMARY"):
            return _summary()
        raise AssertionError("The adopted index must not be requested again")

    await audit_workflow.execute_audit(
        report, [], 1, review_submit, tmp_path, ruleset=ruleset, index_artifact=artifact,
    )

    assert len(review_prompts) == 3
    group_prompt = next(prompt for prompt in review_prompts
                        if "# 本次任务：独立跨项目核查组" in prompt)
    assert "Fixture compares completed project results under this rule." in group_prompt
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["index"]["status"] == "complete"
    assert manifest["requests"][0]["sequence"] == 1
    assert manifest["requests"][0]["stage"] == "index"
    assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8")) == artifact.index


@pytest.mark.asyncio
async def test_invalid_group_plan_after_repair_publishes_pending_cross_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    _install_builders(monkeypatch)
    ruleset = load_rules()
    prompts: list[str] = []
    index_response = json.dumps({
        "projects": [{"id": "P1", "title": "样品", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    }, ensure_ascii=False)
    project_response = _project("P1", "F-001001", ())

    async def submit(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return index_response
        if prompt.startswith("PROJECT"):
            return _fixture_contract_response(project_response, prompt, ruleset, [])
        if "# 本次任务：跨项目分组规划" in prompt:
            return "not valid plan"
        if prompt.startswith("SUMMARY"):
            return _summary()
        raise AssertionError(prompt[:120])

    report = await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\n样品来源", [], 1, submit, tmp_path, ruleset=ruleset,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["cross_group_plan"]["status"] == "needs_review"
    assert len(manifest["cross_group_plan"]["attempts"]) == 2
    assert manifest["cross_review"]["provenance"]["status"] == "needs_review"
    assert any(item["stage"] == "cross-group-plan" for item in manifest["requests"])
    assert "未能确认跨项目事实、启用规则与未归属页面的完整分组" in report
    assert "| R01 | 待复核 |" in report


@pytest.mark.asyncio
async def test_planner_repair_requires_each_rule_to_cover_all_unassigned_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    _install_builders(monkeypatch)
    ruleset = load_rules()
    rule_ids = ruleset.ids
    uncovered_rule = rule_ids[-1]
    invalid_plan = {
        "schema_version": 2,
        "comparison_scopes": [],
        "groups": [
            {"id": "page-coverage", "rule_ids": [rule for rule in rule_ids if rule != uncovered_rule],
             "scope_ids": [], "fact_ids": [], "project_ids": [], "unassigned_pages": [2]},
            {"id": "uncovered-rule", "rule_ids": [uncovered_rule], "scope_ids": [], "fact_ids": [],
             "project_ids": [], "unassigned_pages": []},
        ],
        "rule_dispositions": [{
            "rule_id": rule, "disposition": "project_only", "reason": "Coverage fixture requires page review.",
        } for rule in rule_ids],
        "excluded_fact_rules": [], "unavailable_project_acknowledgements": [],
    }
    planner_calls = 0
    rules_json = json.dumps({
        "projects": [{"id": "P1", "title": "项目", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    }, ensure_ascii=False)

    async def submit(prompt: str) -> str:
        nonlocal planner_calls
        if prompt.startswith("INDEX"):
            return rules_json
        if prompt.startswith("PROJECT"):
            return _fixture_contract_response(_project("P1", "F-001001", ()), prompt, ruleset, [])
        if "# 本次任务：跨项目分组规划" in prompt:
            planner_calls += 1
            if planner_calls == 1:
                return "```audit_group_plan\n" + json.dumps(invalid_plan, ensure_ascii=False) + "\n```"
            return _fixture_group_plan(prompt)
        if "# 本次任务：独立跨项目核查组" in prompt:
            return _fixture_contract_response(
                _cross_review_fixture(prompt), prompt, _fixture_group_ruleset(prompt, ruleset), [],
            )
        if prompt.startswith("SUMMARY"):
            return _summary()
        raise AssertionError(prompt[:120])

    await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\n项目页\n## Page 2\n未归属英文页", [], 2, submit, tmp_path, ruleset=ruleset,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    plan = json.loads((tmp_path / "cross-group-plan.json").read_text(encoding="utf-8"))
    assert planner_calls == 2
    assert manifest["cross_group_plan"]["attempts"][0]["status"] == "invalid_format"
    assert manifest["cross_group_plan"]["attempts"][0]["errors"]
    assert any("page" in error.lower() or "unassigned" in error.lower()
               for error in manifest["cross_group_plan"]["attempts"][0]["errors"])
    covering_groups = [group for group in plan["groups"] if 2 in group["unassigned_pages"]]
    assert covering_groups
    assert uncovered_rule in {rule_id for group in covering_groups for rule_id in group["rule_ids"]}
    assert manifest["cross_review"]["provenance"]["status"] == "complete"


@pytest.mark.asyncio
async def test_failed_parallel_group_is_drained_and_other_group_result_is_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    _install_builders(monkeypatch)
    ruleset = load_rules()
    rules = ruleset.ids
    prompts: list[str] = []
    completed_group: list[str] = []
    no_projects = json.dumps({"projects": [], "no_projects_reason": "全文没有独立检测项目"}, ensure_ascii=False)
    group_plan = {
        "schema_version": 2,
        "comparison_scopes": [],
        "groups": [
            {"id": "G1", "rule_ids": rules, "scope_ids": [], "fact_ids": [], "project_ids": [], "unassigned_pages": [1]},
            {"id": "G2", "rule_ids": rules, "scope_ids": [], "fact_ids": [], "project_ids": [], "unassigned_pages": [2]},
        ],
        "rule_dispositions": [{"rule_id": rule, "disposition": "project_only", "reason": "Fixture group test."}
                              for rule in rules],
        "excluded_fact_rules": [], "unavailable_project_acknowledgements": [],
    }

    def group_id(prompt: str) -> str:
        label = "Assigned group: "
        start = prompt.index("{", prompt.index(label))
        depth = 0
        in_string = escaped = False
        for end in range(start, len(prompt)):
            char = prompt[end]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    break
        return json.loads(prompt[start:end + 1])["id"]

    async def submit(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return no_projects
        if "# 本次任务：跨项目分组规划" in prompt:
            return "```audit_group_plan\n" + json.dumps(group_plan, ensure_ascii=False) + "\n```"
        if "# 本次任务：独立跨项目核查组" in prompt:
            selected_group = group_id(prompt)
            if selected_group == "G2":
                raise RuntimeError("fixture group failure")
            await asyncio.sleep(0.02)
            completed_group.append(selected_group)
            return _fixture_contract_response(
                _cross_review_fixture(prompt), prompt, _fixture_group_ruleset(prompt, ruleset), [],
            )
        if prompt.startswith("SUMMARY"):
            return _summary()
        raise AssertionError(prompt[:120])

    report = await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\n前置\n## Page 2\n附页", [], 2, submit, tmp_path, ruleset=ruleset,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert completed_group == ["G1"]
    assert [item["status"] for item in manifest["cross_review"]["groups"]] == ["complete", "needs_review"]
    assert manifest["cross_review"]["provenance"]["status"] == "needs_review"
    assert manifest["cross_review"]["groups"][1]["attempts"][0]["status"] == "failed"
    assert "该组跨项目核查执行异常" in report
    assert "| R01 | 待复核 |" in report


@pytest.mark.asyncio
async def test_unvalidated_project_fact_keeps_cross_review_needs_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from _rules import load_rules

    _install_builders(monkeypatch)
    ruleset = load_rules()
    index_response = json.dumps({
        "projects": [{"id": "P1", "title": "样品", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    }, ensure_ascii=False)
    project_response = _fixture_contract_response(
        _project("P1", "F-001001", ()), "", ruleset, [],
    )
    contract_match = re.search(r"(?s)```audit_contract\s*\n(.*?)\n```", project_response)
    assert contract_match
    contract = json.loads(contract_match.group(1))
    contract["facts"] = [{
        "id": "asset:serial:7", "rule_ids": ["R01"], "group_key": "asset",
        "value": "serial reference", "evidence": [{
            "reference_id": "REPORT", "line_start": 999, "line_end": 999,
        }],
    }]
    project_response = project_response[:contract_match.start()] + (
        "```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```"
    ) + project_response[contract_match.end():]

    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return index_response
        if prompt.startswith("PROJECT"):
            return project_response
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if "# 本次任务：独立跨项目核查组" in prompt:
            return _fixture_contract_response(
                _cross_review_fixture(prompt), prompt,
                _fixture_group_ruleset(prompt, ruleset), [],
            )
        if prompt.startswith("SUMMARY"):
            return _summary()
        raise AssertionError(prompt[:120])

    await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\n样品来源", [], 1, submit, tmp_path, ruleset=ruleset,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    cross = manifest["cross_review"]["provenance"]
    assert cross["status"] == "needs_review"
    assert "asset:serial:7" in [item["id"] for item in cross["unresolved_facts"]]
    assert "R01" in cross["affected_rule_ids"]
    assert manifest["cross_review"]["status"] == "needs_review"


def _is_cross_review_prompt(prompt: str) -> bool:
    return "# 本次任务：独立跨项目核查" in prompt


def _cross_review_fixture(prompt: str, finding_id: str | None = None,
                          outcome: str = "待复核") -> str:
    section = re.search(r"(?ms)^## 所有启用规则\s*\n(.*?)(?=^#{1,6}\s|\Z)", prompt)
    assert section, "cross-review prompt must include the active rule checklist"
    rule_ids = re.findall(r"(?m)^\|\s*([A-Z]\d+)\s*\|", section.group(1))
    assert rule_ids, "cross-review fixture needs at least one actual rule ID"
    rows = "\n".join(f"| {rule_id} | {outcome} | Fixture checked all supplied project and page scope. |"
                      for rule_id in rule_ids)
    issue = (
        "\n\n### 跨项目问题\n"
        + f"### {finding_id} [B] Fixture cross-project candidate（{rule_ids[0]}）\n"
        + f"- **规则号**：`{rule_ids[0]}`\n- **等级**：`B · 主要`\n- **页码**：1\n"
        + "- **原文上下文**：fixture cross evidence\n\nFixture comparison."
        if finding_id else
        "\n\n### 跨项目问题\n无（fixture 检视了所有项目和未归属页）。"
    )
    return (
        "## 独立跨项目核查\n\n### 跨项目覆盖\n"
        "| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        + rows + issue
    )


def _contract_block(rule_results: dict[str, str], evidence: list[dict] | None = None) -> str:
    """Build a minimal contract for an isolated one-rule workflow fixture."""
    source_evidence = evidence or []
    contract = {
        "schema_version": 1,
        "rules": [{
            "rule_id": rule_id,
            "evidence": source_evidence if result in {"通过", "不通过"} else [],
            "reason": "Fixture response cites the submitted report source." if result in {"通过", "不通过"}
            else "The fixture has no cross-review evidence for this rule.",
        } for rule_id, result in rule_results.items()],
        "materials": [],
        "facts": [],
        "facts_reason": "The fixture contains no cross-project facts.",
    }
    return "```audit_contract\n" + json.dumps(contract, ensure_ascii=False) + "\n```"


@pytest.mark.asyncio
@pytest.mark.parametrize("valid_contract", [False, True], ids=["fake-pass-rejected", "grounded-contract-accepted"])
async def test_project_provenance_gate_repairs_fake_pass_and_accepts_grounded_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid_contract: bool,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules

    base_rules = load_rules()
    rule = base_rules.rules["R01"]
    ruleset = type("OneRuleSet", (), {
        "selection_mode": "builtin", "rules": {"R01": rule}, "ids": ["R01"],
        "severity": {"R01": "B"}, "packs": base_rules.packs,
    })()
    index = json.dumps({"projects": [{"id": "P1", "title": "Project", "page_start": 1,
                                       "page_end": 1}], "no_projects_reason": ""})
    project = (
        "## 项目 P1 Project\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        "| R01 | 通过 | Report page 1 condition text. |\n"
        "### 数值核查\n已检查当前项目数值。\n### 设备台账\n无适用台账。\n"
        "### 项目问题\n无成立问题。\n"
    )
    summary = (
        "# 审核报告\n\n**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 模块 | 检查项 | B | 通过 | REPORT page 1 |\n"
        "## 复核结果\n| FID | 复核结果 | 最终等级 | 理由/依据 |\n| --- | --- | --- | --- |\n"
        "## 全局问题\n无。\n"
    )
    project_prompts = 0

    async def submit(prompt: str) -> str:
        nonlocal project_prompts
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            project_prompts += 1
            evidence = []
            exposure_match = re.search(r"EXPOSURE_MAP\s+(\{[^\n]*\})", prompt)
            if exposure_match:
                exposed = json.loads(exposure_match.group(1)).get("exposed_ranges", [])
                report_span = next((item for item in exposed if item.get("reference_id") == "REPORT"), None)
                if report_span:
                    evidence.append({
                        "reference_id": "REPORT", "line_start": report_span["line_start"],
                        "line_end": report_span["line_end"],
                    })
            block = _contract_block({"R01": "通过"}, evidence if valid_contract else [])
            return project + "\n" + block
        if "# 本次任务：独立跨项目核查" in prompt:
            response = _cross_review_fixture(prompt)
            return response + "\n" + _contract_block({"R01": "待复核"})
        return summary

    report = "## Page 1\nA concrete condition is recorded."
    result = await _ORIGINAL_EXECUTE_AUDIT(report, [], 1, submit, tmp_path, ruleset=ruleset)
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    project_record = manifest["projects"][0]

    assert "```audit_contract" not in result
    assert (tmp_path / "projects" / "001-raw.md").read_text(encoding="utf-8").count("```audit_contract") == 1
    if valid_contract:
        assert project_prompts == 1
        assert project_record["provenance"]["status"] == "complete"
        assert project_record["provenance"]["contract_file"]
    else:
        assert project_prompts == 2
        assert project_record["status"] == "needs_review"
        assert project_record["rule_responses"]["R01"]["result"] == "待复核"
        assert "PASS requires evidence" in " ".join(project_record["provenance"]["contract_errors"])
        assert "待复核" in result
        assert "| R01 | 模块 | 检查项 | B | 待复核 |" in result
        assert coverage["pages"][0]["submitted_to_project"] == ["P1"]


@pytest.mark.asyncio
async def test_project_evidence_resolution_is_persisted_before_next_submit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules

    base_rules = load_rules()
    rule = base_rules.rules["R01"]
    ruleset = type("OneRuleSet", (), {
        "selection_mode": "builtin", "rules": {"R01": rule}, "ids": ["R01"],
        "severity": {"R01": "B"}, "packs": base_rules.packs,
    })()
    index = json.dumps({"projects": [{"id": "P1", "title": "Project", "page_start": 1,
                                       "page_end": 1}], "no_projects_reason": ""})
    calls = 0

    async def submit(prompt: str) -> str:
        nonlocal calls
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            calls += 1
            if calls == 1:
                return json.dumps({"evidence_requests": [{
                    "reference_id": "REPORT", "operation": "read",
                    "line_start": 2, "line_end": 2,
                }]})
            raise RuntimeError("simulated failure after evidence resolution")
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            return _fixture_group_plan(prompt)
        if prompt.startswith("SUMMARY"):
            from audit_summary_test_support import add_summary_contract
            return add_summary_contract(_pending_summary(), prompt, ruleset)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    report = "## Page 1\nA concrete condition is recorded."
    await audit_workflow.execute_audit(report, [], 1, submit, tmp_path, ruleset=ruleset)

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    stage = manifest["stage_provenance"]["project-review:P1"]
    evidence_file = tmp_path / stage["evidence_file"]
    persisted = json.loads(evidence_file.read_text(encoding="utf-8"))
    assert persisted["rule_definitions"]["rule_ids"] == ["R01"]
    assert persisted["rule_definitions"]["definitions_sha256"]
    assert len(persisted["resolutions"]) == 1
    resolution = persisted["resolutions"][0]
    assert resolution["request"] == {
        "reference_id": "REPORT", "operation": "read", "line_start": 2, "line_end": 2,
    }
    assert resolution["status"] == "ok"
    assert resolution["content_sha256"] == hashlib.sha256(report.encode("utf-8")).hexdigest()
    assert manifest["unavailable_project_scopes"][0]["request_sequences"] == [2, 3]
@pytest.mark.parametrize("reference", ["M01", "M01中的设备记录", "设备台账.xlsx"])
def test_project_can_identify_each_material_once(reference: str) -> None:
    body = _project("6.1", "F-001-001", ()).replace("无设备台账资料或设备记录。", reference)
    assert audit_workflow._check_project(
        body, 1, [{"reference_id": "M01", "filename": "设备台账.xlsx"}]
    ) == ["F-001-001"]


@pytest.mark.parametrize("reference", ["未提供资料", "M010", "prefixM01"])
def test_project_still_rejects_an_unidentified_material(reference: str) -> None:
    body = _project("6.1", "F-001-001", ()).replace("无设备台账资料或设备记录。", reference)
    with pytest.raises(ValueError, match="identify material M01"):
        audit_workflow._check_project(body, 1, [{"reference_id": "M01", "filename": "设备台账.xlsx"}])


class _CodedSubmitError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _request_fixture() -> tuple[str, str, str]:
    files = ("设备台账.xlsx",)
    index = json.dumps({
        "projects": [{"id": "6.1", "title": "存储", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    }, ensure_ascii=False)
    project = _project("6.1", "F-001001", files)
    return index, project, _summary()


@pytest.mark.asyncio
async def test_authorized_rules_workflow_accepts_dynamic_project_sections_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    rule = {
        "id": "R01", "title": "Selected condition", "severity": "B", "module": "Selected",
        "stage": "project", "scope": "single", "requires": ["text"],
        "check": {"type": "manual"}, "fail_when": "condition is unmet",
    }
    ruleset = type("SelectedRules", (), {
        "selection_mode": "authorized_documents", "rules": {"R01": rule},
        "ids": ["R01"], "severity": {"R01": "B"}, "packs": [],
        "skipped_drafts": [], "builtin_ids": [],
    })()
    index = json.dumps({
        "projects": [{"id": "6.1", "title": "Project", "page_start": 1, "page_end": 1}],
        "no_projects_reason": "",
    })
    project = (
        "## 项目 6.1 Project\n"
        "### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        "| R01 | 通过 | Page 1 evidence |\n"
        "### 规则核查\nR01 checked against selected condition.\n"
        "### 项目问题\n无成立问题。\n"
    )
    summary = (
        "# 审核报告\n\n**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | Selected | Selected condition | B | 通过 | Page 1 evidence |\n"
        "\n## 问题清单\n| 问题编号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- |\n"
    )
    prompts = []

    async def submit(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return project
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        assert prompt.startswith("SUMMARY")
        return summary

    result = await audit_workflow.execute_audit(
        "## Page 1\nproject body", [], 1, submit, tmp_path, ruleset=ruleset,
    )

    assert len(prompts) == 4
    assert "R01" in result
    assert "### 数值核查" not in project and "### 设备台账" not in project
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["status"] == "complete"
    assert manifest["summary"]["status"] == "complete"


@pytest.mark.asyncio
async def test_all_projects_run_without_local_concurrency_cap_and_keep_full_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_builders(monkeypatch)
    files = ("设备台账.xlsx", "检测标准.xlsx")
    index = json.dumps({
        "projects": [
            {"id": "6.1", "title": "存储", "page_start": 2, "page_end": 3},
            {"id": "6.2", "title": "温度", "page_start": 4, "page_end": 4},
            {"id": "6.3", "title": "电压", "page_start": 5, "page_end": 5},
        ],
        "no_projects_reason": "",
    }, ensure_ascii=False)
    project_responses = {
        "6.1": _project("6.1", "F-001001", files),
        "6.2": _project("6.2", "F-002001", files),
        "6.3": _project("6.3", "F-003001", files),
    }
    active = 0
    peak = 0
    prompts: list[str] = []

    async def submit(prompt: str) -> str:
        nonlocal active, peak
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            project_id = next(project_id for project_id in project_responses if f"PROJECT " in prompt and project_id in prompt)
            active -= 1
            return project_responses[project_id]
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt, outcome="通过")
        assert prompt.startswith("SUMMARY")
        return _summary()

    long_material = "sheet row evidence " + ("完整原始单元格内容。" * 10000) + " MATERIAL-END-SENTINEL"
    materials = [
        {"filename": files[0], "kind": "ledger", "content": long_material, "sha256": "a" * 64},
        {"filename": files[1], "kind": "standard", "content": "standard evidence", "sha256": "b" * 64},
    ]
    report = "## Page 1\nFront page\n## Page 2\nPage two full\n## Page 3\nPage three full\n## Page 4\nPage four full\n## Page 5\nPage five full"
    events: list[dict] = []

    result = await audit_workflow.execute_audit(
        report, materials, 5, submit, tmp_path, on_progress=lambda event: _record(events, event)
    )

    assert peak == 3
    assert result.startswith("> 报告已生成，部分结果待复核：模型未提供部分候选处置结论")
    assert all(f"| F-00{index}001 | 待复核 | — |" in result for index in (1, 2, 3))
    assert "# 附录：分项目审核原文" in result
    assert "Page two full" in prompts[1] and "Page three full" in prompts[1]
    assert "Page four full" in prompts[2]
    assert "Page five full" in prompts[3]
    assert "Front page" in prompts[1] and "Front page" in prompts[2]
    project_prompts = [prompt for prompt in prompts if prompt.startswith("PROJECT")]
    assert len(project_prompts) == 3
    for filename in files:
        assert all(filename in prompt for prompt in project_prompts)
    assert all("MATERIAL-END-SENTINEL" not in prompt for prompt in project_prompts)
    assert (tmp_path / "index" / "index-raw.txt").read_text(encoding="utf-8") == index
    from _rules import load_rules
    assert (tmp_path / "projects" / "001-raw.md").read_text(encoding="utf-8") == _fixture_contract_response(
        project_responses["6.1"], project_prompts[0], load_rules(), materials,
    )
    assert (tmp_path / "projects" / "002-raw.md").read_text(encoding="utf-8") == _fixture_contract_response(
        project_responses["6.2"], project_prompts[1], load_rules(), materials,
    )
    assert (tmp_path / "projects" / "003-raw.md").read_text(encoding="utf-8") == _fixture_contract_response(
        project_responses["6.3"], project_prompts[2], load_rules(), materials,
    )
    from _rules import load_rules
    from audit_summary_test_support import add_summary_contract, finding_rules_from_markdown
    summary_prompt = next(prompt for prompt in prompts if prompt.startswith("SUMMARY"))
    expected_findings = {}
    for project_raw in project_responses.values():
        expected_findings.update(finding_rules_from_markdown(project_raw))
    assert (tmp_path / "audit-main-raw.md").read_text(encoding="utf-8") == add_summary_contract(
        _summary(), summary_prompt, load_rules(), expected_findings,
    )
    assert (tmp_path / "audit.md").read_text(encoding="utf-8") == result
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["materials"][0]["sha256"] == "a" * 64
    assert [item["status"] for item in manifest["projects"]] == ["complete", "complete", "complete"]
    assert [item["stage"].split(":", 1)[0] for item in manifest["requests"]] == [
        "index", "project-review", "project-review", "project-review",
        "cross-group-plan", "cross-group-001", "summary",
    ]
    assert all("images" not in item and "visual" not in item["stage"] for item in manifest["requests"])
    assert manifest["requests"][0]["source_materials"] == []
    assert manifest["requests"][0]["prompt_sha256"] == hashlib.sha256(prompts[0].encode("utf-8")).hexdigest()
    assert manifest["requests"][0]["prompt_characters"] == len(prompts[0])
    assert manifest["requests"][1]["source_pages"] == [1, 2, 3]
    assert manifest["requests"][1]["source_materials"] == ["M01", "M02"]
    assert any(event["stage"] == "projects" and event["completed"] == 3 for event in events)
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    sources = {item["reference_id"]: item for item in coverage["evidence_retrieval"]["sources"]}
    assert set(sources) == {"M01", "M02", "REPORT"}
    assert sources["M01"]["unread_line_ranges"] == [[1, 1]]


@pytest.mark.asyncio
async def test_long_index_scans_all_pages_in_order_and_merges_cross_chunk_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    chunk_prompts: list[dict] = []
    merge_prompts: list[dict] = []

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        prompt = {
            "kind": "chunk", "formal_pages": formal_pages, "context_pages": context_pages,
            "page_text": page_text, "previous_scan_raw": previous_scan_raw,
        }
        chunk_prompts.append(prompt)
        return json.dumps(prompt, ensure_ascii=False)

    def build_merge(scans, page_count):
        payload = {"kind": "merge", "page_count": page_count, "scans": scans}
        merge_prompts.append(payload)
        return json.dumps(payload, ensure_ascii=False)

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))
    raw_chunks: dict[int, str] = {}
    submit_order: list[str] = []

    async def submit(prompt: str) -> str:
        if prompt.startswith("PROJECT"):
            return _project("6.1", "F-001001", ())
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        if prompt.startswith("SUMMARY"):
            return _summary()
        request = json.loads(prompt.splitlines()[0])
        submit_order.append(request["kind"] + (f":{len(submit_order) + 1}"))
        if request["kind"] == "merge":
            ids = {segment["id"] for scan in request["scans"] for segment in scan["scan"]["segments"]}
            assert ids == {"6.1"}
            return json.dumps({"projects": [{"id": "6.1", "title": "温度项目", "page_start": 10,
                                               "page_end": 65}], "no_projects_reason": ""}, ensure_ascii=False)

        chunk_number = len(raw_chunks) + 1
        pages = request["formal_pages"]
        if chunk_number == 1:
            body = {
                "reviewed_pages": pages,
                "segments": [{"id": "6.1", "title": "温度项目", "page_start": 10, "page_end": 32,
                              "start_status": "starts_here", "end_status": "continues_into_next",
                              "start_quote": "source page 10"}],
                "non_project_pages": [{"page": p, "reason": "前置全局内容"} for p in range(1, 10)],
            }
        elif chunk_number == 2:
            body = {
                "reviewed_pages": pages,
                "segments": [{"id": "6.1", "title": "温度项目", "page_start": 33, "page_end": 64,
                              "start_status": "continues_from_previous", "end_status": "continues_into_next"}],
                "non_project_pages": [],
            }
        elif chunk_number == 3:
            body = {
                "reviewed_pages": pages,
                "segments": [{"id": "6.1", "title": "温度项目", "page_start": 65, "page_end": 65,
                              "start_status": "continues_from_previous", "end_status": "ends_here"}],
                "non_project_pages": [{"page": p, "reason": "项目外全局内容"} for p in range(66, 71)],
            }
        else:
            raise AssertionError("unexpected extra chunk request")
        raw = json.dumps(body, ensure_ascii=False)
        raw_chunks[chunk_number] = raw
        return raw

    report = "\n\n".join(f"## Page {page}\nsource page {page}" for page in range(1, 71))
    result = await audit_workflow.execute_audit(report, [], 70, submit, tmp_path)

    assert result.startswith("> 报告已生成，部分结果待复核：模型未提供部分候选处置结论")
    assert "| F-001001 | 待复核 | — |" in result
    assert "### F-001001 [A]" in result
    assert [prompt["formal_pages"] for prompt in chunk_prompts] == [list(range(1, 33)), list(range(33, 65)), list(range(65, 71))]
    assert chunk_prompts[0]["context_pages"] == [33]
    assert chunk_prompts[1]["context_pages"] == [32, 65]
    assert chunk_prompts[2]["context_pages"] == [64]
    assert chunk_prompts[1]["previous_scan_raw"] == raw_chunks[1]
    assert chunk_prompts[2]["previous_scan_raw"] == raw_chunks[2]
    assert [entry.split(":", 1)[0] for entry in submit_order] == ["chunk", "chunk", "chunk", "merge"]
    assert "source page 32" in chunk_prompts[1]["page_text"][32]
    assert "source page 33" in chunk_prompts[1]["page_text"][33]
    assert "source page 65" in chunk_prompts[1]["page_text"][65]
    assert "source page 70" in chunk_prompts[2]["page_text"][70]
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert [chunk["status"] for chunk in manifest["index"]["chunks"]] == ["complete"] * 3
    assert [chunk["formal_pages"][0] for chunk in manifest["index"]["chunks"]] == [1, 33, 65]
    assert all((tmp_path / chunk["completed_response_file"]).is_file()
               for chunk in manifest["index"]["chunks"])
    assert manifest["index"]["chunk_project_ids"] == ["6.1"]


@pytest.mark.asyncio
async def test_long_index_stops_on_unclassified_chunk_and_never_merges_or_audits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    chunk_number = 0

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        return json.dumps({"formal_pages": formal_pages, "chunk_index": chunk_index})

    def build_merge(scans, page_count):
        return "MERGE SHOULD NEVER RUN"

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))

    async def submit(prompt: str) -> str:
        nonlocal chunk_number
        request = json.loads(prompt.splitlines()[0])
        chunk_number = request["chunk_index"]
        if chunk_number == 1:
            return json.dumps({"reviewed_pages": request["formal_pages"], "segments": [],
                               "non_project_pages": [{"page": page, "reason": "无项目内容"}
                                                     for page in request["formal_pages"]]})
        # The hint is ignored; canonical classifications still leave the second chunk uncovered.
        return json.dumps({"reviewed_pages": [], "segments": [], "non_project_pages": []})

    report = "\n\n".join(f"## Page {page}\nsource page {page}" for page in range(1, 71))
    with pytest.raises(ValueError, match="leaves formal pages unclassified"):
        await audit_workflow.execute_audit(report, [], 70, submit, tmp_path)

    assert chunk_number == 2
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert [chunk["status"] for chunk in manifest["index"]["chunks"]] == ["complete", "failed"]
    assert len(manifest["index"]["chunks"][1]["attempts"]) == 2
    assert len(manifest["index"]["chunks"]) == 2
    assert not list(tmp_path.glob("index-merge-raw.txt"))
    assert not (tmp_path / "index.json").exists()
    assert not (tmp_path / "audit-main-raw.md").exists()


@pytest.mark.asyncio
async def test_long_index_accepts_flagless_project_continuation_across_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        return json.dumps({"formal_pages": formal_pages, "chunk_index": chunk_index})

    def build_merge(scans, page_count):
        return json.dumps({"projects": [{"id": "P", "title": "Project", "page_start": 1,
                                          "page_end": 40}], "no_projects_reason": ""})

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))

    calls = 0

    async def submit(prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls <= 2:
            pages = list(range(1, 33)) if calls == 1 else list(range(33, 41))
        else:
            if calls == 3:
                return build_merge([], 40)
            if calls == 4:
                return _project("P", "F-001001", ())
            if _is_cross_review_prompt(prompt):
                return _cross_review_fixture(prompt)
            return _summary()
        if calls == 1:
            segment = {"id": "P", "title": "Project", "page_start": pages[0],
                       "page_end": pages[-1], "start_quote": "page 1"}
            return json.dumps({"segments": [segment]})
        segment = {"id": "P", "title": "Project", "page_start": pages[0], "page_end": pages[-1]}
        return json.dumps({"segments": [segment]})

    report = "\n\n".join(f"## Page {page}\npage {page}" for page in range(1, 41))
    await audit_workflow.execute_audit(report, [], 40, submit, tmp_path)
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert [chunk["status"] for chunk in manifest["index"]["chunks"]] == ["complete", "complete"]
    assert manifest["index"]["chunk_project_ids"] == ["P"]
    assert (tmp_path / "index.json").is_file()


def test_index_chunk_optional_review_flags_and_empty_containers_still_require_exact_coverage() -> None:
    pages = [1, 2]
    page_map = {1: "## Page 1\nActual project heading", 2: "## Page 2\nProject continuation"}
    valid = {
        "reviewed_pages": [2, 1],
        "segments": [{"id": "P-01", "title": "Project", "page_start": 1, "page_end": 2,
                      "start_quote": "Actual project heading"}],
    }
    scan = audit_workflow._validate_index_chunk(json.dumps(valid), pages, 2, page_map)
    assert scan["project_ids"] == ["P-01"]
    assert "reviewed_pages" not in scan
    assert scan["non_project_pages"] == []

    incomplete = {"segments": [{"id": "P-01", "title": "Project", "page_start": 1, "page_end": 1,
                                 "start_quote": "Actual project heading"}]}
    with pytest.raises(ValueError, match="leaves formal pages unclassified"):
        audit_workflow._validate_index_chunk(json.dumps(incomplete), pages, 2, page_map)

    missing_anchor = {"segments": [{"id": "P-01", "title": "Project", "page_start": 1, "page_end": 2}]}
    with pytest.raises(ValueError, match="new ID without a literal start_quote"):
        audit_workflow._validate_index_chunk(json.dumps(missing_anchor), pages, 2, page_map)


@pytest.mark.asyncio
async def test_long_index_rejects_same_id_segment_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        return json.dumps({"chunk_index": chunk_index})

    def build_merge(scans, page_count):
        raise AssertionError("merge must not run when a project has an internal page gap")

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))

    calls = 0

    async def submit(prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls <= 2:
            pages = list(range(1, 33)) if calls == 1 else list(range(33, 41))
        else:
            raise AssertionError("merge must not run when a project has an internal page gap")
        if calls == 1:
            segments = [
                {"id": "P", "title": "Project", "page_start": 1, "page_end": 10, "start_quote": "page 1"},
                {"id": "P", "title": "Project", "page_start": 12, "page_end": 32},
            ]
            return json.dumps({"segments": segments, "non_project_pages": [{"page": 11, "reason": "中间非项目页"}]})
        return json.dumps({"segments": [{"id": "P", "title": "Project", "page_start": 33, "page_end": 40}]})

    report = "\n\n".join(f"## Page {page}\npage {page}" for page in range(1, 41))
    with pytest.raises(ValueError, match="project P have a gap"):
        await audit_workflow.execute_audit(report, [], 40, submit, tmp_path)
    assert not (tmp_path / "index.json").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("merge_result, error", [
    ({"projects": [], "no_projects_reason": "none"}, "IDs differ from chunk scans"),
    ({"projects": [{"id": "P", "title": "Project", "page_start": 1, "page_end": 39}],
      "no_projects_reason": ""}, "range for project P must match"),
])
async def test_long_index_rejects_merge_that_drops_id_or_changes_exact_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, merge_result: dict, error: str,
) -> None:
    _install_builders(monkeypatch)

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        return json.dumps({"chunk_index": chunk_index})

    def build_merge(scans, page_count):
        return json.dumps(merge_result)

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))
    calls = 0

    async def submit(prompt: str) -> str:
        nonlocal calls
        calls += 1
        if calls >= 3:
            return json.dumps(merge_result)
        pages = list(range(1, 33)) if calls == 1 else list(range(33, 41))
        segment = {"id": "P", "title": "Project", "page_start": pages[0], "page_end": pages[-1]}
        if calls == 1:
            segment["start_quote"] = "page 1"
        return json.dumps({"segments": [segment]})

    report = "\n\n".join(f"## Page {page}\npage {page}" for page in range(1, 41))
    with pytest.raises(ValueError, match=error):
        await audit_workflow.execute_audit(report, [], 40, submit, tmp_path)
    assert not (tmp_path / "index.json").exists()


def test_project_heading_accepts_tight_and_spaced_numeric_titles() -> None:
    from audit_workflow import _check_project

    for heading in ("## 项目6.1", "##项目6.1", "## 项目 6.1"):
        markdown = _project("6.1", "F-001001", ()).replace("## 项目 6.1 项目核查", heading)
        assert _check_project(markdown, 1, []) == ["F-001001"]


def test_index_requires_reason_only_when_project_array_is_empty() -> None:
    partial_with_reason = {
        "projects": [{"id": "6.28", "title": "项目", "page_start": 456, "page_end": 472}],
        "no_projects_reason": "只看到部分页面，其他页面未识别",
    }
    assert audit_workflow._parse_index(json.dumps(partial_with_reason, ensure_ascii=False), 472)["projects"]

    complete_nonempty = {
        "projects": [{"id": "6.28", "title": "项目", "page_start": 456, "page_end": 472}],
        "no_projects_reason": "",
    }
    assert audit_workflow._parse_index(json.dumps(complete_nonempty), 472)["projects"]

    omitted_reason = {"projects": [{"id": "6.1", "title": "项目", "page_start": 1, "page_end": 2}]}
    assert "no_projects_reason" not in audit_workflow._parse_index(json.dumps(omitted_reason), 472)

    no_projects = {"projects": [], "no_projects_reason": "报告没有可识别的独立项目"}
    assert audit_workflow._parse_index(json.dumps(no_projects, ensure_ascii=False), 472) == no_projects


def test_index_chunk_start_quote_must_be_on_declared_native_page() -> None:
    pages = [1, 2]
    page_map = {1: "## Page 1\npreceding appendix", 2: "## Page 2\nActual project heading"}
    misplaced = {
        "reviewed_pages": pages,
        "segments": [{"id": "P-01", "title": "Project", "page_start": 1, "page_end": 2,
                      "start_status": "starts_here", "end_status": "ends_here",
                      "start_quote": "Actual project heading"}],
        "non_project_pages": [],
    }
    with pytest.raises(ValueError, match="start_quote.*start page 1"):
        audit_workflow._validate_index_chunk(json.dumps(misplaced), pages, 2, page_map)

    corrected = json.loads(json.dumps(misplaced))
    corrected["segments"][0]["page_start"] = 2
    corrected["segments"][0]["page_end"] = 2
    corrected["non_project_pages"] = [{"page": 1, "reason": "前置附录页"}]
    validated = audit_workflow._validate_index_chunk(json.dumps(corrected), pages, 2, page_map)
    assert validated["project_ids"] == ["P-01"]


def test_index_chunk_start_quote_ignores_whitespace_only_but_not_text_or_page_changes() -> None:
    pages = [12, 13]
    source = "7.4\n检测项目Test Item: D-02 耐腐蚀试验Corrosion test"
    page_map = {12: f"## Page 12\n{source}", 13: "## Page 13\nAdjacent page title"}
    scan = {
        "reviewed_pages": pages,
        "segments": [{
            "id": "P-04", "title": "Corrosion test", "page_start": 12, "page_end": 12,
            "start_status": "starts_here", "end_status": "ends_here",
            "start_quote": "7.4 检测项目Test Item: D-02 耐腐蚀试验 Corrosion test",
        }],
        "non_project_pages": [{"page": 13, "reason": "后续非项目页"}],
    }
    assert audit_workflow._validate_index_chunk(json.dumps(scan, ensure_ascii=False), pages, 13, page_map)["project_ids"] == ["P-04"]

    altered = json.loads(json.dumps(scan, ensure_ascii=False))
    altered["segments"][0]["start_quote"] = altered["segments"][0]["start_quote"].replace("D-02", "D-03")
    with pytest.raises(ValueError, match="start_quote.*start page 12"):
        audit_workflow._validate_index_chunk(json.dumps(altered, ensure_ascii=False), pages, 13, page_map)

    neighbor = json.loads(json.dumps(scan, ensure_ascii=False))
    neighbor["segments"][0]["start_quote"] = "Adjacent page title"
    with pytest.raises(ValueError, match="start_quote.*start page 12"):
        audit_workflow._validate_index_chunk(json.dumps(neighbor, ensure_ascii=False), pages, 13, page_map)


@pytest.mark.asyncio
async def test_long_index_retries_and_preserves_chunk_raw_when_start_quote_is_on_wrong_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    attempts = {1: 0, 2: 0}

    def build_chunk(page_text, formal_pages, context_pages, page_count, chunk_index, chunk_count,
                    *, previous_scan_raw=None):
        return json.dumps({"chunk_index": chunk_index, "formal_pages": formal_pages,
                           "page_text": page_text, "previous_scan_raw": previous_scan_raw})

    def build_merge(scans, page_count):
        return json.dumps({"scans": scans})

    monkeypatch.setattr(audit_workflow, "_load_chunk_index_builders", lambda: (build_chunk, build_merge))
    original_bad = None
    prompts: list[str] = []

    async def submit(prompt: str) -> str:
        nonlocal original_bad
        prompts.append(prompt)
        if prompt.startswith("PROJECT"):
            return _project("P-01", "F-001001", ())
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        if prompt.startswith("SUMMARY"):
            return _summary()
        request = json.loads(prompt.splitlines()[0])
        if "scans" in request:
            return json.dumps({"projects": [{"id": "P-01", "title": "Project", "page_start": 2,
                                               "page_end": 33}], "no_projects_reason": ""})
        chunk_index = request["chunk_index"]
        attempts[chunk_index] += 1
        pages = request["formal_pages"]
        if chunk_index == 1:
            if attempts[1] == 1:
                body = {"reviewed_pages": pages,
                        "segments": [{"id": "P-01", "title": "Project", "page_start": 1, "page_end": 32,
                                      "start_status": "starts_here", "end_status": "continues_into_next",
                                      "start_quote": "Actual project heading"}],
                        "non_project_pages": []}
                original_bad = json.dumps(body)
                return original_bad
            body = {"reviewed_pages": pages,
                    "segments": [{"id": "P-01", "title": "Project", "page_start": 2, "page_end": 32,
                                  "start_status": "starts_here", "end_status": "continues_into_next",
                                  "start_quote": "Actual project heading"}],
                    "non_project_pages": [{"page": 1, "reason": "前置内容"}]}
        else:
            body = {"reviewed_pages": pages,
                    "segments": [{"id": "P-01", "title": "Project", "page_start": 33, "page_end": 33,
                                  "start_status": "continues_from_previous", "end_status": "ends_here"}],
                    "non_project_pages": []}
        return json.dumps(body)

    report = "\n\n".join(
        f"## Page {page}\n{'Actual project heading' if page == 2 else f'page {page} body'}"
        for page in range(1, 34)
    )
    await audit_workflow.execute_audit(report, [], 33, submit, tmp_path)

    first_path = tmp_path / "index/index-chunks/001-raw.json.txt"
    retry_path = tmp_path / "index/index-chunks/001-retry-raw.json.txt"
    assert first_path.read_text(encoding="utf-8") == original_bad
    assert retry_path.is_file()
    assert original_bad in prompts[1]
    assert "start_quote is not present on its declared start page 1" in prompts[1]
    assert "重新核对受影响正式页的原生文本" in prompts[1]
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    attempts_record = manifest["index"]["chunks"][0]["attempts"]
    assert len(attempts_record) == 2
    retry_request = next(item for item in manifest["requests"] if item["stage"] == "index-chunk:001"
                         and item["response_file"].endswith("001-retry-raw.json.txt"))
    assert retry_request["prompt_characters"] > 0


def test_project_rejects_empty_fixed_sections_even_if_material_names_are_present() -> None:
    from audit_workflow import _check_project

    markdown = (
        "## 项目 6.1 温度\n"
        "### 核查依据\n"
        "### 数值核查\n"
        "### 设备台账\n"
        "### 项目问题\n"
        "M01 设备台账.xlsx\n"
    )
    with pytest.raises(ValueError, match="empty content.*核查依据"):
        _check_project(markdown, 1, [{"reference_id": "M01", "filename": "设备台账.xlsx"}])


def test_project_issue_block_is_content_of_project_issues_section() -> None:
    from audit_workflow import _check_project

    markdown = (
        "## 项目 6.1 温度\n"
        "### 核查依据\n项目适用规则及来源。\n"
        "### 数值核查\n全部样品值与限值已逐项核对。\n"
        "### 设备台账\n本项目设备及来源行逐台对照。\n"
        "### 项目问题\n"
        "### F-001001 [B] 样品异常（R10）\n"
        "页码与原文证据、边界和影响说明。\n"
    )
    assert _check_project(markdown, 1, []) == ["F-001001"]


@pytest.mark.parametrize("level", ["#", "##", "####", "#####", "######"])
def test_project_rejects_finding_definition_at_wrong_heading_level(level: str) -> None:
    markdown = _project("6.1", "F-001001", ()).replace(
        "### F-001001", f"{level} F-001001", 1
    )
    with pytest.raises(ValueError, match=r"exactly three #.*###"):
        _check = audit_workflow._check_project
        _check(markdown, 1, [])


def test_project_finding_reference_in_prose_or_code_is_not_a_heading_definition() -> None:
    markdown = _project("6.1", "F-001001", ()).replace(
        "### F-001001", "正文引用 F-001001。\n```markdown\n#### F-009999\n```\n### F-001001", 1
    )
    assert audit_workflow._check_project(markdown, 1, []) == ["F-001001"]


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5, 6])
def test_markdown_normalizes_finding_heading_and_same_line_metadata_without_changing_values(level: int) -> None:
    raw = _project("6.1", "F-001001", ()).replace(
        "### F-001001 [A] 核查说明（R10）",
        f"{'#' * level} F-001001 [A] 实测问题（R10）",
    ).replace(
        "问题详情。",
        "- **规则号**：`R10`；**等级**：`A · 严重`；保留说明 42。**页码**：第 8 页；**位置**：表 2。\n"
        "- **原文上下文**：温度 42℃\n- **影响**：边界判断不一致\n"
        "- **整改建议**：核查\n- **关联问题**：无",
    )

    normalized = audit_workflow._markdown(raw, "synthetic project")

    assert "### F-001001 [A] 实测问题（R10）" in normalized
    assert "#### F-001001" not in normalized
    for value in ("`R10`", "`A · 严重`", "保留说明 42。", "第 8 页", "表 2", "温度 42℃",
                  "边界判断不一致", "核查", "无"):
        assert value in normalized
    assert "- **等级**：`A · 严重`" in normalized
    assert "- **页码**：第 8 页" in normalized
    assert audit_workflow._check_project(normalized, 1, [], {"R10": "A"}) == ["F-001001"]

    from audit_delivery import _finding_context
    finding_block = normalized[normalized.index("### F-001001"):]
    page, quote = _finding_context(finding_block)
    assert page == 8
    assert quote == "温度 42℃"


def test_markdown_format_normalization_preserves_model_severity_judgment() -> None:
    raw = _project("6.1", "F-001001", ()).replace(
        "`A · 严重`", "`B · 主要`"
    )
    normalized = audit_workflow._markdown(raw, "synthetic project")
    assert "[A]" in normalized and "`B · 主要`" in normalized
    assert audit_workflow._check_project(normalized, 1, [], {"R10": "A"}) == ["F-001001"]


def test_bold_standalone_finding_titles_normalize_outside_fences_only() -> None:
    raw = (
        "# Report\n\n**F-000-001 [A] First global finding**\n\n"
        "**F-000-002 [B] Second global finding**\n\n"
        "**F-000-003 [A]**\n\n"
        "An ordinary bold reference **F-000-004 [A]** remains text.\n\n"
        "```markdown\n**F-000-005 [A] code sample**\n```\n"
    )
    normalized = audit_workflow._normalize_finding_markdown(raw)
    assert "### F-000-001 [A] First global finding" in normalized
    assert "### F-000-002 [B] Second global finding" in normalized
    assert "**F-000-003 [A]**" in normalized
    assert "An ordinary bold reference **F-000-004 [A]** remains text." in normalized
    assert "```markdown\n**F-000-005 [A] code sample**\n```" in normalized


@pytest.mark.parametrize("opening, closing", [
    ("```markdown", "```"), ("```md", "```"), ("```", "```"),
    ("```MARKDOWN", "```"), ("~~~md", "~~~"), ("~~~", "~~~"),
])
def test_project_markdown_accepts_common_outer_fences(opening: str, closing: str) -> None:
    raw = f"{opening}\n{_project('6.1', 'F-001001', ())}\n{closing}"
    normalized = audit_workflow._markdown(raw, "synthetic project")
    assert "## 项目 6.1 项目核查" in normalized
    assert audit_workflow._check_project(normalized, 1, []) == ["F-001001"]


@pytest.mark.parametrize("prefix", [" * ", " + ", "  - "])
def test_finding_metadata_list_prefix_is_normalized_for_delivery_parser(prefix: str) -> None:
    raw = _project("6.1", "F-001001", ()).replace(
        "问题详情。", f"{prefix}**页码**：第 8 页；**原文上下文**：温度 42℃\n"
    )
    normalized = audit_workflow._markdown(raw, "synthetic project")
    finding_block = normalized[normalized.index("### F-001001"):]

    from audit_delivery import _finding_context_data
    pages, quote = _finding_context_data(finding_block)
    assert pages == [(8, 8)]
    assert quote == "温度 42℃"
    assert "\n- **页码**：第 8 页" in finding_block
    assert "\n- **原文上下文**：温度 42℃" in finding_block


def test_global_rejects_wrong_finding_heading_level(monkeypatch: pytest.MonkeyPatch) -> None:
    from run_document_audit import validate_markdown as original_validate

    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    report = "# 审核报告\n## 全局问题\n#### F-000001 [B] 问题\n正文。"
    with pytest.raises(ValueError, match=r"exactly three #.*###"):
        audit_workflow._check_global(report, [])
    monkeypatch.setattr("run_document_audit.validate_markdown", original_validate)


def test_project_severity_metadata_is_preserved_without_local_business_gate():
    markdown = _project("6.1", "F-001001", ()).replace(
        "[A] 核查说明（R10）", "[B] 核查说明（R10）"
    ).replace("问题详情。", "- **等级**：`B · 主要`\n问题详情。")
    assert audit_workflow._check_project(markdown, 1, [], {"R10": "A"}) == ["F-001001"]

    correct = markdown.replace("[B]", "[A]").replace("`B · 主要`", "`A · 严重`")
    assert audit_workflow._check_project(correct, 1, [], {"R10": "A"}) == ["F-001001"]

    title_only = correct.replace("- **等级**：`A · 严重`\n", "")
    detail_only = correct.replace("[A] 核查说明（R10）", "核查说明（R10）")
    assert audit_workflow._check_project(title_only, 1, [], {"R10": "A"}) == ["F-001001"]
    assert audit_workflow._check_project(detail_only, 1, [], {"R10": "A"}) == ["F-001001"]


@pytest.mark.asyncio
async def test_project_severity_mismatch_reaches_final_llm_without_rewriting_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    index = json.dumps({"projects": [{"id": "6.1", "title": "存储", "page_start": 1, "page_end": 1}],
                        "no_projects_reason": ""}, ensure_ascii=False)
    project = _project("6.1", "F-001001", ()).replace(
        "[A] 核查说明（R10）", "[B] 核查说明（R10）"
    ).replace("`A · 严重`", "`B · 主要`")
    requests: list[str] = []

    async def submit(prompt: str) -> str:
        requests.append(prompt)
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return project
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        return _summary()

    report = "## Page 1\n报告内容。"
    await audit_workflow.execute_audit(report, [], 1, submit, tmp_path)
    assert len(requests) == 4
    assert "F-001001 [B]" in requests[-1]
    assert "`B · 主要`" in requests[-1]
    from _rules import load_rules
    project_prompt = next(prompt for prompt in requests if prompt.startswith("PROJECT"))
    assert (tmp_path / "projects" / "001-raw.md").read_text(encoding="utf-8") == _fixture_contract_response(
        project, project_prompt, load_rules(), [],
    )


def test_finding_id_sequences_need_uniqueness_not_consecutive_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    from run_document_audit import validate_markdown as original_validate

    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    project = _project("6.1", "F-001007", ())
    assert audit_workflow._check_project(project, 1, []) == ["F-001007"]
    global_report = "# Report\n## Global\n### F-000009 [B] Finding\nDetails."
    assert audit_workflow._check_global(global_report, [])
    monkeypatch.setattr("run_document_audit.validate_markdown", original_validate)


def test_global_accepts_rule_scoped_final_finding_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    from run_document_audit import validate_markdown as original_validate

    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    report = (
        "# Report\n## Global\n"
        "### F-R19-0001 [B] Final finding（R19）\n"
        "- **规则号**：`R19`\n- **页码**：6\n- **原文上下文**：设备记录。\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-R19-0001 | 成立 | B | 设备记录已确认 |\n"
    )
    assert "F-R19-0001" in audit_workflow._check_global(report, ["R19"])
    monkeypatch.setattr("run_document_audit.validate_markdown", original_validate)


def test_global_rejects_final_finding_from_unauthorized_rule():
    report = (
        "# 审核报告\n**总评：不通过**\n\n"
        "### F-R71-0001 [B] 未授权问题（R71）\n详情。\n"
    )
    with pytest.raises(ValueError, match="Global finding IDs"):
        audit_workflow._check_global(report, ["R19"])


def test_global_accepts_supplied_project_detail_ids_until_combined_canonicalization(monkeypatch: pytest.MonkeyPatch) -> None:
    from run_document_audit import validate_markdown as original_validate

    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    report = (
        "# Report\n## Global\n"
        "### F-001-001 [B] Project detail（R19）\n"
        "- **规则号**：`R19`\n- **页码**：6\n- **原文上下文**：设备记录。\n\n"
        "### F-000-001 [B] Global detail（R19）\n"
        "- **规则号**：`R19`\n- **页码**：6\n- **原文上下文**：设备记录。\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-001 | 成立 | B | 全局确认 |\n"
    )
    normalized = audit_workflow._check_global(report, [], project_finding_ids={"F-001-001"})
    assert "**分项问题复核：F-001-001 [B] Project detail（R19）**" in normalized
    monkeypatch.setattr("run_document_audit.validate_markdown", original_validate)


def test_global_mapping_satisfies_project_disposition_without_pending_duplicate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **_kwargs: text)
    report = (
        "# Report\n## Global\n"
        "### F-001-001 [B] Project detail（R19）\n详情。\n"
        "### F-000-001 [B] Global detail（R19）\n详情。\n\n"
        "| 原候选编号 | 规则号 | 全局复核结果 | 最终问题编号 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R19 | 成立 | F-000-001 | B | 已确认 |\n\n"
        "| FID | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-000-001 | R19 | 成立 | B | 已确认 |\n"
    )

    normalized = audit_workflow._check_global(
        report, ["R19"], project_finding_ids={"F-001-001"},
    )

    assert "F-001-001 |  | 待复核" not in normalized


def test_global_coverage_ignores_local_appendix_tables_but_requires_main_rows() -> None:
    from _rules import load_rules

    main_rows = "\n".join([
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |",
        "| --- | --- | --- | --- | --- | --- |",
        *(f"| {rule} | 模块 | 检查项 | A | 通过 | 主报告依据 |" for rule in load_rules().ids),
    ])
    appendix = "\n".join([
        "## 附录：项目局部对照表",
        "| 规则 | 局部结果 |",
        "| --- | --- |",
        "| R10 | 项目局部说明 |",
    ])
    report = f"# 审核报告\n\n## 5. 检查覆盖表（内置规则）\n{main_rows}\n\n{appendix}"
    assert validate_markdown(report) == report

    incomplete = main_rows.replace("| R10 | 模块 | 检查项 | A | 通过 | 主报告依据 |\n", "")
    with pytest.raises(ValueError, match="R10"):
        validate_markdown(f"# 审核报告\n\n## 5. 检查覆盖表（内置规则）\n{incomplete}\n\n{appendix}")

    rows_without_header = "\n".join(main_rows.splitlines()[2:])
    with pytest.raises(ValueError, match="R01"):
        validate_markdown(f"# 审核报告\n\n## 5. 任意标题\n{rows_without_header}\n\n{appendix}")


def _confirmed_finding_coverage_fixture(status: str, *, finding_rule: str = "R77") -> str:
    return (
        "# 审核报告\n**总评：不通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        f"| R77 | 模块 | 检查项 | B | {status} | 已核对证据 |\n\n"
        "## 2. 问题清单\n**候选处置表**\n\n"
        "| 原候选编号 | 最终问题编号 | 处置 | 规则号 | 说明 |\n| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-000-001 | 成立 | R77 | 确认问题 |\n\n"
        "**问题总表**\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n| --- | --- | --- | --- | --- |\n"
        f"| F-000-001 | {finding_rule} | 成立 | B | 已核实 |\n\n"
        f"### F-000-001 [B] 已确认问题（{finding_rule}）\n"
        f"- **规则号**：`{finding_rule}`\n- **原文上下文**：已核实。\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n| --- | --- | --- | --- |\n"
        "| F-000-001 | 成立 | B | 已核实 |\n"
    )


def test_global_coverage_confirmed_finding_is_canonicalized_only_for_matching_rule_and_fid():
    from run_document_audit import _coverage_rows

    raw = _confirmed_finding_coverage_fixture("成立（F-000-001）")
    from run_document_audit import _report_completeness_warnings
    assert "coverage_row_missing:R77" not in _report_completeness_warnings(raw, ["R77"])

    normalized = audit_workflow._check_global(
        raw, ["R77"], project_finding_ids={"F-001-001"},
    )
    coverage_row = _coverage_rows(normalized, ["R77"])["R77"][0]
    assert "| B | 不通过 |" in coverage_row
    assert "| F-001-001 | F-000-001 | 成立 | R77 | 确认问题 |" in normalized
    assert "| F-000-001 | R77 | 成立 | B | 已核实 |" in normalized
    from run_document_audit import normalize_publishable_report
    rebuilt_from_source = normalize_publishable_report(
        raw, ["R77"], preserved_source_markdown=raw,
    )
    assert "| R77 | 模块 | 检查项 | B | 不通过 |" in rebuilt_from_source

    mismatch = _confirmed_finding_coverage_fixture("成立（F-000-001）", finding_rule="R78")
    rebuilt = normalize_publishable_report(mismatch, ["R77"])
    assert "| R77 | 模块 | 检查项 | B | 待复核 |" in rebuilt
    assert "规则号一致" in rebuilt


@pytest.mark.parametrize("status", [
    "不成立（F-000-001）", "条件成立", "尚未成立", "成立（F-000-001）",
])
def test_global_coverage_unknown_or_ambiguous_states_get_format_reason(status: str):
    from run_document_audit import normalize_publishable_report

    markdown = _confirmed_finding_coverage_fixture(status).replace(
        "| F-001-001 | F-000-001 | 成立 | R77 | 确认问题 |",
        "| F-001-001 | F-000-001 | 待复核 | R77 | 尚未确认 |",
    )
    rebuilt = normalize_publishable_report(markdown, ["R77"])

    assert "| R77 | 模块 | 检查项 | B | 待复核 |" in rebuilt
    assert f"格式无法识别；规则结果必须使用" in rebuilt
    assert status in rebuilt
    assert "模型未提供此规则结论" not in rebuilt


@pytest.mark.parametrize("main_decision", ["撤回", "待复核"])
def test_coverage_canonicalization_ignores_appendix_and_rejects_main_disposition_conflict(
    main_decision: str,
):
    from run_document_audit import _canonicalize_confirmed_finding_coverage

    main = _confirmed_finding_coverage_fixture("成立（F-000-001）").replace(
        "| F-000-001 | 成立 | B | 已核实 |",
        f"| F-000-001 | {main_decision} | B | 处置未确认 |",
    )
    markdown = main + "\n# 附录：分项目审核原文\n\n" + _confirmed_finding_coverage_fixture(
        "成立（F-000-001）",
    )

    normalized = _canonicalize_confirmed_finding_coverage(markdown)

    assert "| R77 | 模块 | 检查项 | B | 成立（F-000-001） |" in normalized
    assert f"| F-000-001 | {main_decision} | B | 处置未确认 |" in normalized


def test_dynamic_rule_result_parser_accepts_complete_qualified_states_only():
    ruleset = type("DynamicRules", (), {
        "rules": {rule_id: {} for rule_id in ("R77", "R78", "R79", "R80", "R81", "R82")},
    })()
    markdown = (
        "## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        "| R77 | 模块 | 项目一 | B | 不通过 | 证据 |\n"
        "| R78 | 模块 | 项目二 | B | 通过（指定范围） | 证据 |\n"
        "| R79 | 模块 | 项目三 | B | 待复核（原因明确） | 证据 |\n"
        "| R80 | 模块 | 项目四 | B | 条件成立 | 说明 |\n"
        "| R81 | 模块 | 项目五 | B | 尚未成立 | 说明 |\n"
        "| R82 | 模块 | 项目六 | B | NA | 无适用对象 |\n"
    )

    responses = audit_workflow._extract_rule_responses(markdown, ruleset)

    assert len(responses) == 6
    assert [rule_id for rule_id, item in responses.items() if item["result"] == "不通过"] == ["R77"]
    assert responses["R78"]["status"] == "responded"
    assert responses["R79"]["status"] == "responded"
    assert responses["R80"]["status"] == "malformed"
    assert responses["R81"]["status"] == "malformed"
    assert responses["R82"]["status"] == "responded"
    assert responses["R82"]["result"] == "不适用"


def test_dynamic_rule_result_parser_reads_published_heading_and_stops_at_next_section():
    ruleset = type("DynamicRules", (), {"rules": {"R01": {}, "R02": {}}})()
    markdown = (
        "## 4. 审核规则检查结果\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 资料 | 条目一 | B | 通过 | 报告第1页 |\n"
        "## 附加说明\n"
        "| Item | Outcome | Notes |\n"
        "| --- | --- | --- |\n"
        "| R02 | Not applicable | unrelated table |\n"
    )

    responses = audit_workflow._extract_rule_responses(markdown, ruleset)

    assert responses == {"R01": {"status": "responded", "result": "通过", "basis": "报告第1页"}}


def test_summary_pending_preservation_updates_headingless_rule_table():
    markdown = (
        "| Evidence | Result | Severity | Check item | Module | Rule ID |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| p.1 | 通过 | B | First item | Accounts | R01 |\n"
    )

    result = audit_workflow._preserve_upstream_pending(markdown, {"R01"}, set())

    assert "| p.1 | 待复核 | B | First item | Accounts | R01" in result


def test_cross_review_pending_rewriter_requires_full_main_report_schema():
    markdown = (
        "| Rule | Result | Basis |\n| --- | --- | --- |\n| R01 | 通过 | cross review |\n"
    )

    result = audit_workflow._force_missing_cross_rules_pending(markdown, {"R01"})

    assert result == markdown


def test_rule_table_reader_and_pending_rewriter_use_schema_not_heading_or_id_count():
    ruleset = type("DynamicRules", (), {"rules": {"X9": {}, "Z104": {}}})()
    markdown = (
        "| Note | State |\n| --- | --- |\n| X9 | Pass |\n\n"
        "```markdown\n| Rule ID | Result | Basis |\n| --- | --- | --- |\n| X9 | Fail | example |\n```\n\n"
        "| Evidence | Result | Severity | Check item | Module | Rule ID |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| p.1 | 通过 | B | First | Accounts | X9 |\n"
        "| absent | 通过 | C | Second | Identity | Z104 |\n"
    )

    responses = audit_workflow._extract_rule_responses(markdown, ruleset, full_report=True)
    demoted = audit_workflow._preserve_upstream_pending(markdown, {"Z104"}, set())

    assert responses["X9"] == {"status": "responded", "result": "通过", "basis": "p.1"}
    assert responses["Z104"]["result"] == "通过"
    assert "| absent | 待复核 | C | Second | Identity | Z104 |" in demoted


def test_duplicate_rows_across_full_rule_tables_are_malformed_not_preferred():
    ruleset = type("DynamicRules", (), {"rules": {"X9": {}}})()
    table = (
        "| # | Module | Check item | Severity | Result | Evidence |\n"
        "| --- | --- | --- | --- | --- | --- |\n| X9 | M | A | B | Pass | p1 |\n"
    )
    markdown = table + "\n" + table

    responses = audit_workflow._extract_rule_responses(markdown, ruleset, full_report=True)

    assert responses["X9"]["status"] == "malformed"
    assert responses["X9"]["result"] == "待复核"


def test_short_or_extra_rule_rows_are_malformed_with_reordered_headers():
    ruleset = type("DynamicRules", (), {"rules": {"X9": {}, "Z104": {}, "W12": {}}})()
    markdown = (
        "| Rule ID | Severity | Check item | Module | Result | Evidence |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| X9 | B | First | Accounts | 通过 | p.1 |\n"
        "| Z104 | C | Second | Identity | 通过 | p.2 | extra |\n"
        "| W12 | A | Third | Billing | 通过 |\n"
    )

    responses = audit_workflow._extract_rule_responses(markdown, ruleset, full_report=True)

    assert responses["X9"]["status"] == "responded"
    assert responses["Z104"]["status"] == "malformed"
    assert responses["W12"]["status"] == "malformed"


def test_compact_finding_disposition_table_does_not_shadow_project_rule_table():
    ruleset = type("DynamicRules", (), {"rules": {"R01": {}}})()
    markdown = (
        "| 问题编号 | 规则号 | 复核结果 | 理由/依据 |\n"
        "| --- | --- | --- | --- |\n"
        "| F-001-001 | R01 | 成立 | 已确认问题 |\n\n"
        "| 规则号 | 结果 | 依据/限制 |\n"
        "| --- | --- | --- |\n"
        "| R01 | 通过 | 项目核查依据 |\n"
    )

    responses = audit_workflow._extract_rule_responses(markdown, ruleset)

    assert responses["R01"] == {
        "status": "responded", "result": "通过", "basis": "项目核查依据",
    }


def test_output_metadata_severity_is_not_rewritten_or_locally_rejected():
    report = _summary().replace("[B] 全局问题（R01）", "[A] 全局问题（R01）").replace(
        "### F-000001 [A] 全局问题（R01）\n- **规则号**：`R01`\n- **等级**：`B · 主要`",
        "### F-000001 [A] 全局问题（R01）\n- **规则号**：`R01`\n- **等级**：`A · 严重`",
    )
    assert validate_markdown(report) == report
    assert validate_markdown(report, rule_severities={"R01": "B"}) == report

    corrected = report.replace("[A] 全局问题", "[B] 全局问题").replace("`A · 严重`", "`B · 主要`")
    assert validate_markdown(corrected, rule_severities={"R01": "B"}) == corrected


def test_output_metadata_uses_enabled_extension_rule_ids_from_loaded_map():
    body = (
        "# 审核报告\n## 项目问题\n"
        "### F-000001 [A] 扩展规则发现（X01）\n"
        "- **规则号**：`X01`\n- **等级**：`A · 严重`\n"
        "证据说明用于校验等级元数据的基础格式，不包含任何业务推断或自动修正。\n"
    )
    assert validate_markdown(body, required_rule_ids=[], rule_severities={"X01": "B"}) == body.strip()
    corrected = body.replace("[A]", "[B]").replace("`A · 严重`", "`B · 主要`")
    assert validate_markdown(corrected, required_rule_ids=[], rule_severities={"X01": "B"}) == corrected.strip()

    # Rule references remain structurally accepted; severity reconciliation is
    # left to the final language-model summary.
    conflict = corrected.replace("`X01`", "`R14`")
    assert validate_markdown(conflict, required_rule_ids=[],
                              rule_severities={"X01": "B", "R14": "A"}) == conflict.strip()


async def _record(events: list[dict], event: dict) -> None:
    events.append(event)


@pytest.mark.asyncio
async def test_empty_project_index_requires_reason_and_still_runs_global_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_builders(monkeypatch)
    responses = iter([
        '{"projects":[],"no_projects_reason":"报告没有独立检测项目"}',
        _summary(),
    ])
    prompts: list[str] = []

    async def submit(prompt: str) -> str:
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return next(responses)
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt, outcome="通过")
        return next(responses)

    result = await audit_workflow.execute_audit(
        "## Page 1\n全文", [], 1, submit, tmp_path
    )
    assert result.startswith("# 审核报告")
    assert len(prompts) == 3
    assert "没有独立检测项目" in json.loads(
        (tmp_path / "index.json").read_text(encoding="utf-8")
    )["no_projects_reason"]
    assert json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))["summary"]["status"] == "complete"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "index_response",
    [
        '{"projects":[{"id":"6.1","title":"A","page_start":0,"page_end":1}],"no_projects_reason":""}',
        '{"projects":[{"id":"6.1","title":"A","page_start":1,"page_end":1},{"id":"6.1","title":"B","page_start":1,"page_end":1}],"no_projects_reason":""}',
        '{"projects":[],"no_projects_reason":""}',
    ],
)
async def test_invalid_index_after_one_correction_stops_without_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index_response: str
) -> None:
    _install_builders(monkeypatch)
    calls = 0

    async def submit(prompt: str) -> str:
        nonlocal calls
        calls += 1
        return index_response

    with pytest.raises(ValueError):
        await audit_workflow.execute_audit("## Page 1\nbody", [], 1, submit, tmp_path)
    assert calls == 2
    assert not (tmp_path / "audit.md").exists()
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["index"]["status"] == "failed"
    assert (tmp_path / "index" / "index-raw.txt").is_file()
    assert (tmp_path / "index" / "index-retry-raw.txt").is_file()


@pytest.mark.asyncio
async def test_bad_project_response_retries_and_publishes_explicit_incomplete_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_builders(monkeypatch)
    index = '{"projects":[{"id":"6.1","title":"A","page_start":1,"page_end":1}],"no_projects_reason":""}'
    bad = _project("6.1", "F-001001", ("台账.xlsx",)).replace("### 核查依据", "### 错误依据")
    async_calls = 0
    prompts: list[str] = []

    async def submit(prompt: str) -> str:
        nonlocal async_calls
        async_calls += 1
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return index
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if prompt.startswith("SUMMARY"):
            from _rules import load_rules
            from audit_summary_test_support import add_summary_contract
            return add_summary_contract(_pending_summary(), prompt, load_rules())
        return bad

    await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\nbody", [{"filename": "台账.xlsx", "content": "x"}],
        1, submit, tmp_path,
    )
    project_prompts = [prompt for prompt in prompts if prompt.startswith("PROJECT")]
    assert len(project_prompts) == 2
    assert any("# 本次任务：跨项目分组规划" in prompt for prompt in prompts)
    assert any(prompt.startswith("SUMMARY") for prompt in prompts)
    assert (tmp_path / "projects" / "001-raw.md").read_text(encoding="utf-8") == bad
    assert (tmp_path / "projects" / "001-retry-raw.md").read_text(encoding="utf-8") == bad
    assert "<PREVIOUS_PROJECT_REVIEW_RAW>" in prompts[2]
    assert bad in prompts[2]
    assert "F-001001" in prompts[2] and "M01" in prompts[2] and "台账.xlsx" in prompts[2]
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["failure_kind"] == "invalid_return"
    assert manifest["unavailable_project_scopes"][0]["page_ranges"] == [[1, 1]]
    assert (tmp_path / "audit.md").exists()


@pytest.mark.asyncio
async def test_global_format_retry_includes_previous_raw_without_losing_ids_or_material_refs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    no_projects = '{"projects":[],"no_projects_reason":"全文没有独立检测项目"}'
    first_summary = _summary().replace("| R01 | 模块 | 检查项 | B | 通过 | 证据 |\n", "")
    prompts: list[str] = []
    summary_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_calls
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return no_projects
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt, outcome="通过")
        summary_calls += 1
        return first_summary

    result = await audit_workflow.execute_audit(
        "## Page 1\n报告正文", [{"filename": "台账.xlsx", "kind": "ledger", "content": "M01来源"}],
        1, submit, tmp_path,
    )

    assert len([prompt for prompt in prompts if prompt.startswith("SUMMARY")]) == 1
    assert "报告已生成，部分结果待复核" in result
    assert "报告正文" not in prompts[-1]
    assert "| R01 | 页码 | 页码连续完整 | C | 待复核 | 模型未提供此规则结论 |" in result
    assert "| R01 | 页码 | 页码连续完整 | C | 通过 | 证据 |" not in result
    assert "F-000001" in result and "M01" in prompts[-1] and "台账.xlsx" in prompts[-1]
    from _rules import load_rules
    from audit_summary_test_support import add_summary_contract
    first_summary_prompt = next(prompt for prompt in prompts if prompt.startswith("SUMMARY"))
    assert (tmp_path / "audit-main-raw.md").read_text(encoding="utf-8") == add_summary_contract(
        first_summary, first_summary_prompt, load_rules(),
    )
    assert not (tmp_path / "audit-main-retry-raw.md").exists()


@pytest.mark.asyncio
async def test_summary_allows_one_format_then_one_provenance_correction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    responses = iter([
        "model did not return a report",
        _pending_summary() + "\n```summary_provenance\n{}\n```",
        _pending_summary(),
    ])
    summary_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_calls
        if prompt.startswith("INDEX"):
            return '{"projects":[],"no_projects_reason":"无独立项目"}'
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        summary_calls += 1
        return next(responses)

    await audit_workflow.execute_audit("## Page 1\n报告正文", [], 1, submit, tmp_path)

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    attempts = manifest["summary"]["attempts"]
    assert summary_calls == 3
    assert [item["status"] for item in attempts] == [
        "invalid_format", "invalid_provenance", "complete",
    ]
    assert attempts[2]["response_file"] == "audit-main-retry-02-raw.md"
    assert manifest["summary"]["status"] == "complete"
    assert (tmp_path / "audit.md").is_file()


@pytest.mark.asyncio
async def test_repeated_summary_format_failure_stops_after_one_correction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    responses = iter(["invalid first report", "invalid corrected report"])
    summary_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_calls
        if prompt.startswith("INDEX"):
            return '{"projects":[],"no_projects_reason":"无独立项目"}'
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        summary_calls += 1
        return next(responses)

    with pytest.raises(ValueError):
        await audit_workflow.execute_audit("## Page 1\n报告正文", [], 1, submit, tmp_path)

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert summary_calls == 2
    assert [item["status"] for item in manifest["summary"]["attempts"]] == [
        "invalid_format", "invalid_format",
    ]
    assert manifest["summary"]["status"] == "failed"
    assert not (tmp_path / "audit.md").exists()


@pytest.mark.asyncio
async def test_repeated_summary_provenance_failure_publishes_pending_after_one_correction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    invalid = _pending_summary() + "\n```summary_provenance\n{}\n```"
    responses = iter([invalid, invalid])
    summary_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_calls
        if prompt.startswith("INDEX"):
            return '{"projects":[],"no_projects_reason":"无独立项目"}'
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        summary_calls += 1
        return next(responses)

    result = await audit_workflow.execute_audit(
        "## Page 1\n报告正文", [], 1, submit, tmp_path,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    attempts = manifest["summary"]["attempts"]
    assert summary_calls == 2
    assert [item["status"] for item in attempts] == [
        "invalid_provenance", "invalid_provenance_pending",
    ]
    assert manifest["summary"]["status"] == "needs_review"
    assert (tmp_path / "audit.md").is_file()
    assert "```summary_provenance" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("correction_failure", ("transport", "invalid_format"))
async def test_failed_summary_correction_keeps_valid_candidate_and_demotes_mismatched_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, correction_failure: str,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules
    from audit_summary_test_support import add_summary_contract

    summary_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_calls
        if prompt.startswith("INDEX"):
            return '{"projects":[],"no_projects_reason":"无独立项目"}'
        if "# 本次任务：跨项目分组规划" in prompt:
            return _fixture_group_plan(prompt)
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        summary_calls += 1
        if summary_calls == 1:
            candidate = _pending_summary().replace(
                "## 全局问题",
                "| F-000001 | 成立 | B | 核查发现 |\n## 全局问题\n"
                "### F-000001 [B] 核查发现（R01）\n- **规则号**：`R01`\n"
                "- **等级**：`B · 主要`\n详情。",
            ).replace(
                "| R02 | 模块 | 检查项 | B | 待复核 | 项目审核范围未完整覆盖 |",
                "| R02 | 模块 | 检查项 | B | 不适用 | 不存在该类事项 |",
            )
            valid = add_summary_contract(candidate, prompt, load_rules())
            opening = "```summary_provenance\n"
            start = valid.index(opening) + len(opening)
            end = valid.index("\n```", start)
            contract = json.loads(valid[start:end])
            contract["findings"] = [{
                "finding_id": "F-000001", "rule_id": "R01", "disposition": "成立",
                "reason": "Fixture finding evidence does not match source M02.",
                "evidence_ids": ["M02"],
            }]
            return valid[:start] + json.dumps(contract, ensure_ascii=False) + valid[end:]
        if correction_failure == "invalid_format":
            return "corrective response did not contain a report"
        error = RuntimeError("corrective summary request incomplete")
        error.code = "text_model_incomplete"
        raise error

    result = await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\n报告正文", [], 1, submit, tmp_path,
    )

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    attempts = manifest["summary"]["attempts"]
    assert summary_calls == 3
    expected_statuses = ["invalid_provenance", "failed_using_validated_candidate"]
    if correction_failure == "invalid_format":
        expected_statuses.insert(1, "invalid_format")
    assert [item["status"] for item in attempts] == expected_statuses
    failed_attempt = attempts[-1]
    if correction_failure == "transport":
        assert failed_attempt["error_code"] == "text_model_incomplete"
    else:
        assert "Markdown" in failed_attempt["error"]
    assert failed_attempt["fallback_response_file"] == "audit-main-raw.md"
    assert any("unknown evidence_id 'M02'" in error
               for error in failed_attempt["fallback_provenance_errors"])
    assert "| F-000001 | 待复核 |" in result
    assert "| R01 | 模块 | 检查项 | B | 待复核 |" in result
    assert "| R02 | 模块 | 检查项 | B | 不适用 | 不存在该类事项 |" in result
    assert manifest["summary"]["status"] == "needs_review"
    assert manifest["summary"]["completed_response_file"] == "audit-main-raw.md"


@pytest.mark.asyncio
async def test_duplicate_project_issue_id_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_builders(monkeypatch)
    index = '{"projects":[{"id":"6.1","title":"A","page_start":1,"page_end":1}],"no_projects_reason":""}'
    bad = _project("6.1", "F-001001", ("台账.xlsx",)).replace(
        "### F-001001 [A] 核查说明", "### F-001001 [A] 首项\n详情。\n### F-001001 [A] 重复项\n标题"
    )
    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return bad
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            return _fixture_group_plan(prompt)
        if prompt.startswith("SUMMARY"):
            from audit_summary_test_support import add_summary_contract
            from _rules import load_rules
            return add_summary_contract(_pending_summary(), prompt, load_rules())
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    await _ORIGINAL_EXECUTE_AUDIT(
        "## Page 1\nbody", [{"filename": "台账.xlsx", "content": "x"}],
        1, submit, tmp_path
    )
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["failure_kind"] == "invalid_return"
    assert all(item["status"] == "received" for item in manifest["requests"]
               if item["stage"].startswith("project-review:"))
    assert manifest["unavailable_project_scopes"][0]["page_ranges"] == [[1, 1]]
    assert (tmp_path / "audit.md").exists()


@pytest.mark.asyncio
async def test_missing_page_marker_is_a_technical_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_builders(monkeypatch)
    async def submit(prompt: str) -> str:
        return '{"projects":[{"id":"6.1","title":"A","page_start":2,"page_end":2}],"no_projects_reason":""}'

    with pytest.raises(ValueError, match="page"):
        await audit_workflow.execute_audit(
            "## Page 1\nonly page one", [], 1, submit, tmp_path
        )
    assert not (tmp_path / "audit.md").exists()
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    assert coverage["pages"][0]["submitted_to_project"] == []
    assert coverage["pages"][0]["submitted_to_cross"] is False
    assert coverage["index"]["status"] == "failed"


@pytest.mark.asyncio
async def test_cancellation_is_recorded_and_propagated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_builders(monkeypatch)

    async def submit(prompt: str) -> str:
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await audit_workflow.execute_audit("## Page 1\nbody", [], 1, submit, tmp_path)
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "cancelled"
    assert manifest["requests"][0]["status"] == "cancelled"
    assert not (tmp_path / "audit.md").exists()


@pytest.mark.asyncio
async def test_user_cancellation_drains_all_project_tasks_and_persists_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    projects = [
        {"id": "P1", "title": "A", "page_start": 1, "page_end": 1},
        {"id": "P2", "title": "B", "page_start": 2, "page_end": 2},
    ]
    started = {project["id"]: asyncio.Event() for project in projects}
    drained = {project["id"]: asyncio.Event() for project in projects}

    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return json.dumps({"projects": projects, "no_projects_reason": ""})
        for project_index, project_id in enumerate(started, 1):
            if prompt.startswith(f"PROJECT {project_index} {project_id}"):
                started[project_id].set()
                try:
                    await asyncio.Event().wait()
                finally:
                    drained[project_id].set()
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    task = asyncio.create_task(audit_workflow.execute_audit(
        "## Page 1\nA\n## Page 2\nB", [], 2, submit, tmp_path,
    ))
    await asyncio.gather(*(event.wait() for event in started.values()))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert all(event.is_set() for event in drained.values())
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert [project["status"] for project in manifest["projects"]] == ["cancelled", "cancelled"]
    assert [scope["status"] for scope in manifest["unavailable_project_scopes"]] == [
        "cancelled", "cancelled",
    ]
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    assert [page["project_requests"][0]["status"] for page in coverage["pages"]] == [
        "cancelled", "cancelled",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_failure", ("incomplete", "empty"))
async def test_text_model_incomplete_request_retries_same_prompt_once_then_saves_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_failure: str,
) -> None:
    _install_builders(monkeypatch)
    index, project, summary = _request_fixture()
    prompts: list[str] = []
    project_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal project_calls
        prompts.append(prompt)
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            project_calls += 1
            if project_calls == 1:
                if first_failure == "empty":
                    return ""
                raise _CodedSubmitError("text_model_incomplete")
            return project
        if _is_cross_review_prompt(prompt):
            return _cross_review_fixture(prompt)
        assert prompt.startswith("SUMMARY")
        return summary

    result = await audit_workflow.execute_audit(
        "## Page 1\nreport", [{"filename": "设备台账.xlsx", "kind": "ledger", "content": "source"}],
        1, submit, tmp_path,
    )

    assert result.startswith("> 报告已生成，部分结果待复核：模型未提供部分候选处置结论")
    project_requests = [item for item in json.loads(
        (tmp_path / "workflow.json").read_text(encoding="utf-8")
    )["requests"] if item["stage"] == "project-review:6.1"]
    assert [item["attempt"] for item in project_requests] == [1, 2]
    assert [item["status"] for item in project_requests] == ["failed", "received"]
    assert project_requests[0]["prompt_sha256"] == project_requests[1]["prompt_sha256"]
    assert project_requests[0]["error_code"] == (
        "text_model_empty" if first_failure == "empty" else "text_model_incomplete"
    )
    assert "response_sha256" in project_requests[0] if first_failure == "empty" else "response_sha256" not in project_requests[0]
    project_prompt = next(prompt for prompt in prompts if prompt.startswith("PROJECT"))
    from _rules import load_rules
    fixture_response = _fixture_contract_response(
        project, project_prompt, load_rules(), [{"filename": "设备台账.xlsx", "kind": "ledger", "content": "source"}],
    )
    assert project_requests[1]["response_sha256"] == hashlib.sha256(fixture_response.encode("utf-8")).hexdigest()
    project_prompts = [prompt for prompt in prompts if prompt.startswith("PROJECT")]
    assert len(project_prompts) == 2 and project_prompts[0] == project_prompts[1]
    assert (tmp_path / "projects" / "001-raw.md").read_text(encoding="utf-8") == fixture_response


@pytest.mark.asyncio
async def test_actual_technical_validation_reason_reaches_manifest_and_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules

    ruleset = load_rules()
    index, project, _ = _request_fixture()
    invalid = project.replace("### 数值核查", "### 未完成的正文")

    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return invalid
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            return _fixture_group_plan(prompt)
        if prompt.startswith("SUMMARY"):
            from audit_summary_test_support import add_summary_contract
            return add_summary_contract(_pending_summary(), prompt, ruleset)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    await _ORIGINAL_EXECUTE_AUDIT("## Page 1\nreport", [], 1, submit, tmp_path, ruleset=ruleset)
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["error"] == "Project response is missing section 数值核查"
    assert manifest["projects"][0]["failure_kind"] == "invalid_return"
    assert all(attempt["error"] == manifest["projects"][0]["error"]
               for attempt in manifest["projects"][0]["attempts"])
    assert (tmp_path / "audit.md").exists()


@pytest.mark.asyncio
async def test_two_incomplete_model_requests_fail_without_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    index, _, _ = _request_fixture()
    project_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal project_calls
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            project_calls += 1
            raise _CodedSubmitError("text_model_incomplete")
        if prompt.startswith("SUMMARY"):
            return _pending_summary()
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            return _fixture_group_plan(prompt)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    await audit_workflow.execute_audit("## Page 1\nreport", [], 1, submit, tmp_path)

    assert project_calls == 2
    assert (tmp_path / "audit.md").exists()
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["failure_kind"] == "execution_error"
    assert manifest["unavailable_project_scopes"][0]["page_ranges"] == [[1, 1]]
    assert manifest["unavailable_project_scopes"][0]["reason"] == "模型响应未完成，未能完成本项目审核"
    assert manifest["summary"]["status"] == "complete"
    project_requests = [item for item in manifest["requests"] if item["stage"] == "project-review:6.1"]
    assert len(project_requests) == 2
    assert [item["status"] for item in project_requests] == ["failed", "failed"]
    assert [item["error_code"] for item in project_requests] == [
        "text_model_incomplete", "text_model_incomplete",
    ]


@pytest.mark.asyncio
async def test_all_failed_projects_keep_scopes_and_continue_to_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    projects = [
        {"id": "P1", "title": "A", "page_start": 1, "page_end": 1},
        {"id": "P2", "title": "B", "page_start": 2, "page_end": 2},
    ]
    summary_called = False

    async def submit(prompt: str) -> str:
        nonlocal summary_called
        if prompt.startswith("INDEX"):
            return json.dumps({"projects": projects, "no_projects_reason": ""})
        if prompt.startswith("PROJECT"):
            raise _CodedSubmitError("text_model_incomplete")
        if prompt.startswith("SUMMARY"):
            summary_called = True
            return _pending_summary()
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    report = await audit_workflow.execute_audit(
        "## Page 1\nA\n## Page 2\nB", [], 2, submit, tmp_path,
    )

    assert summary_called
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert [project["status"] for project in manifest["projects"]] == ["failed", "failed"]
    assert [scope["project_id"] for scope in manifest["unavailable_project_scopes"]] == ["P1", "P2"]
    assert all(scope["error_code"] == "text_model_incomplete"
               and scope["scope_id"] == f"project:{scope['project_id']}"
               for scope in manifest["unavailable_project_scopes"])
    assert "模型响应未完成" in report
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    assert [page["project_requests"][0]["status"] for page in coverage["pages"]] == [
        "failed", "failed",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "provider", "empty", "invalid_then_timeout"])
async def test_cross_planner_send_failure_keeps_project_and_runs_pending_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules

    ruleset = load_rules()
    index, project, _ = _request_fixture()
    summary_called = False
    planner_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal summary_called, planner_calls
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return _fixture_contract_response(project, prompt, ruleset, [])
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            planner_calls += 1
            if failure == "invalid_then_timeout" and planner_calls == 1:
                return "{}"
            if failure == "invalid_then_timeout":
                raise TimeoutError("transport detail")
            if failure == "timeout":
                raise TimeoutError("transport detail")
            if failure == "provider":
                error = RuntimeError("fake_secret provider detail")
                error.code = "provider_rate_limited"
                error.status_code = 429
                raise error
            return ""
        if prompt.startswith("SUMMARY"):
            summary_called = True
            from audit_summary_test_support import add_summary_contract
            return add_summary_contract(_pending_summary(), prompt, ruleset)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    report = await _ORIGINAL_EXECUTE_AUDIT("## Page 1\nreport", [], 1, submit, tmp_path,
                                           ruleset=ruleset)

    assert summary_called
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["status"] == "complete"
    completed_project = manifest["projects"][0]["completed_response_file"]
    assert (tmp_path / completed_project).exists()
    assert (tmp_path / "stage-evidence/project-review-6.1.json").exists()
    assert manifest["cross_group_plan"]["status"] == "failed"
    attempts = manifest["cross_group_plan"]["attempts"]
    if failure == "invalid_then_timeout":
        assert [attempt["status"] for attempt in attempts] == ["invalid_format", "failed"]
        assert attempts[0]["errors"]
    else:
        assert attempts[0]["status"] == "failed"
    expected_error_type = "RuntimeError" if failure in {"empty", "provider"} else "TimeoutError"
    assert attempts[-1]["error_type"] == expected_error_type
    if failure == "provider":
        assert "code=provider_rate_limited" in attempts[-1]["error"]
        assert "http_status=429" in attempts[-1]["error"]
        assert "fake_secret" not in attempts[-1]["error"]
    assert manifest["cross_review"]["status"] == "needs_review"
    assert all(row["result"] == "待复核"
               for row in manifest["cross_review"]["rule_responses"].values())
    assert manifest["summary"]["status"] in {"complete", "needs_review"}
    assert "待复核" in report
    planner_requests = [request for request in manifest["requests"]
                        if request["stage"] == "cross-group-plan"]
    assert planner_requests and planner_requests[-1]["status"] == "failed"
    if failure == "invalid_then_timeout":
        assert planner_requests[0]["status"] == "received"
    else:
        assert all(request["status"] == "failed" for request in planner_requests)
    assert (tmp_path / "coverage.json").exists()


@pytest.mark.asyncio
async def test_cross_planner_cancellation_marks_attempt_cancelled_and_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    from _rules import load_rules

    ruleset = load_rules()
    index, project, _ = _request_fixture()

    async def submit(prompt: str) -> str:
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            return _fixture_contract_response(project, prompt, ruleset, [])
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            raise asyncio.CancelledError
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    with pytest.raises(asyncio.CancelledError):
        await _ORIGINAL_EXECUTE_AUDIT("## Page 1\nreport", [], 1, submit, tmp_path,
                                      ruleset=ruleset)

    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "cancelled"
    assert manifest["cross_group_plan"]["status"] == "cancelled"
    assert manifest["cross_group_plan"]["attempts"][0]["status"] == "cancelled"
    planner_request = next(request for request in manifest["requests"]
                           if request["stage"] == "cross-group-plan")
    assert planner_request["status"] == "cancelled"


@pytest.mark.asyncio
async def test_nonretryable_submit_error_fails_without_second_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_builders(monkeypatch)
    index, _, _ = _request_fixture()
    project_calls = 0

    async def submit(prompt: str) -> str:
        nonlocal project_calls
        if prompt.startswith("INDEX"):
            return index
        if prompt.startswith("PROJECT"):
            project_calls += 1
            raise ValueError("unsupported request parameter")
        if prompt.startswith("SUMMARY"):
            return _pending_summary()
        if prompt.startswith("# 本次任务：跨项目分组规划"):
            return _fixture_group_plan(prompt)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    await audit_workflow.execute_audit("## Page 1\nreport", [], 1, submit, tmp_path)

    assert project_calls == 1
    assert (tmp_path / "audit.md").exists()
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    project_requests = [item for item in manifest["requests"] if item["stage"] == "project-review:6.1"]
    assert len(project_requests) == 1
    assert project_requests[0]["status"] == "failed"
    assert project_requests[0]["error_type"] == "ValueError"
    assert "error_code" not in project_requests[0]
    assert manifest["projects"][0]["failure_kind"] == "execution_error"


def test_markdown_accepts_prose_before_real_project_headings_without_losing_it() -> None:
    # The production Qwen response began with this ordinary introductory sentence.
    intro = (
        "我已完整阅读项目 6.2（第 37–46 页）源文本、前置汇总页（第 1–18 页）、"
        "三份上传资料（M01/M02/M03）及五组视觉核查原始记录，并逐值复核了全部 6 张数据表与 9 台设备台账。"
        "以下为该项目完整审核 Markdown。"
    )
    raw = intro + "\n\n" + _project("6.2", "F-001001", ())

    markdown = audit_workflow._markdown(raw, "Project 6.2")
    assert markdown == raw.strip()
    assert markdown.startswith(intro)
    assert audit_workflow._check_project(markdown, 1, []) == ["F-001001"]


def test_markdown_still_rejects_plain_text_without_a_real_heading() -> None:
    with pytest.raises(ValueError, match="must be Markdown"):
        audit_workflow._markdown("我已完成审核。没有Markdown标题。", "Project")


@pytest.mark.asyncio
async def test_project_failure_preserves_independent_sibling_project_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    sibling_started = asyncio.Event()
    sibling_completed = asyncio.Event()
    queued_started = asyncio.Event()
    summary_called = False
    projects = [
        {"id": "6.1", "title": "A", "page_start": 2, "page_end": 2},
        {"id": "6.2", "title": "B", "page_start": 3, "page_end": 3},
        {"id": "6.3", "title": "C", "page_start": 4, "page_end": 4},
    ]
    monkeypatch.setattr(
        audit_workflow,
        "_load_builders",
        lambda: (
            lambda report, count, **kwargs: "INDEX",
            lambda project, *args, **kwargs: f"PROJECT {project['id']}",
            lambda *args, **kwargs: "SUMMARY",
        ),
    )

    async def submit(prompt: str) -> str:
        nonlocal summary_called
        if prompt == "INDEX":
            return json.dumps({"projects": projects, "no_projects_reason": ""})
        if prompt == "PROJECT 6.1":
            await asyncio.sleep(0.03)
            raise RuntimeError("simulated model output-token-limit failure")
        if prompt == "PROJECT 6.2":
            sibling_started.set()
            await asyncio.sleep(0.07)
            sibling_completed.set()
            return _project("6.2", "F-002001", ())
        if prompt == "PROJECT 6.3":
            queued_started.set()
            return _project("6.3", "F-003001", ())
        if prompt == "SUMMARY":
            summary_called = True
            return _pending_summary()
        raise AssertionError(f"unexpected prompt: {prompt}")

    pages = "\n\n".join(f"## Page {number}\npage {number}" for number in range(1, 5))
    result = await audit_workflow.execute_audit(pages, [], 4, submit, tmp_path)

    assert sibling_started.is_set()
    assert sibling_completed.is_set()
    assert queued_started.is_set()
    assert summary_called
    assert "### F-002001" in result
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    assert manifest["summary"]["status"] == "complete"
    assert [item["status"] for item in manifest["projects"]] == ["failed", "complete", "complete"]
    assert manifest["unavailable_project_scopes"][0]["project_id"] == "6.1"
    assert manifest["projects"][0]["error_type"] == "RuntimeError"
    assert manifest["unavailable_project_scopes"][0]["reason"] == "模型调用未完成，未返回具体原因"
    assert manifest["projects"][0]["internal_error"] == "simulated model output-token-limit failure"
    assert manifest["projects"][1]["status"] == "complete"
    assert manifest["projects"][1]["issue_ids"] == ["F-002001"]
    coverage = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    assert coverage["pages"][2]["submitted_to_project"] == ["6.2"]
    assert coverage["pages"][2]["project_requests"][0]["status"] == "received"

def test_unbounded_finding_ids_support_large_project_and_sequence_numbers(monkeypatch):
    from audit_workflow import _check_project, _check_global

    first = _project("6.1", "F-1000-001", ())
    repeated = "\n".join(
        f"### F-1000-{sequence:03d} [A] finding {sequence}（R10）\n详情。"
        for sequence in range(2, 1002)
    )
    markdown = first + "\n" + repeated
    identifiers = _check_project(markdown, 1000, [])
    assert len(identifiers) == 1001
    assert identifiers[0] == "F-1000-001"
    assert identifiers[-1] == "F-1000-1001"
    assert _check_project(_project("6.1", "F-001-001", ()), 1, []) == ["F-001-001"]
    assert identifiers[0] != "F-001-1000"

    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    global_report = "# Report\n## Global\n" + "\n".join(
        f"### F-000-{sequence:03d} [A] finding {sequence}（R01）\n详情。"
        for sequence in range(1, 1002)
    )
    normalized = _check_global(global_report, [])
    assert "### F-000-1001 [A]" in normalized


def test_legacy_six_digit_project_and_global_ids_remain_accepted(monkeypatch):
    from audit_workflow import _check_project, _check_global

    assert _check_project(_project("6.1", "F-001001", ()), 1, []) == ["F-001001"]
    monkeypatch.setattr("run_document_audit.validate_markdown", lambda text, **kwargs: text)
    assert _check_global("# Report\n## Global\n### F-000001 [A] one\n详情。", [])
    assert _check_global("# Report\n## Global\n### F-0-1 [A] one\n详情。", [])


def test_global_coverage_accepts_and_preserves_qualified_model_results() -> None:
    markdown = (
        "# 审核报告\n**总评：需补充材料**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        "| R07 | 标准 | 年代号 | B | 通过（仅年代号形式） | 未提供标准正文，不表示条款符合 |\n"
        "| R13 | 日期 | 日期链 | A | 通过（已读日期） | 生产日期为N/A，保留证据限制 |\n"
    )
    normalized = audit_workflow._check_global(markdown, ["R07", "R13"])
    assert "报告未完成" not in normalized
    assert "**总评：需补充材料**" in normalized
    assert "| R07 | 标准 | 年代号 | B | 通过（仅年代号形式） | 未提供标准正文，不表示条款符合 |" in normalized
    assert "| R13 | 日期 | 日期链 | A | 通过（已读日期） | 生产日期为N/A，保留证据限制 |" in normalized


def test_global_repeated_project_detail_is_preserved_as_reference_without_id_collision():
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "### F-001-001 [B] 已有项目问题\n- **原文上下文**：逐字证据。\n"
        "### F-000-001 [C] 全局新问题\n- **原文上下文**：其他证据。\n"
    )
    normalized = audit_workflow._check_global(markdown, [], project_finding_ids={"F-001-001"})
    assert "**分项问题复核：F-001-001 [B] 已有项目问题**" in normalized
    assert "- **原文上下文**：逐字证据。" in normalized
    assert "### F-000-001 [C] 全局新问题" in normalized


def test_global_final_table_marks_missing_project_candidate_pending_without_blocking():
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-001-001 | 成立 | B | 已确认 |\n"
    )
    normalized = audit_workflow._check_global(markdown, [], project_finding_ids={"F-001-001", "F-001-002"})
    assert "| F-001-001 | 成立 | B | 已确认 |" in normalized
    assert "| F-001-002 | 待复核 | — | 模型未给出明确处置；保留待复核，不推断成立或撤回。 |" in normalized
    assert "报告已生成，部分结果待复核：模型未提供部分候选处置结论" in normalized
    assert "F-001-002" in normalized


def test_global_final_detail_wins_over_same_id_project_archival_detail(monkeypatch):
    monkeypatch.setattr(
        "run_document_audit.normalize_publishable_report",
        lambda markdown, **_kwargs: markdown,
        raising=False,
    )
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "### F-000-004 [B] 全局最终问题（R17）\n"
        "- **页码**：2\n- **原文上下文**：全局修订后的证据，含新坐标。\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-004 | 成立 | B | 全局最终复核确认 |\n"
    )

    normalized = audit_workflow._check_global(markdown, [], project_finding_ids={"F-000-004"})

    assert "### F-000-004 [B] 全局最终问题（R17）" in normalized
    assert "**分项问题复核：F-000-004" not in normalized
    assert "- **页码**：2" in normalized
    assert "全局修订后的证据，含新坐标" in normalized


def test_project_only_detail_remains_archival_fallback():
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-001 | 成立 | B | 只确认全局新问题 |\n"
        "### F-000-001 [B] 全局新问题（R01）\n- **页码**：1\n\n"
        "### F-000-004 [B] 项目候选问题（R17）\n"
        "- **页码**：9\n- **原文上下文**：项目级兜底证据。\n"
    )

    normalized = audit_workflow._check_global(markdown, [], project_finding_ids={"F-000-004"})

    assert "**分项问题复核：F-000-004 [B] 项目候选问题（R17）**" in normalized
    assert "项目级兜底证据" in normalized


def test_legacy_archival_marker_is_promoted_when_final_detail_is_valid(monkeypatch):
    monkeypatch.setattr(
        "run_document_audit.normalize_publishable_report",
        lambda markdown, **_kwargs: markdown,
        raising=False,
    )
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "**分项问题复核：F-000-004 [B] 全局最终问题（R17）**\n"
        "- **页码**：2\n- **原文上下文**：保留的最终证据。\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-004 | 成立 | B | 全局最终复核确认 |\n"
    )

    normalized = audit_workflow._check_global(markdown, [], project_finding_ids={"F-000-004"})

    assert "### F-000-004 [B] 全局最终问题（R17）" in normalized
    assert "**分项问题复核：F-000-004" not in normalized


def test_combined_report_canonicalizes_same_id_main_and_appendix_details():
    combined = (
        "# 审核报告\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-004 | 成立 | B | 全局确认 |\n\n"
        "### F-000-004 [B] 全局最终问题（R17）\n- **页码**：2\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-000-004 [B] 项目原始问题（R17）\n- **页码**：9\n"
    )

    result = audit_workflow.canonicalize_combined_report(combined)

    assert result.count("### F-000-004") == 1
    assert "### F-000-004 [B] 全局最终问题（R17）" in result
    assert "**分项问题复核：F-000-004 [B] 项目原始问题（R17）**" in result


def test_combined_report_keeps_appendix_fallback_without_main_detail():
    combined = (
        "# 审核报告\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-004 | 成立 | B | 全局确认 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-000-004 [B] 项目原始问题（R17）\n- **页码**：9\n"
    )

    result = audit_workflow.canonicalize_combined_report(combined)

    assert "### F-000-004 [B] 项目原始问题（R17）" in result


def test_combined_report_keeps_substantive_pending_duplicate_row():
    combined = (
        "# 审核报告\n\n"
        "| FID | 规则号 | 复核结果 | 最终等级 | 页码 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-R19-0001 | R19 | 成立 | B | 第6页 | 已确认 |\n"
        "| F-R19-0001 | R19 | 待复核 | — | 第6页 | 模型未给出明确处置；但页码和证据仍需人工复核。 |\n"
    )

    result = audit_workflow.canonicalize_combined_report(combined)

    assert "模型未给出明确处置；但页码和证据仍需人工复核。" in result


def test_combined_report_keeps_appendix_heading_on_its_own_line_after_cleanup():
    combined = (
        "# 审核报告\n\n"
        "| FID | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R19-0001 | R19 | 成立 | B | 已确认 |\n"
        "| F-R19-0001 |  | 待复核 | — | 模型未给出明确处置；保留待复核，不推断成立或撤回。 |\n"
        "\n主报告结束。\n"
        "# 附录：分项目审核原文\n\n"
        "### F-R19-0001 [B] 项目原始问题（R19）\n- **页码**：9\n"
    )

    result = audit_workflow.canonicalize_combined_report(combined)

    assert "主报告结束。\n# 附录：分项目审核原文\n" in result
    assert "主报告结束。# 附录" not in result


def test_combined_report_promotes_legacy_main_marker_before_demoting_appendix():
    combined = (
        "# 审核报告\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-004 | 成立 | B | 全局确认 |\n\n"
        "**分项问题复核：F-000-004 [B] 全局最终问题（R17）**\n- **页码**：2\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-000-004 [B] 项目原始问题（R17）\n- **页码**：9\n"
    )

    result = audit_workflow.canonicalize_combined_report(combined)

    assert "### F-000-004 [B] 全局最终问题（R17）" in result
    assert result.count("### F-000-004") == 1


def test_canonicalize_after_explicit_candidate_mapping_keeps_one_final_finding():
    from finding_ids import normalize_published_finding_ids

    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-000-002 | R19 | 成立 | B | 同一设备校准有效期不一致 |\n\n"
        "| 序号/FID | 复核结果 | 等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- |\n"
        "| F-000-002 | 成立 | B | 全局最终确认 |\n\n"
        "### F-000-002 [B] 全局最终问题（R19）\n- **页码**：6\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-001-001 [B] 项目原始问题（R19）\n- **页码**：9\n"
    )
    normalized, warnings = normalize_published_finding_ids(combined)
    assert not warnings
    result = audit_workflow.canonicalize_combined_report(normalized)
    assert result.count("### F-R19-0001") == 1
    assert "### F-R19-0001 [B] 全局最终问题（R19）" in result
    assert "**分项问题复核：F-R19-0001 [B] 项目原始问题（R19）**" in result


def test_explicit_merge_keeps_target_appendix_detail_and_summary_pending_disposition():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | R17 | 待复核 | — | summary保留的原生分页待确认原因 |\n"
        "| F-002-001 | F-001-001 | R17 | 合并至F-001-001（待复核） | — | 同一目录页码候选 |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 待复核 | — | summary保留的原生分页待确认原因 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "## 项目原文\n\n"
        "### F-001-001 [B] 目标候选的原项目判断（R17）\n- **页码**：2\n- 项目原文曾判定成立。\n\n"
        "## 跨项目原文\n\n"
        "### F-002-001 [B] 显式合并的跨项目候选（R17）\n- **页码**：10\n- 跨项目候选的历史内容。\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    active = [match.group(1) for match in audit_workflow.FINDING.finditer(result)]
    assert active == ["F-R17-0001"]
    assert "| F-R17-0001 | R17 | 待复核 | — | summary保留的原生分页待确认原因 |" in result
    assert "### F-R17-0001 [B] 目标候选的原项目判断（R17）" in result
    assert "**分项问题复核：F-002-001 [B] 显式合并的跨项目候选（R17）**" in result


def test_explicit_alias_mapping_keeps_target_detail_without_target_self_row():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-002-001 | F-001-001 | R17 | 合并至F-001-001（待复核） | — | 显式关联同一事实 |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 待复核 | — | 保留summary的分页不确定理由 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-001-001 [B] 映射目标的正文详情（R17）\n- **页码**：2\n\n"
        "## 独立跨项目审核原文\n\n"
        "### F-002-001 [B] 映射来源的重复详情（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    active = [match.group(1) for match in audit_workflow.FINDING.finditer(result)]
    assert active == ["F-R17-0001"]
    assert "### F-R17-0001 [B] 映射目标的正文详情（R17）" in result
    assert "**分项问题复核：F-002-001 [B] 映射来源的重复详情（R17）**" in result
    assert "| F-R17-0001 | R17 | 待复核 | — | 保留summary的分页不确定理由 |" in result


def test_explicit_multi_source_merge_without_target_detail_keeps_sources_archival():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-002-001 | F-001-001 | R17 | 待复核 | — | 主处置 |\n"
        "| F-003-001 | F-001-001 | R17 | 待复核 | — | 同一最终处置 |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 待复核 | — | 主处置 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-002-001 [B] 第一个来源详情（R17）\n- **页码**：2\n\n"
        "### F-003-001 [B] 第二个来源详情（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    active = [match.group(1) for match in audit_workflow.FINDING.finditer(result)]
    assert active == []
    assert "**分项问题复核：F-002-001 [B] 第一个来源详情（R17）**" in result
    assert "**分项问题复核：F-003-001 [B] 第二个来源详情（R17）**" in result


def test_explicit_rename_keeps_repeated_source_details_on_different_pages_active():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-002-001 | F-001-001 | R17 | 合并至F-001-001 | — | 显式改号 |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 待复核 | — | summary disposition |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-002-001 [B] First page detail（R17）\n- **页码**：2\n\n"
        "### F-002-001 [B] Second page detail（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    active = [match.group(1) for match in audit_workflow.FINDING.finditer(result)]
    assert active == ["F-R17-0001", "F-R17-0001"]
    assert "### F-R17-0001 [B] First page detail（R17）" in result
    assert "### F-R17-0001 [B] Second page detail（R17）" in result


def test_unmapped_same_rule_candidates_on_different_pages_remain_separate():
    combined = (
        "# 审核报告\n\n"
        "| FID | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 成立 | B | first page issue |\n"
        "| F-002-001 | R17 | 成立 | B | separate page issue |\n\n"
        "### F-001-001 [B] First page issue（R17）\n- **页码**：2\n\n"
        "### F-002-001 [B] Separate page issue（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    assert [match.group(1) for match in audit_workflow.FINDING.finditer(result)] == [
        "F-001-001", "F-002-001",
    ]


def test_self_mapping_does_not_hide_duplicate_same_fid_details_on_different_pages():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | R17 | 成立 | B | final finding |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 成立 | B | final finding |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-001-001 [B] First distinct page problem（R17）\n- **页码**：2\n\n"
        "### F-001-001 [B] Second distinct page problem（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    assert [match.group(1) for match in audit_workflow.FINDING.finditer(result)] == [
        "F-R17-0001", "F-R17-0001",
    ]
    assert "**分项问题复核：F-R17-0001" not in result


def test_explicit_merge_prefers_main_detail_over_all_appendix_details():
    combined = (
        "# 审核报告\n\n"
        "| 原候选编号 | 最终问题编号 | 规则号 | 处置 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | R17 | 成立 | B | summary disposition |\n"
        "| F-002-001 | F-001-001 | R17 | 合并至F-001-001 | B | same issue |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R17 | 成立 | B | summary disposition |\n\n"
        "### F-001-001 [B] Summary final detail（R17）\n- **页码**：10\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-001-001 [B] Target appendix detail（R17）\n- **页码**：2\n\n"
        "### F-002-001 [B] Mapped source detail（R17）\n- **页码**：10\n"
    )

    result = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)

    assert [match.group(1) for match in audit_workflow.FINDING.finditer(result)] == ["F-R17-0001"]
    assert "### F-R17-0001 [B] Summary final detail（R17）" in result
    assert "**分项问题复核：F-R17-0001 [B] Target appendix detail（R17）**" in result
    assert "**分项问题复核：F-002-001 [B] Mapped source detail（R17）**" in result


def test_global_new_table_finding_requires_its_detail_for_evidence_capture():
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "| FID | 复核结果 | 最终等级 | 理由/依据 |\n|---|---|---|---|\n"
        "| F-000-001 | 成立 | B | 新问题，但未提供详情和原文 |\n"
    )
    with pytest.raises(ValueError, match="without detailed evidence.*F-000-001"):
        audit_workflow._check_global(markdown, [], project_finding_ids=set())


def test_format_retry_uses_external_template_and_preserves_opaque_source(tmp_path, monkeypatch):
    import audit_project_prompts
    (tmp_path / "format-retry.md").write_text("{{STAGE}}|{{ERROR}}|{{RAW}}|{{TAG}}\n", encoding="utf-8")
    monkeypatch.setattr(audit_project_prompts, "PROMPT_TEMPLATE_DIR", tmp_path)
    assert audit_workflow._format_retry_prompt("BASE", "{{RAW}}", "source${x}{y}", "summary") == (
        "BASE\n\nsummary|{{RAW}}|source${x}{y}|SUMMARY"
    )


@pytest.mark.parametrize("reason", ["证据不足", "待人工复核", "无法判断", "资料不足"])
def test_generic_review_reason_exposes_missing_specificity_without_guessing(reason: str):
    normalized = audit_workflow._ensure_specific_review_reason(reason)
    assert "模型未说明具体原因，尚不能确定缺少哪项证据" in normalized


@pytest.mark.parametrize("reason", [
    "M02 设备台账未提供，无法核对设备字段。",
    "第9页照片设备面板区域文字不可读。",
    "第4页未给出该项目的适用温度条件。",
    "M03 已选择但读取失败：解析正文为空。",
])
def test_specific_review_reason_is_preserved(reason: str):
    assert audit_workflow._ensure_specific_review_reason(reason) == reason


def test_review_reason_normalization_targets_pending_details_only():
    source = (
        "### F-001-001 [A] confirmed\n"
        "- **判定依据**：证据不足\n"
        "### F-001-002 [B] 待复核\n"
        "- **复核状态**：待复核\n"
        "- **判定依据**：证据不足\n"
        "```text\n- **判定依据**：证据不足\n```\n"
    )
    normalized = audit_workflow.normalize_review_reasons(source)
    assert normalized.count("模型未说明具体原因，尚不能确定缺少哪项证据") == 1
    assert "### F-001-001 [A] confirmed\n- **判定依据**：证据不足" in normalized


def test_review_reason_normalization_stops_at_next_top_level_section():
    source = (
        "### F-R01-0001 待复核\n"
        "- **审核状态**：待复核\n"
        "- **判定依据**：证据不足\n"
        "## 其他资料原文\n"
        "- **说明**：证据不足\n"
    )
    normalized = audit_workflow.normalize_review_reasons(source)
    assert normalized.count("模型未说明具体原因，尚不能确定缺少哪项证据") == 1
    assert "## 其他资料原文\n- **说明**：证据不足" in normalized


def test_review_reason_status_inside_code_fence_does_not_mark_finding_pending():
    source = (
        "### F-R01-0001 已成立\n"
        "```markdown\n"
        "- **审核状态**：待复核\n"
        "- **判定依据**：证据不足\n"
        "```\n"
    )
    normalized = audit_workflow.normalize_review_reasons(source)
    assert "模型未说明具体原因，尚不能确定缺少哪项证据" not in normalized
    assert "- **判定依据**：证据不足" in normalized


def test_review_coverage_normalization_preserves_specific_and_pass_rows():
    source = (
        "| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        "| R01 | 待复核 | 证据不足 |\n"
        "| R02 | 待复核 | 第2页字段不可读 |\n"
        "| R03 | 通过 | 证据不足 |\n"
    )
    normalized = normalize_review_coverage_reasons(source)
    assert normalized.count("模型未说明具体原因，尚不能确定缺少哪项证据") == 1
    assert "| R02 | 待复核 | 第2页字段不可读 |" in normalized
    assert "| R03 | 通过 | 证据不足 |" in normalized


def test_publishable_report_normalizes_coverage_after_heading_and_blank_lines():
    """The real publish path must rewrite the extracted coverage, not only a table slice."""
    from types import SimpleNamespace

    ruleset = SimpleNamespace(rules={"R01": {"module": "模块", "name": "检查项", "severity": "A", "requires": []}})
    source = (
        "# 审核报告\n\n"
        "**总评：通过**\n\n"
        "## 检查覆盖表\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 模块 | 检查项 | A | 待复核 | 证据不足 |\n\n"
        "## 复核结果\n\n"
        "### F-001 [A] 待复核\n"
        "- **复核状态**：待复核\n"
        "- **判定依据**：证据不足\n"
    )
    normalized = normalize_publishable_report(source, ["R01"], ruleset=ruleset)

    fallback = "模型未说明具体原因，尚不能确定缺少哪项证据"
    assert normalized.count(fallback) == 2
    assert "| R01 | 模块 | 检查项 | A | 待复核 | 证据不足；" in normalized
    assert "- **判定依据**：证据不足；" in normalized
    assert normalize_publishable_report(normalized, ["R01"], ruleset=ruleset) == normalized
