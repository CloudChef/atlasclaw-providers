# -*- coding: utf-8 -*-
"""Explicit library classification and role-selected rule execution regressions."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True

from test_library_acl_api import Request, _context, _create
import handlers
import standards_service
from errors import ProviderError

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))


async def _rule(context, ident, text, roles):
    record = await _create(context, ident, "审核规则.md")
    path = Path(record["file_path"])
    path.write_text(text, encoding="utf-8")
    await standards_service.update_standard(context.host, ident, material_type="audit_rules",
                                     sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    await standards_service.batch_update(context, [ident], action="access", role_ids=[
        {"id": role, "scope": "tenant-a", "add": True} for role in roles])


@pytest.mark.asyncio
async def test_legacy_filename_never_grants_rule_category(tmp_path):
    admin = _context(tmp_path, admin=True)
    record = await _create(admin, "a", "AI报告审核规则_final.xlsx")
    assert record["material_type"] == "reference"


@pytest.mark.asyncio
async def test_manager_can_update_category_but_normal_user_cannot(tmp_path):
    admin = _context(tmp_path, admin=True)
    await _create(admin, "a")
    request = Request(payload={"ids": ["a"], "material_type": "audit_rules"})
    with pytest.raises(ProviderError) as error:
        await handlers.batch_standard_metadata(request, _context(tmp_path, roles=("reader",)))
    assert error.value.status_code == 403
    result = await handlers.batch_standard_metadata(request, admin)
    assert result["succeeded"] == 1
    assert (await standards_service.get_standard(admin.host, "a"))["material_type"] == "audit_rules"


@pytest.mark.asyncio
async def test_worksheet_update_preserves_category_tags_and_acl(tmp_path, monkeypatch):
    admin = _context(tmp_path, admin=True)
    await _create(admin, "a")
    tag = await handlers.create_tag(Request(payload={"name": "kept-tag"}), admin)
    await standards_service.batch_update(admin, ["a"], action="tags", tag_ids=([tag["id"]], []))
    await standards_service.batch_update(admin, ["a"], action="access",
                                    role_ids=[{"id": "reviewer", "scope": "tenant-a", "add": True}])
    await standards_service.update_standard(admin.host, "a", material_type="audit_rules")
    monkeypatch.setattr(handlers, "_schedule_prepare", lambda *_args: None)
    admin.path_params = {"standard_id": "a"}
    result = await handlers.update_standard(Request(payload={"rule_sheets": ["Sheet1"]}), admin)
    record = await standards_service.get_standard(admin.host, "a")
    assert result["rule_sheets"] == ["Sheet1"]
    assert record["material_type"] == "audit_rules"
    assert record["rule_sheets"] == ["Sheet1"]
    listed = (await standards_service.list_standards(admin.host, context=admin))[0]
    assert listed["tag_ids"] == [tag["id"]]
    assert listed["role_ids"] == ["reviewer"]


@pytest.mark.asyncio
async def test_invalid_category_does_not_change_document(tmp_path):
    admin = _context(tmp_path, admin=True)
    await _create(admin, "a")
    with pytest.raises(ProviderError):
        await handlers.batch_standard_metadata(Request(payload={"ids": ["a"], "material_type": "admin"}), admin)
    assert (await standards_service.get_standard(admin.host, "a"))["material_type"] == "reference"


@pytest.mark.asyncio
async def test_selected_rules_respect_role_and_never_add_builtin(tmp_path):
    from _rules import load_rules
    admin = _context(tmp_path, admin=True)
    await _rule(admin, "a", "1. 检查环境温度记录一致。", ["role-a"])
    await _rule(admin, "b", "1. 检查电压记录一致。", ["role-b"])
    user = _context(tmp_path, roles=("role-a",))
    result = await standards_service.snapshot_audit_library(user.host, tmp_path / "run-a", standard_ids=["a"], access_context=user)
    rules = load_rules(result["rules_dir"])
    assert len(rules.rules) == 1
    body = json.dumps(list(rules.rules.values()), ensure_ascii=False)
    assert "环境温度" in body and "电压" not in body
    assert next(iter(rules.rules.values()))["source_document_id"] == "a"
    with pytest.raises(ValueError, match="unavailable"):
        await standards_service.snapshot_audit_library(user.host, tmp_path / "denied", standard_ids=["b"], access_context=user)


@pytest.mark.asyncio
async def test_no_selected_rules_cannot_fall_back_to_builtin(tmp_path):
    admin = _context(tmp_path, admin=True)
    with pytest.raises(ValueError, match="audit rule"):
        await standards_service.snapshot_audit_library(admin.host, tmp_path / "empty", standard_ids=[], access_context=admin)


@pytest.mark.asyncio
async def test_retry_rejects_revoked_rule_category_and_implicit_builtin_snapshot(tmp_path):
    admin = _context(tmp_path, admin=True)
    await _rule(admin, "a", "1. 检查记录。", ["role-a"])
    user = _context(tmp_path, roles=("role-a",))
    result = await standards_service.snapshot_audit_library(user.host, tmp_path / "run", standard_ids=["a"], access_context=user)
    await standards_service.validate_frozen_rule_access(user, result["manifest"])
    await standards_service.update_standard(admin.host, "a", material_type="reference")
    with pytest.raises(ProviderError):
        await standards_service.validate_frozen_rule_access(user, result["manifest"])
    with pytest.raises(ProviderError):
        await standards_service.validate_frozen_rule_access(admin, {"rules": {"rule_ids": ["R01"]}})


def test_dynamic_r32_has_no_builtin_photo_semantics():
    from audit_delivery import _requires_comparison
    assert not _requires_comparison("**规则号**：R32", "F-R32-0001", selected_rules=True)
    assert _requires_comparison("**规则号**：R32", "F-R32-0001", selected_rules=False)
    assert _requires_comparison("**需要对照截图**：是", "F-R01-0001", selected_rules=True)


@pytest.mark.asyncio
async def test_multiple_roles_use_union_without_duplicate_rules(tmp_path):
    from _rules import load_rules
    admin = _context(tmp_path, admin=True)
    await _rule(admin, "a", "1. 样品名称一致。", ["role-a", "role-b"])
    await _rule(admin, "b", "1. 温度记录一致。", ["role-b"])
    user_b = _context(tmp_path, roles=("role-b",))
    selected = await standards_service.snapshot_audit_library(
        user_b.host, tmp_path / "b-run", standard_ids=["b"], access_context=user_b)
    only_b = load_rules(selected["rules_dir"])
    assert {rule["source_document_id"] for rule in only_b.rules.values()} == {"b"}
    user_both = _context(tmp_path, roles=("role-a", "role-b"))
    with pytest.raises(ValueError, match="编号冲突"):
        await standards_service.snapshot_audit_library(
            user_both.host, tmp_path / "both-run", standard_ids=["a", "a", "b"], access_context=user_both)


def test_exact_duplicate_rules_merge_and_preserve_all_provenance(tmp_path):
    from selected_rules import build_selected_rule_pack
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    first.write_text("1. 样品名称一致。\n", encoding="utf-8")
    second.write_text("9. 样品名称一致。\n", encoding="utf-8")
    pack = build_selected_rule_pack([
        {"document_id": "a", "file_name": "first.md", "path": first},
        {"document_id": "b", "file_name": "second.md", "path": second},
    ])
    assert [rule["id"] for rule in pack["rules"]] == ["R01"]
    assert {item["source_document_id"] for item in pack["rules"][0]["source_aliases"]} == {"a", "b"}


def test_sparse_original_numeric_ids_are_not_reenumerated(tmp_path):
    from selected_rules import build_selected_rule_pack
    source = tmp_path / "subset.md"
    source.write_text("5. 第一项。\n26. 第二项。\n42. 第三项。\n", encoding="utf-8")
    pack = build_selected_rule_pack([{"document_id": "subset", "file_name": source.name, "path": source}])
    assert [rule["id"] for rule in pack["rules"]] == ["R05", "R26", "R42"]


@pytest.mark.asyncio
async def test_role_snapshot_drives_real_prompt_builders_and_full_workflow(tmp_path):
    import audit_workflow
    from _rules import load_rules
    admin = _context(tmp_path, admin=True)
    await _rule(admin, "selected", "1. 唯一授权要求：样品名称一致。", ["reviewer"])
    await _rule(admin, "private", "1. PRIVATE-RULE-SENTINEL。", ["other-role"])
    user = _context(tmp_path, roles=("reviewer",))
    snapshot = await standards_service.snapshot_audit_library(
        user.host, tmp_path / "library", standard_ids=["selected"], access_context=user)
    responses = [
        json.dumps({"projects": [{"id": "1", "title": "样品", "page_start": 1, "page_end": 1}], "no_projects_reason": ""}),
        "## 项目 1 样品\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
        "| R01 | 通过 | 第1页样品名称一致 |\n### 规则核查\n按授权规范核查样品名称。\n### 项目问题\n无。",
            "## 独立跨项目核查\n### 跨项目覆盖\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
            "| R01 | 不适用 | 本次授权规则按项目核查，且报告没有未归属页面。|\n### 跨项目问题\n无。",
        "# 审核报告\n**总评：通过**\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 选中文档规则 | 样品名称 | C | 通过 | 第1页 |\n"
        "## 问题清单\n| 问题编号 | 复核结果 | 最终等级 | 理由/依据 |\n| --- | --- | --- | --- |\n",
    ]
    prompts = []
    response_index = 0
    async def submit(prompt):
        nonlocal response_index
        prompts.append(prompt)
        assert "唯一授权要求" in prompt
        assert "PRIVATE-RULE-SENTINEL" not in prompt
        assert '"id": "R46"' not in prompt
        if "# 本次任务：跨项目分组规划" in prompt:
            from test_audit_workflow import _fixture_group_plan
            return _fixture_group_plan(prompt)
        assert response_index < len(responses), "valid dynamic responses must not trigger structural retries"
        response = responses[response_index]
        response_index += 1
        is_project = "# 本次任务：一个项目的完整审核" in prompt
        is_cross = "# 本次任务：独立跨项目核查" in prompt
        is_summary = "# 本次任务：全局审核与汇总" in prompt
        if is_project or is_cross:
            locator_heading = "## Evidence locator map for this stage"
            assert locator_heading in prompt, "project prompt must expose canonical evidence locators"
            locator_start = prompt.index("[", prompt.index(locator_heading))
            depth = 0
            in_string = escaped = False
            for locator_end in range(locator_start, len(prompt)):
                char = prompt[locator_end]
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
            exposed = json.loads(prompt[locator_start:locator_end + 1])
            citation = next(({
                "reference_id": item["reference_id"], "line_start": item["line_start"],
                "line_end": item["line_end"],
            } for item in exposed if item.get("reference_id") == "REPORT"), None) if is_project else None
            ruleset = load_rules(root=Path(snapshot["rules_dir"]))
            rule_rows = audit_workflow._extract_rule_responses(response, ruleset)
            contract = {
                "schema_version": 1,
                "rules": [{
                    "rule_id": rule_id,
                    "evidence": [citation] if citation and audit_workflow._normalized_rule_outcome(
                        rule_rows.get(rule_id, {}).get("result")
                    ) in {"PASS", "FAIL"} else [],
                    "reason": (
                        "Fixture cites the exposed report source for this authorized rule."
                        if is_project else "No unassigned report pages require cross-project application."
                    ),
                } for rule_id in ruleset.ids],
                "materials": [], "facts": [],
                "facts_reason": "No cross-project fact is present in this one-project fixture.",
            }
            response = response.rstrip() + "\n\n```audit_contract\n" + json.dumps(
                contract, ensure_ascii=False,
            ) + "\n```\n"
        elif is_summary:
            from audit_summary_test_support import add_summary_contract

            ruleset = load_rules(root=Path(snapshot["rules_dir"]))
            response = add_summary_contract(response, prompt, ruleset)
        return response
    result = await audit_workflow.execute_audit(
        "## Page 1\n样品名称：门板", [], 1, submit, tmp_path / "run",
        rules_dir=Path(snapshot["rules_dir"]),
    )
    assert len(prompts) == 2
    assert "### 规则核查" in prompts[1]
    assert "R46" not in result
    manifest = json.loads((tmp_path / "run/workflow.json").read_text(encoding="utf-8"))
    assert manifest["projects"][0]["status"] == "complete"
    assert manifest["cross_review"]["status"] == "skipped"
    assert manifest["summary"]["status"] == "complete"


@pytest.mark.asyncio
async def test_old_reader_cannot_overwrite_status_after_category_changed(tmp_path, monkeypatch):
    import asyncio
    import threading
    import selected_rules
    admin = _context(tmp_path, admin=True)
    await _rule(admin, "a", "1. 检查记录。", ["reviewer"])
    started, release = threading.Event(), threading.Event()
    original = selected_rules.read_rule_document
    def blocked_read(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(selected_rules, "read_rule_document", blocked_read)
    pending = asyncio.create_task(standards_service.prepare_standard(admin.host, "a"))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        await standards_service.batch_update(admin, ["a"], action="metadata", category="reference")
        await standards_service.update_standard(admin.host, "a",
                                read_status="failed", read_error="current category read result")
    finally:
        release.set()
        await pending
    record = await standards_service.get_standard(admin.host, "a")
    assert record["material_type"] == "reference"
    assert record["read_status"] == "failed"
    assert record["read_error"] == "current category read result"


@pytest.mark.asyncio
async def test_cancelled_selected_sheet_reader_marks_failed(tmp_path, monkeypatch):
    import asyncio
    import threading
    import selected_rules

    admin = _context(tmp_path, admin=True)
    await _rule(admin, "a", "1. 检查记录。", ["reviewer"])
    await standards_service.update_standard(admin.host, "a", rule_sheets=["Sheet1"])
    started, release = threading.Event(), threading.Event()

    def blocked_read(*args, **kwargs):
        started.set()
        release.wait(5)
        return [{"source_position": "line:1"}]

    monkeypatch.setattr(selected_rules, "read_rule_document", blocked_read)
    pending = asyncio.create_task(standards_service.prepare_standard(admin.host, "a"))
    assert await asyncio.to_thread(started.wait, 5)
    pending.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    record = await standards_service.get_standard(admin.host, "a")
    assert record["read_status"] == "failed"
    assert "取消" in record["read_error"]
