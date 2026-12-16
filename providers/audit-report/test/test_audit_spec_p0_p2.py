# -*- coding: utf-8 -*-
"""Comprehensive tests covering SPEC v1.1 P0, P1, and P2 optimizations."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROVIDER_ROOT / "skills" / "audit-report" / "scripts"
API_DIR = PROVIDER_ROOT / "api"
for p in (SCRIPTS_DIR, API_DIR, PROVIDER_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import audit_cross_groups
import audit_index
import audit_operators
import audit_preparation
import audit_summary_provenance
import audit_summary_render
import audit_visual
import audit_workflow
import rule_analyzer
import standards_service


def _dummy_ruleset():
    rules = {
        "R04": {"id": "R04", "module": "样品编号", "title": "样品编号与报告编号相关性", "severity": "B"},
        "R07": {"id": "R07", "module": "检测标准", "title": "检测标准与标准库一致性", "severity": "B"},
        "R09": {"id": "R09", "module": "时间逻辑", "title": "日期笔误检查", "severity": "B"},
        "R18": {"id": "R18", "module": "目录信息", "title": "章节号验证", "severity": "B"},
    }
    return SimpleNamespace(ids=list(rules.keys()), rules=rules, selection_mode="builtin")


def test_p0_1_structured_summary_renderer_inherits_evidence_and_passes_provenance() -> None:
    ruleset = _dummy_ruleset()
    upstream_review = {
        "project_id": "3.1",
        "project_index": 1,
        "markdown": (
            "## 项目 3.1 燃烧特性\n\n"
            "### 项目问题\n\n"
            "### F-001-001 [B] 检测标准号多空格（R07）\n"
            "- **规则号**：`R07`\n"
            "- **页码**：第 5 页\n"
            "- **证据类型**：文字\n"
            "- **位置**：3.1.1 检测标准\n"
            "- **原文上下文**：`3.1.1 检测标准：Q/JLY J7110335D-2025_5.1`\n"
            "- **对照依据**：标准库 M01 行 459 为 Q/JLYJ7110335D-2025\n"
        ),
    }
    catalog = {
        "EV-rep0000000000001": {
            "evidence_id": "EV-rep0000000000001", "source_stage": "project-review:3.1",
            "scope": "rule", "source_id": "R07", "rule_ids": ["R07"],
            "reference_id": "REPORT", "line_start": 136, "line_end": 188,
        },
        "EV-m010000000000002": {
            "evidence_id": "EV-m010000000000002", "source_stage": "project-review:3.1",
            "scope": "material", "source_id": "M01", "rule_ids": ["R07"],
            "reference_id": "M01", "line_start": 459, "line_end": 459,
        },
        "EV-rep0000000000003": {
            "evidence_id": "EV-rep0000000000003", "source_stage": "project-review:3.1",
            "scope": "rule", "source_id": "R09", "rule_ids": ["R09"],
            "reference_id": "REPORT", "line_start": 1, "line_end": 33,
        },
        "EV-rep0000000000004": {
            "evidence_id": "EV-rep0000000000004", "source_stage": "cross-group-001",
            "scope": "rule", "source_id": "R18", "rule_ids": ["R18"],
            "reference_id": "REPORT", "line_start": 34, "line_end": 104,
        },
    }
    # Deliberately omit M01 evidence_id from LLM decision JSON to prove deterministic inheritance!
    raw_llm = (
        "```summary_decision\n"
        + json.dumps({
            "schema_version": 1,
            "report_no": "GDTSQ2602143A01C",
            "overall_verdict": "不通过",
            "candidate_dispositions": [{
                "candidate_id": "F-001-001",
                "final_id": "F-R07-0001",
                "rule_id": "R07",
                "disposition": "confirmed",
                "severity": "B",
                "summary": "检测标准号多空格",
                "comparison_basis": "M01 行 459 为 Q/JLYJ7110335D",
                "rationale": "报告标准号与 M01 登记不一致",
                "evidence_ids": ["EV-rep0000000000001"],
            }],
            "new_global_findings": [],
            "rule_verdicts": [
                {"rule_id": "R04", "outcome": "REVIEW", "reason": "需复核前7位语义", "evidence_ids": []},
                {"rule_id": "R07", "outcome": "FAIL", "reason": "与 M01 行 459 不一致", "evidence_ids": ["EV-rep0000000000001"]},
                {"rule_id": "R09", "outcome": "PASS", "reason": "日期核查通过", "evidence_ids": ["EV-rep0000000000003"]},
                {"rule_id": "R18", "outcome": "NA", "reason": "无章节问题", "evidence_ids": []},
            ],
        }, ensure_ascii=False)
        + "\n```"
    )
    assert audit_summary_render.has_summary_decision_block(raw_llm)
    decision = audit_summary_render.parse_summary_decision(raw_llm)
    rendered = audit_summary_render.render_summary_from_decision(
        decision,
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=[upstream_review],
        cross_review="",
        evidence_catalog=catalog,
        expected_candidate_ids={"F-001-001"},
        report_meta={"file_name": "sample.pdf", "report_no": "GDTSQ2602143A01C"},
    )
    # Section 3 ("检查详情") covers all enabled rules, lists confirmed finding IDs in 关联问题,
    # and keeps detailed pending reasons without a separate "待复核检查" section or internal EV- hashes.
    assert "## 3. 待复核检查" not in rendered
    sec3 = rendered.split("## 3. 检查详情", 1)[1].split("```summary_provenance", 1)[0]
    assert "| # | 模块 | 检查项 | 等级 | 结果 | 关联问题 | 证据位置/说明 |" in sec3
    assert "| R04 |" in sec3 and "待复核" in sec3
    assert "| R07 |" in sec3 and "F-001-001" in sec3
    assert "EV-" not in sec3
    assert "EV-rep0000000000001" in rendered.split("```summary_provenance", 1)[1]

    # Provenance must validate cleanly AND inherit M01 evidence_id automatically!
    checked = audit_workflow._check_global(
        rendered, ruleset.ids, {k: v["severity"] for k, v in ruleset.rules.items()},
        project_finding_ids={"F-001-001"}, ruleset=ruleset,
    )
    rule_responses = audit_workflow._extract_rule_responses(checked, ruleset, full_report=True)
    dispositions = audit_summary_provenance.extract_final_finding_dispositions(checked)
    expected_fids = {"F-001-001"}
    _clean, _pr, _pf, prov_errors = audit_summary_provenance.validate_summary_provenance(
        checked, ruleset.ids, expected_fids, rule_responses, dispositions, catalog,
        available_source_ids={"REPORT", "M01"},
    )
    assert prov_errors == []


def test_p0_2_safe_normalization_and_incremental_repair_prompt() -> None:
    raw = (
        "## 项目 3.1 燃烧特性\n\n正文内容...\n\n"
        "```audit_contract\n"
        '{"schema_version":1,"rules":[],"materials":[{"reference_id":"M03","status":"not_applicable","rule_ids":null,"evidence":null,"reason":"logo"}],"facts":null}\n'
        "```"
    )
    normalized = audit_workflow._normalize_contract_json_safe(raw, "audit_contract")
    block = normalized.split("```audit_contract\n", 1)[1].split("\n```", 1)[0]
    parsed = json.loads(block)
    assert parsed["materials"][0]["evidence"] == []
    assert parsed["materials"][0]["rule_ids"] == []
    assert parsed["facts"] == []

    repair_prompt = audit_workflow._build_incremental_json_repair_prompt(
        "audit_contract", ["material:M03: evidence must be a list"], raw, {"sources": []},
    )
    assert repair_prompt is not None
    assert "禁止重写 Markdown 正文" in repair_prompt
    assert "正文内容..." not in repair_prompt


def test_p0_3_material_image_cache_and_dedup(tmp_path: Path) -> None:
    img_bytes = b"\x89PNG\r\n\x1a\nfake-logo-bytes-12345"
    img1 = tmp_path / "logo1.png"
    img2 = tmp_path / "logo2.png"
    img1.write_bytes(img_bytes)
    img2.write_bytes(img_bytes)
    cache_dir = tmp_path / "visual-cache"

    calls: list[int] = []

    async def fake_submit(prompt: str, payload: list[dict]) -> str:
        calls.append(len(payload))
        return "\n\n".join(
            f"## {item['identifier']}\nCorporate Logo: GDTS" for item in payload
        )

    images = [
        {"path": str(img1), "identifier": "M01:std.xlsx:Sheet1!B1:img1.png", "sheet": "Sheet1", "cell": "B1"},
        {"path": str(img2), "identifier": "M02:led.xlsx:Sheet1!B1:img1.png", "sheet": "Sheet1", "cell": "B1"},
    ]
    out1 = asyncio.run(audit_visual.transcribe_material_images(
        images, fake_submit, tmp_path / "run1",
        visual_cache_dir=cache_dir, visual_cache_identity="qwen3.6-plus:low",
    ))
    # Deduplicated within batch: only 1 image sent to vision model, both identifiers preserved!
    assert calls == [1]
    assert "M01:std.xlsx:Sheet1!B1:img1.png" in out1
    assert "M02:led.xlsx:Sheet1!B1:img1.png" in out1

    # Second run hits disk cache: ZERO calls to vision model!
    out2 = asyncio.run(audit_visual.transcribe_material_images(
        images, fake_submit, tmp_path / "run2",
        visual_cache_dir=cache_dir, visual_cache_identity="qwen3.6-plus:low",
    ))
    assert calls == [1]
    assert out2 == out1


def test_p1_1a_operators_and_dynamic_rule_analyzer() -> None:
    report_text = (
        "## Page 1\n报告编号 GDTSQ2602143A01C\n生产日期 2026-04-20\n来样日期 2026-05-11\n检测日期 2026-05-12\n页码：第1页，共3页\n"
        "## Page 2\n目 录\n1. 来样照片 ...... 3\n2. 测试样品信息 ...... 3\n页码：第2页，共3页\n"
        "## Page 3\n1.\n来样照片\n2.\n测试样品信息\n3.1.1 检测标准：Q/JLY J7110335D-2025_5.1\n"
        "3.1.3 检测环境：温度: 23.2 ℃ 相对湿度: 53 %RH\n3.1.5 检测日期：2025-05-12\n"
        "样品编号 2603143A-01001\nDTS-SM-121 风速仪 AR-866A 2026-06-05\n页码：第3页，共3页\n"
    )
    materials = [
        {
            "reference_id": "M01", "kind": "standard", "filename": "std.xlsx",
            "content": "[标准查新表!A384:D384] A384=377 | B384=Q/JLYJ7110335D | C384=2025 | D384=2022\n",
        },
        {
            "reference_id": "M02", "kind": "ledger", "filename": "led.xlsx",
            "content": "[计量设备SM!A92:E92] A92=DTS-SM-121 | B92=热线式风速仪 | C92=AR-866A | D92=2026/06/05停用\n",
        },
    ]
    facts, md = audit_operators.run_active_operators(report_text, 3, materials)
    ops = facts["operators"]
    assert ops["page_continuity_check"]["anomalies"] == []
    assert ops["toc_and_section_check"]["section_skips"] == []
    assert ops["report_id_consistency"]["consistent"] is True
    assert len(ops["id_relation_compare"]["mismatches"]) == 1
    assert ops["date_chain_check"]["conflicts"] and ops["date_chain_check"]["inversions"]
    assert ops["excel_standard_lookup"]["matches"][0]["library_code"] == "Q/JLYJ7110335D"
    assert "报告标准号含额外空格" in ops["excel_standard_lookup"]["matches"][0]["char_diffs"]
    assert "停用" in ops["excel_ledger_lookup"]["matches"][0]["status_flags"]
    assert ops["env_format_and_numeric_check"]["temperatures"][0]["decimals"] == 1
    assert "本地确定性预检客观事实" in md

    # Dynamic arbitrary non-builtin rules validation & fallback
    custom_rules = [
        {"id": "C01", "title": "自定义日期顺序核查", "requirement": "生产日期不得晚于检测日期"},
        {"id": "C02", "title": "自定义照片合规", "requirement": "核对照片中样品摆放是否规范"},
        {"id": "C03", "title": "自定义表述风格", "requirement": "整体表述应严谨专业"},
    ]
    plan = rule_analyzer.validate_rule_execution_plan(
        {
            "rules": [
                {"rule_id": "C01", "audit_track": "code_direct", "operators": [{"name": "date_chain_check"}], "confidence": 0.96},
                {"rule_id": "C02", "audit_track": "code_precheck_llm_review", "operators": [{"name": "unknown_op"}], "confidence": 0.99},
                {"rule_id": "C03", "audit_track": "code_precheck_llm_review", "operators": [{"name": "date_chain_check"}], "confidence": 0.50},
            ]
        },
        custom_rules,
    )
    by_id = {r["rule_id"]: r for r in plan["rules"]}
    # Without admin approval, code_direct is downgraded to code_precheck_llm_review
    assert by_id["C01"]["audit_track"] == "code_precheck_llm_review"
    assert by_id["C01"]["admin_approved_direct"] is False
    # Unknown operator falls back to visual/semantic
    assert by_id["C02"]["audit_track"] == "llm_visual"
    # Low confidence (<0.85) falls back to llm_semantic
    assert by_id["C03"]["audit_track"] == "llm_semantic"


def test_p1_1b_preprocessed_library_cache_and_sha_invalidation(tmp_path: Path) -> None:
    record_dir = tmp_path / "std-1"
    record_dir.mkdir()
    mat = {
        "sha256": "abc123",
        "kind": "standard",
        "filename": "std.xlsx",
        "content": "[标准查新表!A1:C1] A1=1 | B1=Q/JLYJ7110335D | C1=2025\n",
        "source_position": [{"sheet": "标准查新表", "row": 1}],
    }
    res = standards_service._write_preprocessed_artifact(record_dir, "test_standard", "abc123", material=mat)
    assert res["standard_index"]["indexed_codes"] == 1
    assert standards_service._load_valid_preprocessed_material(record_dir, "abc123") is not None
    # SHA-256 mismatch invalidates cache cleanly
    assert standards_service._load_valid_preprocessed_material(record_dir, "different-sha") is None


def test_p1_2_index_skeleton_toc_verification_and_fallback() -> None:
    # Verified TOC
    good_pages = {
        1: "## Page 1\n检测报告封面",
        2: "## Page 2\n目 录\n1. 来样照片 ...... 3\n3.1 检测项目：燃烧特性 ...... 4",
        3: "## Page 3\n1. 来样照片\n" + ("表格数据行\n" * 60),
        4: "## Page 4\n3.1 检测项目：燃烧特性\n检测结果\n" + ("样品数据\n" * 60),
    }
    toc = audit_index.detect_toc_pages(good_pages, 4)
    assert toc == [2]
    skel, _ = audit_index.build_index_skeleton(good_pages, 4, toc_pages=toc)
    full_len = sum(len(v) for v in good_pages.values())
    assert len(skel) < 0.65 * full_len

    # Broken TOC pointing to wrong page is rejected by anchor cross-check
    bad_pages = dict(good_pages)
    bad_pages[2] = "## Page 2\n目 录\n1. 不存在的标题 ...... 3\n3.1 另一个错误标题 ...... 4"
    assert audit_index.detect_toc_pages(bad_pages, 4) == []

    # Verification catches unanchored project and triggers fallback
    ok, _ = audit_index.verify_skeleton_index_result(
        {"projects": [{"id": "3.1", "title": "燃烧特性", "page_start": 4, "page_end": 4}]}, good_pages, 4,
    )
    assert ok is True
    ok_bad, reason = audit_index.verify_skeleton_index_result(
        {"projects": [{"id": "9.9", "title": "完全不存在", "page_start": 1, "page_end": 1}]}, good_pages, 4,
    )
    assert ok_bad is False and "not anchored" in reason


def test_p1_3_single_project_fast_plan_and_in_process_report_text(tmp_path: Path) -> None:
    plan, errors = audit_cross_groups.build_single_project_fast_group_plan(
        project_ids=["3.1"],
        facts=[],
        rule_ids=["R01", "R02", "R03"],
        unassigned_pages=[1, 2, 3, 4, 7],
    )
    assert errors == []
    assert plan is not None
    assert len(plan["groups"]) == 1
    assert plan["groups"][0]["unassigned_pages"] == [1, 2, 3, 4, 7]

    pdf_path = tmp_path / "mini.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Page one header GDTSQ2602143A01C")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Page two body text")
    doc.save(pdf_path)
    doc.close()

    text, count = audit_preparation.report_text(pdf_path)
    assert count == 2
    assert "GDTSQ2602143A01C" in text
    assert "## Page 2" in text


def test_p2_admin_gate_and_telemetry_reader(tmp_path: Path) -> None:
    # Admin approval allows code_direct ONLY on operator-backed rules, never on pure LLM rules
    custom_rules = [
        {"id": "C01", "title": "日期顺序", "requirement": "生产日期不得晚于检测日期"},
        {"id": "C02", "title": "语义风格", "requirement": "表述专业严谨"},
    ]
    baseline = rule_analyzer.analyze_rules_heuristic_baseline(custom_rules)
    approved = rule_analyzer.validate_rule_execution_plan(
        {
            "rules": [
                {**r, "admin_approved_direct": True} for r in baseline["rules"]
            ]
        },
        custom_rules,
        allow_direct_ids={"C01", "C02"},
    )
    by_id = {r["rule_id"]: r for r in approved["rules"]}
    assert by_id["C01"]["audit_track"] == "code_direct"
    assert by_id["C01"]["admin_approved_direct"] is True
    assert by_id["C02"]["audit_track"] == "llm_semantic"
    assert by_id["C02"]["admin_approved_direct"] is False

    # Telemetry reader aggregates workflow.json + model-usage.json
    import handlers
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "workflow.json").write_text(json.dumps({
        "precheck": {"status": "complete", "active_operators": ["date_chain_check"]},
        "index": {"mode": "skeleton"},
        "cross_group_plan": {"mode": "single_project_fast_path"},
        "requests": [{"duration_seconds": 12.5}, {"duration_seconds": 30.0}],
    }), encoding="utf-8")
    (run_dir / "model-usage.json").write_text(json.dumps({
        "elapsed_seconds": 45.2,
        "requests": [{
            "usage": {
                "prompt_tokens": 10000,
                "completion_tokens": 2000,
                "cost": 0.0123,
                "prompt_tokens_details": {"cached_tokens": 5000},
                "completion_tokens_details": {"reasoning_tokens": 300},
            }
        }],
    }), encoding="utf-8")
    ctx = SimpleNamespace(host=SimpleNamespace(data_dir=tmp_path), user_id="u1")
    # Monkeypatch owned-file helpers via local wrapper test
    orig_exists, orig_read = handlers._owned_file_exists, handlers._read_owned_file
    try:
        handlers._owned_file_exists = lambda _c, p: Path(p).is_file()
        handlers._read_owned_file = lambda _c, p: (Path(p).read_bytes(), Path(p))
        tel = handlers._read_audit_telemetry(ctx, run_dir)
    finally:
        handlers._owned_file_exists, handlers._read_owned_file = orig_exists, orig_read
    assert tel is not None
    assert tel["index_mode"] == "skeleton"
    assert tel["cross_plan_mode"] == "single_project_fast_path"
    assert tel["total_tokens"] == 12000
    assert tel["cache_hit_ratio"] == 0.5
    assert tel["cost_usd"] == 0.0123


def test_splice_accepts_json_fence_and_5col_table_and_4way_fast_plan() -> None:
    spliced = audit_workflow._splice_only_fenced_block(
        '```json\n{"schema_version":1,"rules":[],"findings":[]}\n```',
        "# 主报告",
        "summary_provenance",
    )
    assert "```summary_provenance\n" in spliced
    assert "# 主报告" in spliced

    # 5-column header-declared table is normalized cleanly without project_rule_malformed
    ruleset = _dummy_ruleset()
    md_5col = (
        "## 项目 3.1\n### 核查依据\n"
        "| 规则号 | 检查项 | 阶段 | 结果 | 依据/限制 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| R04 | 编号 | 项目 | 通过 | 前7位一致 |\n"
        "| R07 | 标准 | 项目 | 不适用 | 无标准 |\n"
        "| R09 | 日期 | 项目 | 通过 | 日期一致 |\n"
        "| R18 | 章节 | 全局 | 不适用 | 汇总处理 |\n"
    )
    norm, warns = audit_workflow.normalize_project_rule_table(md_5col, ruleset)
    assert warns == []
    assert "| R04 | 通过 | 前7位一致 |" in norm

    # 46 rules split into 4 balanced parallel groups (12, 12, 11, 11) with 0 validation errors
    all_46 = [f"R{i:02d}" for i in range(1, 47)]
    plan, errs = audit_cross_groups.build_single_project_fast_group_plan(
        project_ids=["3.1"], facts=[], rule_ids=all_46, unassigned_pages=[1, 2, 3, 4, 7],
    )
    assert errs == []
    assert plan is not None
    assert len(plan["groups"]) == 4
    assert sorted(len(g["rule_ids"]) for g in plan["groups"]) == [11, 11, 12, 12]


def test_canonicalize_combined_report_demotes_appendix_with_final_id_header() -> None:
    combined = (
        "# 审核报告\n\n"
        "## 2. 确认问题\n\n"
        "### F-R04-0001 报告编号不一致\n正文详情。\n\n"
        "| 候选编号 | 最终问题编号 | 规则 | 复核结果 | 说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-R04-0001 | R04 | 成立 | 确认 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-R04-0001 报告编号不一致\n附录详情。\n"
    )
    out = audit_workflow.canonicalize_combined_report(combined)
    headings = [m.group(1) for m in audit_workflow.FINDING.finditer(out)]
    assert headings == ["F-R04-0001"]
    assert "**分项问题复核：F-R04-0001 报告编号不一致**" in out


def test_p0_1_rendered_summary_parses_in_audit_service_and_presentation(tmp_path: Path) -> None:
    import audit_service
    import render_report

    ruleset = _dummy_ruleset()
    upstream_review = {
        "id": "3.1",
        "markdown": (
            "## 项目 3.1\n\n"
            "### F-001-001 [B] 检测标准号多空格（R07）\n\n"
            "- **规则号**：`R07`\n"
            "- **等级**：`B`\n"
            "- **页码**：第 5 页\n"
            "- **位置**：检测依据栏\n"
            "- **原文上下文**：\n"
            "  - 问题处：「Q/JLY J7110335D-2025_5.1」\n"
            "- **对照依据**：M01 行 459 为 Q/JLYJ7110335D\n"
            "- **不规范说明**：标准编号多空格\n"
        ),
    }
    catalog = {
        "EV-rep0000000000001": {
            "evidence_id": "EV-rep0000000000001", "source_stage": "project-review:3.1",
            "scope": "rule", "source_id": "R07", "rule_ids": ["R07"],
            "reference_id": "REPORT", "line_start": 10, "line_end": 20,
        },
        "EV-m010000000000002": {
            "evidence_id": "EV-m010000000000002", "source_stage": "project-review:3.1",
            "scope": "material", "source_id": "M01", "rule_ids": ["R07"],
            "reference_id": "M01", "line_start": 459, "line_end": 459,
        },
        "EV-rep0000000000003": {
            "evidence_id": "EV-rep0000000000003", "source_stage": "project-review:3.1",
            "scope": "rule", "source_id": "R09", "rule_ids": ["R09"],
            "reference_id": "REPORT", "line_start": 1, "line_end": 9,
        },
    }
    decision = {
        "schema_version": 1,
        "report_no": "GDTSQ2602143A01C",
        "overall_verdict": "不通过",
        "candidate_dispositions": [{
            "candidate_id": "F-001-001",
            "final_id": "F-001-001",
            "rule_id": "R07",
            "disposition": "confirmed",
            "severity": "B",
            "pages": [5],
            "summary": "检测标准号多空格",
            "comparison_basis": "M01 行 459 为 Q/JLYJ7110335D",
            "rationale": "报告标准号与 M01 登记不一致",
            "evidence_ids": ["EV-rep0000000000001", "EV-m010000000000002"],
        }],
        "new_global_findings": [],
        "rule_verdicts": [
            {"rule_id": "R04", "outcome": "REVIEW", "reason": "需人工核对", "evidence_ids": []},
            {"rule_id": "R07", "outcome": "FAIL", "reason": "与 M01 行 459 不一致", "evidence_ids": ["EV-rep0000000000001"]},
            {"rule_id": "R09", "outcome": "PASS", "reason": "日期核查通过", "evidence_ids": ["EV-rep0000000000003"]},
            {"rule_id": "R18", "outcome": "NA", "reason": "无章节问题", "evidence_ids": []},
        ],
    }
    rendered = audit_summary_render.render_summary_from_decision(
        decision,
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=[upstream_review],
        cross_review="",
        evidence_catalog=catalog,
        expected_candidate_ids={"F-001-001"},
        report_meta={"file_name": "sample.pdf", "report_no": "GDTSQ2602143A01C"},
    )
    assert rendered.count("## 1.") == 1
    assert "## 3. 检查详情" in rendered
    assert "## 3. 待复核检查" not in rendered

    combined = (
        rendered.split("```summary_provenance", 1)[0].rstrip()
        + "\n\n# 附录：分项目审核原文\n\n"
        + upstream_review["markdown"]
    )
    combined = audit_workflow.canonicalize_combined_report_after_id_mapping(combined)
    # 1. audit_service metadata parser must recognize all rules and confirmed findings with 0 warnings
    verification, summary = audit_service._llm_report_metadata(
        combined, ruleset.ids, allow_incomplete=True,
    )
    assert verification["warnings"] == []
    assert summary["findings_total"] == 1
    assert summary["findings_review"] == 1
    assert summary["grade_summary"] == {"A": 0, "B": 1, "C": 0}
    assert verification["counts"] == {"PASS": 1, "FAIL": 1, "REVIEW": 1, "NA": 1}
    assert verification["findings"][0]["id"] == "F-R07-0001"
    assert verification["findings"][0]["severity"] == "B"

    # 2. Reader-facing evidence publication gate, markdown & HTML must keep the authoritative table & details
    import evidence_publication
    published = evidence_publication.apply_evidence_publication_gate(
        combined,
        [{"id": "F-R07-0001", "page": 5, "image": "evidence/F-R07-0001.png", "evidence_verified": True}],
    )
    assert "模型未给出该问题最终处置结论" not in published
    prepared = render_report.prepare_publication_markdown(published)
    assert "模型未给出该问题最终处置结论" not in prepared
    assert "原候选编号" not in prepared
    assert "F-R07-0001" in prepared
    assert "检测标准号多空格" in prepared
    assert "成立" in prepared
    assert "## 3. 检查详情" in prepared
    assert "| 规则号 | 检查项 | 等级 | 检查结果 | 关联问题 | 检查说明 |" in prepared
    assert "| R07 | 检测标准与标准库一致性 | B | 发现问题 | F-R07-0001 |" in prepared
    assert "| R04 |" in prepared and "| 证据不足 | 无 |" in prepared
    assert "| R18 | 章节号验证 | B | 未执行审核 | 无 | 无章节问题 |" in prepared
    assert "建议更新文档之后重新进行审核。" in prepared
    assert "证据不足（待复核）" not in prepared
    html_out = render_report.build_html("审核报告", render_report.markdown_to_html(prepared, tmp_path), "")
    assert "模型未给出该问题最终处置结论" not in html_out
    assert "F-R07-0001" in html_out
    assert "检测标准号多空格" in html_out
    assert 'class="result result-fail">发现问题</span>' in html_out
    assert 'class="result result-review">证据不足</span>' in html_out


def test_document_progress_payload_running_completed_failed_and_no_path_leak(tmp_path: Path) -> None:
    import handlers

    doc_id = "doc-prog-1"
    attempt_id = "att-001"
    doc_dir = tmp_path / "default" / "u1" / "documents" / doc_id
    run_dir = doc_dir / "runs" / attempt_id
    (run_dir / "library" / "rules" / "selected").mkdir(parents=True)
    (doc_dir / "prepared-v10").mkdir(parents=True)
    (run_dir / "material-visual").mkdir(parents=True)
    (run_dir / "visual").mkdir(parents=True)
    (run_dir / "index").mkdir(parents=True)

    (run_dir / "library" / "audit-library-snapshot.json").write_text(json.dumps({
        "materials": [{"reference_id": "M01"}, {"reference_id": "M02"}],
        "rules": {"rules_dir": str(run_dir / "library" / "rules")},
    }), encoding="utf-8")
    (run_dir / "library" / "rules" / "selected" / "execution_plan.json").write_text(json.dumps({
        "summary": {"total_rules": 46, "code_precheck_llm_review": 18, "code_direct": 0, "llm_semantic": 20, "llm_visual": 8},
    }), encoding="utf-8")
    (doc_dir / "prepared-v10" / "preparation.json").write_text(json.dumps({
        "prepared_page_count": 66, "duration_seconds": 12.4,
    }), encoding="utf-8")
    (run_dir / "material-visual" / "material-visual.json").write_text(json.dumps({
        "status": "complete", "images": [{"id": "img1"}], "cache_hits": 1, "deduped_count": 0,
    }), encoding="utf-8")
    (run_dir / "visual" / "visual.json").write_text(json.dumps({
        "status": "complete", "page_count": 66,
        "pages": [{"status": "complete"}] * 66,
        "groups": [{"status": "complete"}] * 9,
        "errors": [],
    }), encoding="utf-8")
    (run_dir / "index" / "index-stage.json").write_text(json.dumps({
        "index": {"status": "complete", "mode": "skeleton", "chunks": []},
    }), encoding="utf-8")
    (run_dir / "workflow.json").write_text(json.dumps({
        "status": "running",
        "page_count": 66,
        "precheck": {"status": "complete", "duration_seconds": 0.272, "active_operators": ["date_chain_check", "report_id_consistency"]},
        "projects": [
            {"id": "2.1", "title": "项目A", "status": "complete", "duration_seconds": 120.5, "attempts": [{"status": "complete"}], "provenance": {"status": "complete"}},
            {"id": "2.2", "title": "项目B", "status": "complete", "duration_seconds": 140.2, "attempts": [{"status": "invalid_contract"}, {"status": "complete"}], "provenance": {"status": "complete"}},
        ],
        "cross_group_plan": {"status": "complete"},
        "cross_groups": [],
        "requests": [
            {"stage": "index", "status": "received", "duration_seconds": 4.4},
            {"stage": "project-review:2.1", "status": "received", "duration_seconds": 120.5},
            {"stage": "project-review:2.2", "status": "received", "duration_seconds": 126.0},
            {"stage": "project-review:2.2", "status": "received", "duration_seconds": 14.2},
            {"stage": "cross-group-plan", "status": "received", "duration_seconds": 45.0},
            {"stage": "cross-group-001", "status": "received", "duration_seconds": 60.0},
            {"stage": "cross-group-002", "status": "running", "duration_seconds": None},
        ],
    }), encoding="utf-8")

    ctx = SimpleNamespace(host=SimpleNamespace(data_dir=tmp_path), user_id="u1", tenant_id="default")
    orig_dir, orig_root = handlers._document_dir, handlers.report_data_dir
    orig_exists, orig_read = handlers._owned_file_exists, handlers._read_owned_file
    try:
        handlers.report_data_dir = lambda _h: tmp_path
        handlers._document_dir = lambda _c, _id, *_a: doc_dir
        handlers._owned_file_exists = lambda _c, p: Path(p).is_file()
        handlers._read_owned_file = lambda _c, p: (Path(p).read_bytes(), Path(p))

        running_doc = {
            "id": doc_id, "file_name": "big-66p.pdf", "status": "running", "progress": 82,
            "progress_text": "跨项目核查（1/2）", "pages": 66, "snapshot_attempt_id": attempt_id,
            "desensitized_path": str(doc_dir / "prepared-v10" / "desensitized.pdf"),
            "created_at": "2026-12-09T01:00:00+00:00", "updated_at": "2026-12-09T01:10:00+00:00",
        }
        payload = handlers._build_document_progress_payload(ctx, running_doc)
        assert len(payload["stages"]) == 9
        by_key = {s["key"]: s for s in payload["stages"]}
        assert by_key["snapshot"]["status"] == "complete"
        assert by_key["visual"]["completed"] == 66 and by_key["visual"]["total"] == 66
        assert by_key["precheck"]["duration_seconds"] == 0.272
        assert by_key["projects"]["status"] == "complete"
        assert by_key["projects"]["items"][1]["repaired"] is True
        assert "增量修复" not in by_key["projects"]["detail"]
        all_stage_text = " ".join(f"{s.get('label', '')} {s.get('detail', '')}" for s in payload["stages"])
        for jargon in ("资料快照", "规则分轨", "确定性算子", "预索引", "嵌图视觉", "对照告警", "分段扫描", "汇总 1 轮"):
            assert jargon not in all_stage_text
        assert by_key["snapshot"]["label"] == "审核资料与规则准备"
        assert by_key["precheck"]["label"] == "规则自动预检"
        assert by_key["summary_delivery"]["label"] == "综合复核与报告生成"
        # Live cross-group chips synthesized from running requests while cross_groups is still empty
        assert by_key["cross_review"]["status"] == "running"
        assert [(c["id"], c["status"]) for c in by_key["cross_review"]["items"]] == [("G1", "complete"), ("G2", "running")]
        assert payload["llm_summary"]["completed_calls"] == 6
        assert payload["llm_summary"]["running_calls"] == 1
        # Must NEVER leak host absolute directory paths
        assert str(tmp_path) not in json.dumps(payload, ensure_ascii=False)

        # Failed document flips active running stage to failed
        failed_doc = {**running_doc, "status": "failed", "error_code": "run_failed", "error_message": "model timeout"}
        failed_payload = handlers._build_document_progress_payload(ctx, failed_doc)
        f_by_key = {s["key"]: s for s in failed_payload["stages"]}
        assert f_by_key["cross_review"]["status"] == "failed"
        assert failed_payload["elapsed_seconds"] == 600.0
    finally:
        handlers._document_dir, handlers.report_data_dir = orig_dir, orig_root
        handlers._owned_file_exists, handlers._read_owned_file = orig_exists, orig_read


def test_progress_stage_error_hints_and_visual_preflight(tmp_path):
    """Failed visual stages emit sanitized ModelBindingError hints and start preflight blocks missing vision models."""
    import asyncio
    import importlib
    from types import SimpleNamespace
    import pytest

    api_parent = str(Path(__file__).resolve().parents[1])
    if api_parent not in sys.path:
        sys.path.insert(0, api_parent)
    handlers = importlib.import_module("api.handlers")
    audit_service = importlib.import_module("api.audit_service")
    ProviderError = audit_service.ProviderError

    mv_hint = handlers._collect_stage_error_hint(
        {"diagnostics": {"category": "provider_error", "type": "ModelBindingError"}, "error": r"C:\secret\path"},
        is_visual=True,
    )
    assert "ModelBindingError" in mv_hint and "Vision" in mv_hint
    assert "secret" not in mv_hint and "C:\\" not in mv_hint

    cr_hint = handlers._collect_stage_error_hint(
        {"contract_errors": ["Planner request failed (ProviderHttpRuntimeError; code=text_model_incomplete; http_status=502)"]}
    )
    assert "ProviderHttpRuntimeError" in cr_hint and "text_model_incomplete" in cr_hint and "HTTP 502" in cr_hint

    lib_dir = tmp_path / "library"
    (lib_dir / "rules" / "selected").mkdir(parents=True)
    (lib_dir / "rules" / "selected" / "execution_plan.json").write_text(
        json.dumps({"summary": {"total_rules": 10, "llm_visual": 3}}),
        encoding="utf-8",
    )

    class ModelBindingError(RuntimeError):
        pass

    async def missing_vision(*, skill_id: str, reasoning_effort: str | None = None) -> str:
        raise ModelBindingError("No available vision-capable model matches the configured policy")

    with pytest.raises(ProviderError) as exc_info:
        asyncio.run(audit_service._preflight_visual_model(SimpleNamespace(visual_cache_identity=missing_vision), lib_dir, {}))
    assert exc_info.value.code == "vision_model_not_configured"
    assert exc_info.value.status_code == 400

    # Text-only execution plan (llm_visual == 0) must not be blocked
    (lib_dir / "rules" / "selected" / "execution_plan.json").write_text(
        json.dumps({"summary": {"total_rules": 10, "llm_visual": 0}}),
        encoding="utf-8",
    )
    asyncio.run(audit_service._preflight_visual_model(SimpleNamespace(visual_cache_identity=missing_vision), lib_dir, {}))

    # Bound vision model passes cleanly
    async def ready_vision(*, skill_id: str) -> str:
        return "vision-digest-ok"

    (lib_dir / "rules" / "selected" / "execution_plan.json").write_text(
        json.dumps({"summary": {"total_rules": 10, "llm_visual": 2}}),
        encoding="utf-8",
    )
    asyncio.run(audit_service._preflight_visual_model(SimpleNamespace(visual_cache_identity=ready_vision), lib_dir, {}))


def test_start_audit_fast_paths_binding_check_rule_pack_and_visual_pdf_cache(tmp_path, monkeypatch):
    """Lightweight binding check skips visual_cache_identity, rule_pack caches by sha/sheets, and docx PDF caches by sha."""
    import asyncio
    import importlib
    from types import SimpleNamespace
    import pymupdf
    import pytest

    prov_root = Path(__file__).resolve().parents[1]
    for p in (str(prov_root), str(prov_root / "api"), str(prov_root / "skills" / "audit-report" / "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    audit_service = importlib.import_module("audit_service")
    standards_service = importlib.import_module("standards_service")
    audit_preparation = importlib.import_module("audit_preparation")
    selected_rules = importlib.import_module("selected_rules")

    # 1. check_model_binding is preferred over visual_cache_identity
    lib_dir = tmp_path / "library"
    (lib_dir / "rules" / "selected").mkdir(parents=True)
    (lib_dir / "rules" / "selected" / "execution_plan.json").write_text(
        json.dumps({"summary": {"total_rules": 4, "llm_visual": 1}}),
        encoding="utf-8",
    )
    seen_caps: list[dict] = []

    async def fast_check(*, skill_id: str = "", required_capabilities=None) -> bool:
        seen_caps.append(dict(required_capabilities or {}))
        return True

    async def should_not_call(**_kwargs) -> str:
        raise AssertionError("visual_cache_identity should not run when check_model_binding is present")

    asyncio.run(
        audit_service._preflight_visual_model(
            SimpleNamespace(check_model_binding=fast_check, visual_cache_identity=should_not_call),
            lib_dir,
            {},
        )
    )
    assert seen_caps == [{"vision": True}]

    # 2. Single-document rule_pack cache hits on matching sha + sheets and invalidates on change
    rule_src = tmp_path / "rules.xlsx"
    rule_src.write_bytes(b"v1")
    cache_file = tmp_path / "preprocessed" / "rule_pack.json"
    build_calls = 0

    def fake_build(docs):
        nonlocal build_calls
        build_calls += 1
        return {"pack": "role-selected", "version": "1.0.0", "rules": [{"id": "R01", "title": "t", "requirement": "r"}]}

    monkeypatch.setattr(selected_rules, "build_selected_rule_pack", fake_build)
    doc_entry = {
        "document_id": "std-1",
        "file_name": "rules.xlsx",
        "path": rule_src,
        "sha256": "aaa111",
        "rule_sheets": ["Sheet1"],
        "pack_cache_path": str(cache_file),
    }
    standards_service._snapshot_selected_rules(tmp_path / "snap1", [doc_entry])
    standards_service._snapshot_selected_rules(tmp_path / "snap2", [doc_entry])
    assert build_calls == 1
    standards_service._snapshot_selected_rules(tmp_path / "snap3", [{**doc_entry, "rule_sheets": ["Sheet2"]}])
    assert build_calls == 2
    standards_service._snapshot_selected_rules(tmp_path / "snap4", [{**doc_entry, "sha256": "bbb222"}])
    assert build_calls == 3

    # 3. prepare_visual_pdf caches docx conversion by source_sha256
    docx_src = tmp_path / "report.docx"
    docx_src.write_bytes(b"docx-v1")
    cache_dir = tmp_path / "visual-source-cache"
    conv_calls = 0
    extract_report = importlib.import_module("extract_report")

    def fake_convert(_src, out_dir, _fmt):
        nonlocal conv_calls
        conv_calls += 1
        out_pdf = Path(out_dir) / "converted.pdf"
        doc = pymupdf.open()
        doc.new_page()
        doc.save(out_pdf)
        doc.close()
        return out_pdf, "fake"

    monkeypatch.setattr(extract_report, "convert_office", fake_convert)
    first = audit_preparation.prepare_visual_pdf(docx_src, cache_dir)
    second = audit_preparation.prepare_visual_pdf(docx_src, cache_dir)
    assert conv_calls == 1
    assert first["cached"] is False and second["cached"] is True and second["page_count"] == 1
    docx_src.write_bytes(b"docx-v2")
    third = audit_preparation.prepare_visual_pdf(docx_src, cache_dir)
    assert conv_calls == 2 and third["cached"] is False


def test_interleaved_chunk_project_splits_and_single_pass_docx_prepare(tmp_path, monkeypatch):
    """Interleaved projects split deterministically into -partN; unclassified gaps fail; docx converts only once."""
    import importlib
    import pymupdf
    import pytest

    prov_root = Path(__file__).resolve().parents[1]
    scripts_dir = str(prov_root / "skills" / "audit-report" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    audit_workflow = importlib.import_module("audit_workflow")
    audit_preparation = importlib.import_module("audit_preparation")
    extract_report = importlib.import_module("extract_report")

    # 1. Exact GDTSQ2502519C01C interleaved pattern (6.2 visual pages sit between 6.13 p31 and p43)
    chunk1 = [
        {"id": "6.13-五点功能", "title": "五点功能", "page_start": 31, "page_end": 31, "start_quote": "6.13"},
        {"id": "6.2-目视检查", "title": "目视检查", "page_start": 32, "page_end": 32, "start_quote": "6.2"},
    ]
    chunk2 = [
        {"id": "6.2-目视检查", "title": "目视检查", "page_start": 33, "page_end": 42},
        {"id": "6.13-五点功能", "title": "五点功能", "page_start": 43, "page_end": 43},
    ]
    norm_chunks, ids, bounds, splits = audit_workflow.resolve_chunk_project_bounds([chunk1, chunk2])
    assert ids == {"6.13-五点功能", "6.13-五点功能-part2", "6.2-目视检查"}
    assert bounds == {
        "6.13-五点功能": [31, 31],
        "6.2-目视检查": [32, 42],
        "6.13-五点功能-part2": [43, 43],
    }
    assert norm_chunks[1][1]["id"] == "6.13-五点功能-part2"
    assert len(splits) == 1 and splits[0]["original_id"] == "6.13-五点功能"

    # Unclassified gap page (page 11 missing from all projects) is still strictly rejected
    with pytest.raises(ValueError, match="project P have a gap"):
        audit_workflow.resolve_chunk_project_bounds([[
            {"id": "P", "title": "P", "page_start": 1, "page_end": 10},
            {"id": "P", "title": "P", "page_start": 12, "page_end": 20},
        ]])

    # 2. prepare_report + prepare_visual_pdf sharing visual_cache_dir convert DOCX strictly once
    docx_src = tmp_path / "sample.docx"
    docx_src.write_bytes(b"fake-docx")
    vis_cache = tmp_path / "visual-source-cache"
    prep_dir = tmp_path / "prepared"
    conv_calls = 0

    def fake_convert(_src, out_dir, _fmt):
        nonlocal conv_calls
        conv_calls += 1
        out_pdf = Path(out_dir) / "sample.pdf"
        doc = pymupdf.open()
        doc.new_page()
        doc.new_page()
        doc.new_page()
        doc.save(out_pdf)
        doc.close()
        return out_pdf, ""

    monkeypatch.setattr(extract_report, "convert_office", fake_convert)
    prep = audit_preparation.prepare_report(docx_src, prep_dir, visual_cache_dir=vis_cache)
    vis = audit_preparation.prepare_visual_pdf(docx_src, vis_cache)
    assert conv_calls == 1
    assert prep["single_pass_pdf_redaction"] is True
    assert prep["prepared_page_count"] == vis["page_count"] == 3
    assert vis["cached"] is True


def test_date_chain_operator_extracts_bilingual_multiline_ranges_and_overlaps() -> None:
    report_text = (
        "## Page 1\n"
        "收样日期\nSamples received date\n2025-01-18\n"
        "检测日期\nTest date\n2025-01-22~2025-03-20\n"
        "签发日期/ Issue Date\n2025-03-28\n"
        "## Page 41\n"
        "2.4.5 检测日期Test Date:\n2025-01-21~2025-03-17\n"
        "## Page 54\n"
        "2.5.5 检测日期Test Date:\n2025-01-22~2025-03-20\n"
        "## Page 58\n"
        "2.6.5 检测日期Test Date:\n2025-01-23~2025-03-20\n"
    )
    payload, md = audit_operators.run_active_operators(
        report_text, 58, [], active_operators=["date_chain_check"],
    )
    op = payload["operators"]["date_chain_check"]
    labels = [d["label"] for d in op["dates"]]
    assert "收样日期" in labels
    assert "签发日期" in labels
    assert labels.count("检测日期") == 4
    assert op["has_project_dates"] is True
    assert op["project_date_count"] == 3
    assert any("2025-01-21~2025-03-17" in c for c in op["conflicts"])
    assert any("Page 54" in o and "Page 58" in o for o in op["overlaps"])
    assert "项目检测日期重合（>1天）" in md
    assert "已检出 3 处分项检测日期" in md


def test_date_chain_operator_handles_no_project_dates_layouts_inversions_and_exact_overlaps() -> None:
    # 1. Report with NO project test dates -> has_project_dates is False & markdown states skip/not-executed
    no_proj_text = (
        "## Page 1\n收样日期 2026-05-01\n签发日期 2026-05-10\n"
        "## Page 5\n3.1 检测项目：外观检查\n结果：合格\n"
    )
    payload_no, md_no = audit_operators.run_active_operators(
        no_proj_text, 5, [], active_operators=["date_chain_check"],
    )
    op_no = payload_no["operators"]["date_chain_check"]
    assert op_no["has_project_dates"] is False
    assert op_no["project_date_count"] == 0
    assert op_no["conflicts"] == []
    assert op_no["overlaps"] == []
    assert "未在检测项目正文中检出分项检测日期" in md_no

    # 2. Clean 3-project report with single-day boundary handoff (<=1 day) -> ZERO false conflicts/overlaps
    clean_text = (
        "## Page 1\n收样日期 2026-10-13\n检测日期 2026-10-22~2026-11-21\n"
        "## Page 8\n检测日期 2026-10-22~2026-10-24\n"
        "## Page 15\n检测日期 2026-10-24~2026-10-26\n"
        "## Page 22\n检测日期 2026-10-30~2026-11-21\n"
    )
    payload_clean, _ = audit_operators.run_active_operators(
        clean_text, 22, [], active_operators=["date_chain_check"],
    )
    op_clean = payload_clean["operators"]["date_chain_check"]
    assert op_clean["has_project_dates"] is True
    assert op_clean["project_date_count"] == 3
    assert op_clean["conflicts"] == []
    assert op_clean["inversions"] == []
    assert op_clean["overlaps"] == []

    # 3. 2-calendar-day overlap (10-24 and 10-25) & end_date > sign_date inversion
    overlap_inv_text = (
        "## Page 1\n收样日期 2024-11-19\n检测日期 2024-11-20~2025-03-07\n签发日期 2025-03-13\n"
        "## Page 10\n检测日期 2024-11-20~2024-11-25\n"
        "## Page 20\n检测日期 2024-11-24~2025-12-22\n"
    )
    payload_ov, _ = audit_operators.run_active_operators(
        overlap_inv_text, 20, [], active_operators=["date_chain_check"],
    )
    op_ov = payload_ov["operators"]["date_chain_check"]
    assert any("重合 2 天" in o for o in op_ov["overlaps"])
    assert any("2025-12-22" in inv and "2025-03-13" in inv for inv in op_ov["inversions"])

    # 4. Side-by-side 2-column cover + wrapped spaced label with line-above value (GDTS-RD-038-07)
    layout_text = (
        "## Page 1\n"
        "生产日期                                      2026-04-20\n"
        "                                          2026-05-11\n"
        "来样日期\n"
        "                                          2026-05-12\n"
        "检测日期\n"
        "收样日期                                                        签发日期\n"
        "                  2026-05-11                                        2026-05-15\n"
        "## Page 5\n"
        "                      2025-05-12\n"
        "3.1.5   检   测    日\n"
        "        期：\n"
    )
    payload_ly, _ = audit_operators.run_active_operators(
        layout_text, 5, [], active_operators=["date_chain_check"],
    )
    op_ly = payload_ly["operators"]["date_chain_check"]
    by_pair = {(d["page"], d["label"]): d["date"] for d in op_ly["dates"]}
    assert by_pair[(1, "生产日期")] == "2026-04-20"
    assert by_pair[(1, "来样日期")] == "2026-05-11"
    assert by_pair[(1, "检测日期")] == "2026-05-12"
    assert by_pair[(1, "签发日期")] == "2026-05-15"
    assert by_pair[(5, "检测日期")] == "2025-05-12"
    assert op_ly["has_project_dates"] is True
    assert op_ly["conflicts"]
    assert op_ly["inversions"]

    # 5. Prompts explicitly enforce project-date presence rule
    refs_dir = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "references"
    for rel in ("prompts/project.md", "audit-cross-review.md", "prompts/summary.md"):
        txt = (refs_dir / rel).read_text(encoding="utf-8")
        assert "未执行审核" in txt
        assert "重合自然日数≥2天" in txt or "重合超过一天" in txt


def test_summary_render_does_not_duplicate_already_cited_pending_finding_rationale() -> None:
    import render_report

    ruleset = _dummy_ruleset()
    decision = {
        "schema_version": 1,
        "report_no": "GDTSQ2504004A03",
        "overall_verdict": "待复核",
        "candidate_dispositions": [{
            "candidate_id": "F-009-004",
            "final_id": "F-009-004",
            "rule_id": "R04",
            "disposition": "review",
            "severity": None,
            "pages": [58],
            "summary": "日期区间重合待核实",
            "rationale": "已核对三项目日期重合超过1天，需补充排程记录。",
            "evidence_ids": [],
        }],
        "new_global_findings": [],
        "rule_verdicts": [
            {"rule_id": "R04", "outcome": "REVIEW",
             "reason": "三项目日期重合超过1天，尚待核实（F-009-004）。", "evidence_ids": []},
            {"rule_id": "R07", "outcome": "NA", "reason": "不适用", "evidence_ids": []},
            {"rule_id": "R09", "outcome": "NA", "reason": "不适用", "evidence_ids": []},
            {"rule_id": "R18", "outcome": "NA", "reason": "不适用", "evidence_ids": []},
        ],
    }
    rendered = audit_summary_render.render_summary_from_decision(
        decision,
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=[],
        cross_review="",
        evidence_catalog={},
        expected_candidate_ids={"F-009-004"},
        report_meta={"file_name": "sample.pdf", "report_no": "GDTSQ2504004A03"},
    )
    sec3 = rendered.split("## 3. 检查详情", 1)[1].split("```summary_provenance", 1)[0]
    r04_row = next(line for line in sec3.splitlines() if line.startswith("| R04 |"))
    assert r04_row.count("F-009-004") == 1
    prepared = render_report.prepare_publication_markdown(rendered.split("```summary_provenance", 1)[0])
    pub_r04 = next(line for line in prepared.splitlines() if line.startswith("| R04 |"))
    assert "| 证据不足 | 无 |" in pub_r04
    assert pub_r04.count("F-009-004") == 1
    assert pub_r04.endswith("建议更新文档之后重新进行审核。 |")
    assert render_report.prepare_publication_markdown(prepared) == prepared


def test_provenance_bridges_interior_blank_lines_and_normalizes_missing_rule_evidence() -> None:
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    m07_text = "\n".join([
        "### Page 22",             # L1 (exposed)
        "",                        # L2 (blank interior gap)
        "- 照片下标与结果表一致",  # L3 (exposed)
        "   ",                     # L4 (whitespace interior gap)
        "- 未见时间戳水印",        # L5 (exposed)
        "UNEXPOSED SECRET LINE",   # L6 (non-blank unexposed)
        "- Page 23 观察",          # L7 (exposed)
        "",                        # L8 (trailing unexposed blank)
    ])
    store = EvidenceStore(
        report_text="## Page 1\n报告编号 GDTSQ2504004A03\n",
        page_count=1,
        materials=[{"reference_id": "M07", "filename": "visual.md", "kind": "visual", "content": m07_text}],
    )
    stage = StageEvidence("project-review:2.2", store)
    stage.expose("REPORT", 1, 2, "eager")
    stage.expose("M07", 1, 1, "eager")
    stage.expose("M07", 3, 3, "eager")
    stage.expose("M07", 5, 5, "eager")
    stage.expose("M07", 7, 7, "eager")

    # Bridges interior blank/whitespace-only lines (L2, L4) between exposed lines
    assert stage._is_exposed("M07", 1, 5) is True
    assert stage._is_exposed("M07", 1, 3) is True
    assert stage._is_exposed("M07", 3, 5) is True
    # Strictly rejects non-blank unexposed gap (L6), leading blank (L2), trailing unexposed blank (L8)
    assert stage._is_exposed("M07", 5, 7) is False
    assert stage._is_exposed("M07", 1, 7) is False
    assert stage._is_exposed("M07", 2, 3) is False
    assert stage._is_exposed("M07", 7, 8) is False

    # Safe normalization fixes omitted evidence on N/A rule & single-dict evidence without weakening PASS/FAIL
    raw_contract = (
        "正文内容\n\n```audit_contract\n"
        + json.dumps({
            "schema_version": 1,
            "rules": [
                {"rule_id": "R31", "evidence": {"reference_id": "M07", "line_start": 1, "line_end": 5}, "reason": "未见AI水印"},
                {"rule_id": "R46", "reason": "未提交项目附件，规则前提不成立"},
            ],
            "materials": [
                {"reference_id": "M07", "status": "used", "rule_ids": "R31",
                 "evidence": {"reference_id": "M07", "line_start": 1, "line_end": 5}, "reason": "视觉记录核对"},
            ],
            "facts": [],
            "facts_reason": "无跨项目事实",
        }, ensure_ascii=False)
        + "\n```"
    )
    normalized = audit_workflow._normalize_contract_json_safe(raw_contract, "audit_contract")
    _, contract, errors = stage.validate_contract(
        normalized,
        rule_ids=["R31", "R46"],
        material_ids=["M07"],
        rule_results={"R31": "通过", "R46": "不适用"},
    )
    assert contract is not None
    assert errors == []

    # PASS rule with omitted evidence MUST still fail validate_contract
    _, _, pass_errors = stage.validate_contract(
        normalized,
        rule_ids=["R31", "R46"],
        material_ids=["M07"],
        rule_results={"R31": "通过", "R46": "通过"},
    )
    assert any("rule:R46: PASS requires evidence" in e for e in pass_errors)

    # Progress UI must not render confusing '已修复' badge on project/group chips
    app_js = (Path(__file__).resolve().parents[1] / "ui" / "app.js").read_text(encoding="utf-8")
    assert "progressRepairedTag" not in app_js.split("const repTag =", 1)[1].splitlines()[0]
    assert "progress-rules-details" in app_js


def test_progress_stage1_parsed_rules_and_stage6_individual_precheck_chips(tmp_path) -> None:
    import importlib
    from types import SimpleNamespace

    provider_root = Path(__file__).resolve().parents[1]
    if str(provider_root) not in sys.path:
        sys.path.insert(0, str(provider_root))
    handlers = importlib.import_module("api.handlers")

    doc_id = "doc-rules-ui"
    attempt_id = "att-rules-ui"
    doc_dir = tmp_path / "reports" / "default" / "u1" / "documents" / doc_id
    run_dir = doc_dir / "runs" / attempt_id
    (run_dir / "library" / "rules" / "selected").mkdir(parents=True)
    (run_dir / "library" / "audit-library-snapshot.json").write_text(json.dumps({
        "materials": [
            {"reference_id": "M01", "filename": "AI报告审核规则_final.xlsx", "kind": "audit_rules"},
            {"reference_id": "M02", "filename": "2026设备台账.xlsx", "kind": "ledger"},
        ],
        "audit_started_at": "2026-12-13T10:00:00+00:00",
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "library" / "rules" / "selected" / "pack.json").write_text(json.dumps({
        "rules": [
            {"id": "R01", "title": "页码连续完整（来源：AI报告审核规则_final.xlsx；原编号：1）",
             "source_title": "页码连续完整", "severity": "C",
             "source_document_name": "AI报告审核规则_final.xlsx", "source_rule_id": "1",
             "source_fields": {"审核模块": "页码"}},
            {"id": "R09", "title": "日期的逻辑性（来源：AI报告审核规则_final.xlsx；原编号：9）",
             "source_title": "日期的逻辑性", "severity": "B",
             "source_document_name": "AI报告审核规则_final.xlsx", "source_rule_id": "9",
             "source_fields": {"审核模块": "时间逻辑"}},
            {"id": "R05", "title": "样品编号与照片一致", "source_title": "样品编号与照片一致", "severity": "A",
             "source_document_name": "AI报告审核规则_final.xlsx", "source_rule_id": "5",
             "source_fields": {"审核模块": "样品编号"}},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "library" / "rules" / "selected" / "execution_plan.json").write_text(json.dumps({
        "summary": {"total_rules": 3, "code_precheck_llm_review": 2, "code_direct": 0, "llm_semantic": 0, "llm_visual": 1},
        "rules": [
            {"rule_id": "R01", "audit_track": "code_precheck_llm_review", "operators": [{"name": "page_continuity_check"}]},
            {"rule_id": "R09", "audit_track": "code_precheck_llm_review", "operators": [{"name": "date_chain_check"}]},
            {"rule_id": "R05", "audit_track": "llm_visual", "operators": []},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "precheck-facts.json").write_text(json.dumps({
        "operators": {
            "page_continuity_check": {"summary": "共 10 页连续完整"},
            "date_chain_check": {"summary": "已抽取 4 个日期，顺序递增"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "workflow.json").write_text(json.dumps({
        "status": "complete",
        "page_count": 10,
        "precheck": {"status": "complete", "duration_seconds": 0.15, "active_operators": ["page_continuity_check", "date_chain_check"]},
        "summary": {"status": "complete", "mode": "local_single_project_fast_path"},
        "projects": [],
        "requests": [],
    }, ensure_ascii=False), encoding="utf-8")

    ctx = SimpleNamespace(host=SimpleNamespace(data_dir=tmp_path), user_id="u1", tenant_id="default")
    orig_dir, orig_root = handlers._document_dir, handlers.report_data_dir
    orig_exists, orig_read = handlers._owned_file_exists, handlers._read_owned_file
    try:
        handlers.report_data_dir = lambda _h: tmp_path
        handlers._document_dir = lambda _c, _id, *_a: doc_dir
        handlers._owned_file_exists = lambda _c, p: Path(p).is_file()
        handlers._read_owned_file = lambda _c, p: (Path(p).read_bytes(), Path(p))
        doc = {
            "id": doc_id, "file_name": "sample.pdf", "status": "completed", "progress": 100,
            "pages": 10, "snapshot_attempt_id": attempt_id,
            "created_at": "2026-12-13T10:00:00+00:00", "updated_at": "2026-12-13T10:01:00+00:00",
        }
        payload = handlers._build_document_progress_payload(ctx, doc)
        by_key = {s["key"]: s for s in payload["stages"]}
        snap = by_key["snapshot"]
        assert "AI报告审核规则_final.xlsx" in snap["detail"]
        assert "解析 3 条规则" in snap["detail"]
        assert len(snap["parsed_rules"]) == 3
        assert snap["parsed_rules"][0]["module"] == "页码"
        assert snap["parsed_rules"][0]["track_label"] == "自动预检"
        assert snap["parsed_rules"][2]["track_label"] == "图像审核"

        pre = by_key["precheck"]
        assert "覆盖 2 条规则" in pre["detail"]
        assert [it["id"] for it in pre["items"]] == ["页码连续性核对", "日期与时间链核对"]
        assert pre["items"][1]["rule_ids"] == ["R09"]
        assert "R09" in pre["items"][1]["title"]
        assert "单项目本地快速汇总完成" in by_key["summary_delivery"]["detail"]
    finally:
        handlers._document_dir, handlers.report_data_dir = orig_dir, orig_root
        handlers._owned_file_exists, handlers._read_owned_file = orig_exists, orig_read


def test_summary_plan_a_b_c_delta_preaggregate_compact_and_local_single_project() -> None:
    import audit_project_prompts

    ruleset = _dummy_ruleset()
    ruleset.packs = []
    ruleset.disabled_packs = []
    ruleset.enabled_packs = []
    proj1_md = (
        "## 规则核查\n"
        "| 规则号 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- |\n"
        "| R04 | 不通过 | 第3页样品编号前缀与报告编号不符，见 F-001-001 |\n"
        "| R07 | 通过 | 第3页检测标准 Q/JLY J7110335D-2025 与标准库一致 |\n"
        "| R09 | 通过 | 第1、3页日期均为 2026 年，无年份笔误 |\n"
        "| R18 | 不适用 | 本项目未要求温湿度记录 |\n\n"
        "## 项目问题\n\n"
        "### F-001-001 [A] 样品编号前7位与报告编号不一致（R04）\n\n"
        "- **规则号**：`R04`\n"
        "- **页码**：第 3 页\n"
        "- **证据类型**：`文字`\n"
        "- **位置**：第3页样品信息表\n"
        "- **原文上下文**：\n"
        "  - 前文：「样品信息」\n"
        "  - 问题处：「样品编号 2603143A-01001 与报告编号 GDTSQ2602143A01C 不一致」\n"
        "  - 后文：「检验结果」\n"
        "- **对照依据**：第1页报告编号 GDTSQ2602143A01C\n"
        "- **证据区域**：无\n"
        "- **对照证据区域**：无\n"
        "- **不规范说明**：样品编号前7位为 2603143，与报告编号数字段 2602143 第4位不同。\n"
        "- **影响**：样品溯源不一致。\n"
        "- **整改建议**：核对原始委托单并更正样品编号。\n\n"
        "## 跨项目核查事实索引\n"
        "- 超大事实索引内容：此处在汇总阶段应被裁剪避免输入膨胀。\n"
    )
    reviews = [{"project_id": "2.1", "project_index": 1, "markdown": proj1_md}]
    catalog = {
        "EV-r04": {"reference_id": "REPORT", "content_sha256": "h1", "line_start": 10, "line_end": 12, "rule_ids": ["R04"], "scope": "project"},
        "EV-r07": {"reference_id": "REPORT", "content_sha256": "h1", "line_start": 20, "line_end": 22, "rule_ids": ["R07"], "scope": "project"},
        "EV-r09": {"reference_id": "REPORT", "content_sha256": "h1", "line_start": 1, "line_end": 5, "rule_ids": ["R09"], "scope": "project"},
    }

    # Plan B: unanimous PASS/NA rules pre-aggregated locally; finding rule R04 stays contested
    pre_resolved, contested = audit_summary_render.pre_aggregate_unanimous_rules(
        active_rules=ruleset, reviews=reviews, cross_review="", evidence_catalog=catalog,
    )
    assert set(pre_resolved.keys()) == {"R07", "R09", "R18"}
    assert pre_resolved["R07"]["outcome"] == "PASS"
    assert pre_resolved["R18"]["outcome"] == "NA"
    assert contested == ["R04"]

    # Plan B: compact_markdown_for_summary strips fact index and collapses unanimous rows, keeps finding verbatim
    compacted = audit_summary_render.compact_markdown_for_summary(proj1_md, set(pre_resolved.keys()))
    assert "跨项目核查事实索引" not in compacted
    assert "### F-001-001" in compacted
    assert "| R04 |" in compacted
    assert "| R07 |" not in compacted
    assert "本表其余 3 条无争议规则已由本地预汇总" in compacted

    # Plan B: compact summary prompt omits full report template & injects pre-resolved summary
    compact_prompt = audit_project_prompts.build_summary_prompt(
        "", [], 3, reviews, ruleset=ruleset,
        compact_decision_mode=True, pre_resolved_rules=pre_resolved,
    )
    assert "已由本地预汇总的无争议规则" in compact_prompt
    assert "跨项目核查事实索引" not in compact_prompt
    assert "本轮 `rule_verdicts` 必审规则列表（共 1 条）" in compact_prompt

    # Plan A: minimal delta decision (ONLY candidate_id + disposition, omit pre-resolved rules)
    delta_decision = {
        "schema_version": 1,
        "report_no": "GDTSQ2602143A01C",
        "overall_verdict": "不通过",
        "candidate_dispositions": [
            {"candidate_id": "F-001-001", "disposition": "confirmed"},
        ],
        "new_global_findings": [],
        "rule_verdicts": [
            {"rule_id": "R04", "outcome": "FAIL", "reason": "样品编号前7位与报告编号不一致。"},
        ],
    }
    rendered = audit_summary_render.render_summary_from_decision(
        delta_decision,
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=reviews,
        cross_review="",
        evidence_catalog=catalog,
        expected_candidate_ids={"F-001-001"},
        pre_resolved_rules=pre_resolved,
        report_meta={"file_name": "sample.pdf"},
    )
    # Full upstream prose & severity & evidence inherited cleanly!
    assert "### F-001-001 [A] 样品编号前7位与报告编号不一致（R04）" in rendered
    assert "样品编号前7位为 2603143" in rendered
    assert "| R07 |" in rendered and "| 通过 |" in rendered
    assert "| R18 |" in rendered and "| 不适用 |" in rendered
    assert "EV-r04" in rendered and "EV-r07" in rendered

    # Plan C: clean single-project report builds deterministic local decision without LLM
    local_dec = audit_summary_render.build_local_single_project_decision(
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=reviews,
        cross_review="",
        cross_finding_ids=set(),
        evidence_catalog=catalog,
        report_no="GDTSQ2602143A01C",
    )
    assert local_dec is not None
    assert local_dec["overall_verdict"] == "不通过"
    assert len(local_dec["candidate_dispositions"]) == 1
    assert len(local_dec["rule_verdicts"]) == 4

    # Plan C safety guard: multi-project or cross findings MUST return None (defer to LLM)
    assert audit_summary_render.build_local_single_project_decision(
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=reviews + [{"project_id": "2.2", "project_index": 2, "markdown": proj1_md}],
        cross_review="",
        cross_finding_ids=set(),
        evidence_catalog=catalog,
    ) is None
    assert audit_summary_render.build_local_single_project_decision(
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=reviews,
        cross_review="",
        cross_finding_ids={"F-009-001"},
        evidence_catalog=catalog,
    ) is None


def test_deterministic_standard_equipment_cross_checks_and_lean_cross_planner() -> None:
    import audit_cross_groups

    report_text = (
        "## Page 1\n报告编号 GDTSQ2611001A01C\n收样日期 2026-10-28\n检测日期 2026-11-01~2026-11-20\n"
        "## Page 6\n2.1 湿热试验\n检测标准：Q/JLY J7110192F-2024\n检测日期 2026-11-01~2026-11-20\n"
        "DTS-SM-033 高低温箱 RTH-100 2026-11-10\nDTS-SM-115 恒温箱 2027-06-01\n"
        "## Page 15\n2.2 热老化试验\n检测标准：Q/JLY J7110192F\n检测日期 2026-11-05~2026-11-18\n"
        "DTS-SM-115 恒温箱 2027-06-01\n"
    )
    payload, md = audit_operators.run_active_operators(
        report_text, 15, [],
        active_operators=["date_chain_check", "standard_consistency_check", "equipment_date_conflict_check"],
    )
    std_op = payload["operators"]["standard_consistency_check"]
    assert len(std_op["inconsistencies"]) == 1
    assert "Q/JLY J7110192F-2024" in std_op["summary"] and "Q/JLY J7110192F" in std_op["summary"]

    eq_op = payload["operators"]["equipment_date_conflict_check"]
    assert any("DTS-SM-033" in v and "2026-11-10" in v for v in eq_op["validity_violations"])
    assert any("DTS-SM-115" in c and "重合 14 天" in c for c in eq_op["overlap_conflicts"])

    records = [
        {"id": "2.1", "page_start": 6, "page_end": 14},
        {"id": "2.2", "page_start": 15, "page_end": 15},
    ]
    post_payload, post_md = audit_operators.run_post_project_cross_checks(records, [], payload, report_text)
    assert any("项目 2.1" in x and "项目 2.2" in x and "重合 14 天" in x for x in post_payload["date_overlaps"])
    assert any("DTS-SM-115" in x and "项目 2.1" in x and "项目 2.2" in x for x in post_payload["equipment_overlaps"])
    assert any("DTS-SM-033" in x and "2026-11-10" in x for x in post_payload["calibration_violations"])
    assert "跨项目检测日期重合" in post_md and "重合日期重复使用同编号设备" in post_md

    # Dynamic rule scope classification & lean cross-group planner (no hardcoded rule IDs)
    sample_rules = {
        "R01": {"title": "页码连续完整", "fail_when": "页码不连续，页眉或页脚总页码不一致"},
        "R03": {"title": "报告编号唯一性", "fail_when": "页眉正文各部分报告编号不一致"},
        "R08": {"title": "检测标准的一致性", "fail_when": "相同检测标准在正文不同位置写法不一致"},
        "R12": {"title": "日期冲突", "fail_when": "顺序试验中相同测试序列检测日期出现了一天以上的重合"},
        "R19": {"title": "设备信息与设备台账的一致性", "fail_when": "与提供的设备台账信息一致"},
        "R21": {"title": "设备校准有效期核查", "fail_when": "单项测试中的设备校准有效期不能覆盖到检测日期范围"},
        "R22": {"title": "设备信息的重复性检查", "fail_when": "在有重合的检测日期时段内使用了相同编号的设备"},
        "R35": {"title": "相同信息一致性核查", "fail_when": "报告中重复出现的内容信息需一致"},
        "R43": {"title": "数据计算结果验证", "fail_when": "色差计算错误"},
        "R46": {"title": "多份文档交叉验证", "fail_when": "同时上传的试验大纲、委托单等交叉比对"},
        "C99": {"title": "客户自定义特殊条款", "fail_when": "需符合客户自定义质量要求"},
    }
    facts = [
        {"project_id": "2.1", "id": "F1", "rule_ids": ["R12", "R21"]},
        {"project_id": "2.2", "id": "F2", "rule_ids": ["R12", "R22"]},
    ]
    plan, errs = audit_cross_groups.build_lean_cross_group_plan(
        ["2.1", "2.2"], facts, list(sample_rules.keys()), [1, 2, 3],
        rules_map=sample_rules, has_report_attachments=False, has_standard_library=True,
    )
    assert errs == []
    disp_map = {d["rule_id"]: d["disposition"] for d in plan["rule_dispositions"]}
    # Pure single-project rules (R19, R21, R43) and no-attachment R46 are pruned to project_only!
    for rid in ("R19", "R21", "R43", "R46"):
        assert disp_map[rid] == "project_only"
    # Public/cross rules + unknown custom C99 stay in active groups
    for rid in ("R01", "R03", "R08", "R12", "R22", "R35", "C99"):
        assert disp_map[rid] == "cross"
    grouped_rules = {rid for g in plan["groups"] for rid in g["rule_ids"]}
    assert grouped_rules == {"R01", "R03", "R08", "R12", "R22", "R35", "C99"}
    assert len(plan["groups"]) == 1  # <= 12 active rules -> 1 lean group!
    # Fact link to pruned project_only R21 is cleanly recorded in excluded_fact_rules
    assert any(e["rule_id"] == "R21" for e in plan["excluded_fact_rules"])

    # Large multi-project reports (>= 8 projects or >= 40 facts) split into smaller parallel groups (<=6 public, <=5 cross)
    large_rules = {
        **{f"P{i:02d}": {"title": f"页码完整与目录核查 {i}", "fail_when": "目录章节号跳号"} for i in range(1, 13)},
        **{f"X{i:02d}": {"title": f"跨项目相同信息一致性 {i}", "fail_when": "不同位置写法不一致"} for i in range(1, 11)},
    }
    large_projects = [f"6.{i}" for i in range(1, 13)]
    large_facts = [{"project_id": f"6.{(i % 12) + 1}", "id": f"F{i}", "rule_ids": [f"X{(i % 10) + 1:02d}"]} for i in range(50)]
    large_plan, large_errs = audit_cross_groups.build_lean_cross_group_plan(
        large_projects, large_facts, list(large_rules.keys()), [1, 2, 3, 4],
        rules_map=large_rules, has_report_attachments=False, has_standard_library=True,
    )
    assert large_errs == []
    assert len(large_plan["groups"]) == 4  # 12 public -> 2x6, 10 cross -> 2x5
    assert all(len(g["rule_ids"]) <= 6 for g in large_plan["groups"])

    # Also verify compact_markdown_for_summary strips ### 核查依据 and ### 跨项目核查事实索引
    md_with_h3 = (
        "## 项目 2.1\n\n### 核查依据\n超长核查依据草稿...\n\n"
        "### 规则核查\n| 规则号 | 结果 | 证据位置/说明 |\n| --- | --- | --- |\n"
        "| R01 | 通过 | ok |\n| R12 | 不通过 | 重合 |\n\n"
        "### 项目问题\n\n### F-001-001 [A] 日期重合（R12）\n正文保留。\n\n"
        "### 跨项目核查事实索引\n超长事实索引...\n"
    )
    slim = audit_summary_render.compact_markdown_for_summary(md_with_h3, {"R01"})
    assert "超长核查依据草稿" not in slim
    assert "超长事实索引" not in slim
    assert "### F-001-001 [A] 日期重合（R12）" in slim
    assert "| R12 |" in slim and "| R01 |" not in slim


def test_summary_render_deduplicates_rule_suffixes_and_project_prompt_guards_cross_search() -> None:
    import audit_summary_render
    from types import SimpleNamespace

    ruleset = SimpleNamespace(
        selection_mode="authorized",
        ids=["R09", "R10", "R12", "R19"],
        rules={
            "R09": {"module": "日期", "title": "日期逻辑", "severity": "B"},
            "R10": {"module": "日期", "title": "日期逻辑性", "severity": "A"},
            "R12": {"module": "日期", "title": "日期冲突", "severity": "A"},
            "R19": {"module": "设备", "title": "设备台账一致", "severity": "B"},
        },
    )
    proj_md = (
        "## 项目 2.1\n\n### 项目问题\n\n"
        "### F-001-001 [A] 2.1 检测日期与同报告其他检测项目重合（R12）\n"
        "- **规则号**：R12\n- **等级**：A\n- **页码**：第 6 页\n- **证据类型**：文字\n"
        "- **位置**：检测日期\n- **原文上下文**：\n  - 问题处：「2025-01-22~2025-02-20」\n"
        "- **对照依据**：重合\n- **证据区域**：无\n- **对照证据区域**：无\n\n"
        "### F-001-002 [B] 分项检测日期起始早于封面日期（R09）\n"
        "- **规则号**：R09\n- **等级**：B\n- **页码**：第 6 页\n- **证据类型**：文字\n"
        "- **位置**：检测日期\n- **原文上下文**：\n  - 问题处：「2025-01-19」\n"
        "- **对照依据**：封面日期\n- **证据区域**：无\n- **对照证据区域**：无\n\n"
        "### F-001-003 [B] 设备有效期与台账不一致（M03）（R19）\n"
        "- **规则号**：R19\n- **等级**：B\n- **页码**：第 7 页\n- **证据类型**：文字\n"
        "- **位置**：设备表\n- **原文上下文**：\n  - 问题处：「DTS-SM-033」\n"
        "- **对照依据**：M03\n- **证据区域**：无\n- **对照证据区域**：无\n"
    )
    catalog = {
        "EV-r12": {"scope": "project:2.1", "rule_ids": ["R12"], "reference_id": "REPORT"},
        "EV-r10": {"scope": "project:2.1", "rule_ids": ["R10", "R09"], "reference_id": "REPORT"},
        "EV-r19": {"scope": "project:2.1", "rule_ids": ["R19"], "reference_id": "M03"},
        "EV-r09": {"scope": "project:2.1", "rule_ids": ["R09"], "reference_id": "REPORT"},
    }
    decision = {
        "schema_version": 1,
        "overall_verdict": "不通过",
        "candidate_dispositions": [
            {"candidate_id": "F-001-001", "disposition": "confirmed"},
            {"candidate_id": "F-001-002", "disposition": "confirmed", "rule_id": "R10"},
            {"candidate_id": "F-001-003", "disposition": "confirmed", "summary": "设备有效期与台账不一致（M03）（R19）"},
        ],
        "new_global_findings": [],
        "rule_verdicts": [
            {"rule_id": "R09", "outcome": "PASS", "reason": "ok"},
            {"rule_id": "R10", "outcome": "FAIL", "reason": "封面日期矛盾"},
            {"rule_id": "R12", "outcome": "FAIL", "reason": "日期重合"},
            {"rule_id": "R19", "outcome": "FAIL", "reason": "台账不一致"},
        ],
    }
    rendered = audit_summary_render.render_summary_from_decision(
        decision,
        active_rules=ruleset,
        rule_severities={k: v["severity"] for k, v in ruleset.rules.items()},
        reviews=[{"project_id": "2.1", "project_index": 1, "markdown": proj_md}],
        cross_review="",
        evidence_catalog=catalog,
        expected_candidate_ids={"F-001-001", "F-001-002", "F-001-003"},
    )
    assert "（R12）（R12）" not in rendered
    assert "（R09）（R10）" not in rendered
    assert "（R19）（R19）" not in rendered
    assert "### F-001-001 [A] 2.1 检测日期与同报告其他检测项目重合（R12）" in rendered
    assert "### F-001-002 [B] 分项检测日期起始早于封面日期（R10）" in rendered
    assert "### F-001-003 [B] 设备有效期与台账不一致（M03）（R19）" in rendered

    prompt_path = (
        Path(__file__).resolve().parents[1]
        / "skills" / "audit-report" / "references" / "prompts" / "project.md"
    )
    prompt_text = prompt_path.read_text(encoding="utf-8")
    assert "单项目检索边界" in prompt_text
    assert "其他检测项目的 `REPORT` 页码/行号" in prompt_text
    assert "明确未发现问题直接判“通过”" in prompt_text

    refs_dir = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "references"
    assert "未发现异常" in (refs_dir / "prompts" / "visual.md").read_text(encoding="utf-8")
    assert "明确未发现问题直接判“通过”" in (refs_dir / "prompts" / "summary.md").read_text(encoding="utf-8")
    assert "不要因无害缺省保留 `REVIEW`" in (refs_dir / "prompts" / "summary-decision-instruction.md").read_text(encoding="utf-8")
    assert "不得仅因缺少区域坐标" in (refs_dir / "dynamic-audit-system.md").read_text(encoding="utf-8")


def test_sixteen_audit_criteria_operators_and_prompts() -> None:
    # 1. R40 majority-decimal check (#4 & #14), spaced N/A check (#5), R08 writing uniformity (#15),
    #    sample-group exclusion (#7), and same-day equipment conflict (#13 & #16) vs >1d date overlap (#3 & #8)
    report_text = (
        "## Page 1\n报告编号 GDTSQ2611001A01C\n收样日期 2026-10-28\n检测日期 2026-11-01~2026-11-10\n"
        "样品组编号：9999999-001\n样品编号：2611001A-01001\n"
        "## Page 4\n2.1 剥离测试\n检测标准：Q/JLY J7110192F-2024\n检测日期 2026-11-01~2026-11-05\n"
        "温度条件 23℃\n备注：N / A\n"
        "样品1 12.35 N/mm\n样品2 12.40 N/mm\n样品3 12.28 N/mm\n样品4 12.3 N/mm\n"
        "DTS-SM-115 恒温箱 2027-06-01\n"
        "## Page 8\n2.2 热老化测试\n检测标准：Q/JLY J7110192F\n检测日期 2026.11.05~2026.11.08\n"
        "温度条件 75°C\n备注：N/A / /\n"
        "DTS-SM-115 恒温箱 2027-06-01\n"
    )
    payload, md = audit_operators.run_active_operators(
        report_text, 8, [],
        active_operators=[
            "id_relation_compare",
            "date_chain_check",
            "standard_consistency_check",
            "equipment_date_conflict_check",
            "env_format_and_numeric_check",
        ],
    )
    # #7: Sample group 9999999-001 excluded; real sample 2611001A-01001 matches report ID
    id_op = payload["operators"]["id_relation_compare"]
    assert id_op["mismatches"] == []
    assert [c["sample_id"] for c in id_op["comparisons"]] == ["2611001A-01001"]

    # #4 & #14: Majority decimal precision (3x 2-decimal vs 1x 1-decimal -> outlier 12.3 N/mm flagged)
    env_op = payload["operators"]["env_format_and_numeric_check"]
    assert len(env_op["decimal_inconsistencies"]) == 1
    dec_item = env_op["decimal_inconsistencies"][0]
    assert dec_item["unit"] == "N/mm"
    assert dec_item["majority_decimals"] == 2
    assert any(o["value"] == "12.3" for o in dec_item["outliers"])

    # #5: Spaced "N / A" flagged while clean "N/A" and "/" are accepted
    assert len(env_op["na_space_anomalies"]) == 1
    assert env_op["na_space_anomalies"][0]["raw"] == "N / A"

    # #15: R08 standard inconsistency + mixed ℃/°C + mixed YYYY-MM-DD / YYYY.MM.DD
    std_op = payload["operators"]["standard_consistency_check"]
    assert len(std_op["inconsistencies"]) == 1
    kinds = {w["kind"] for w in std_op["writing_inconsistencies"]}
    assert {"temperature_symbol_mixed", "date_format_mixed"} <= kinds

    # #16: Same-day equipment overlap (2026-11-05 ONLY = 1 day) IS flagged as conflict in R22!
    # #3 & #8: Date overlap for R12 stays strictly >1 day (so 1-day endpoint touch is NOT an R12 date overlap)
    eq_op = payload["operators"]["equipment_date_conflict_check"]
    assert any("DTS-SM-115" in c and "同一天" in c for c in eq_op["overlap_conflicts"])
    records = [
        {"id": "2.1", "page_start": 4, "page_end": 7},
        {"id": "2.2", "page_start": 8, "page_end": 8},
    ]
    post_payload, post_md = audit_operators.run_post_project_cross_checks(records, [], payload, report_text)
    assert post_payload["date_overlaps"] == []  # 1-day touch is <=1 day for R12
    assert any("DTS-SM-115" in x and "同一天" in x for x in post_payload["equipment_overlaps"])
    assert "含同一天" in post_md

    # Verify R40 binds env_format_and_numeric_check in rule_analyzer
    plan = rule_analyzer.analyze_rules_heuristic_baseline([
        {"id": "R40", "title": "结果验证", "fail_when": "数值修约的小数位数不一致"},
    ])
    assert any(op["name"] == "env_format_and_numeric_check" for op in plan["rules"][0]["operators"])

    # Verify prompt pool carries all 16 criteria without old conflicting待复核 lines
    refs_dir = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "references"
    header = (refs_dir / "prompts" / "rule-checklist-header.md").read_text(encoding="utf-8")
    proj = (refs_dir / "prompts" / "project.md").read_text(encoding="utf-8")
    summ = (refs_dir / "prompts" / "summary.md").read_text(encoding="utf-8")
    assert "可先后使用且缺少时段记录时保留待复核" not in header
    assert "美工刀、划格刀" in header and "胶带、毛刷" in header and "环境温湿度计" in header
    assert "样品组编号不与报告编号做映射" in header
    assert "大多数数据决定" in header and "N/A" in header and "前后照片编号不一致" in header
    assert "含同一天" in header and "含同一天" in summ
    assert "动态按评判/检查要求逐项核对" in proj
    assert "所有疑似笔误" in proj and "所有疑似笔误" in summ


def test_clean_conclusion_summary_and_modal_close_buttons() -> None:
    import report_presentation

    legacy = (
        "# 检测报告审核报告\n\n## 1. 审核结论\n\n**总评：不通过**\n\n"
        "经核实成立的问题 56 项；待复核问题 0 项、待复核规则 0 条；撤回 8 项。仍有已确认的问题，总评为不通过。\n\n"
        "## 2. 已确认问题\n\n"
        "### F-R29-0001 [A] 中英文冲突（R29）\n- **审核状态**：成立\n- **规则号**：R29\n- **页码**：第 19 页\n"
    )
    prepared = report_presentation.prepare_publication_markdown(legacy)
    assert "待复核问题 0 项" not in prepared
    assert "待复核规则 0 条" not in prepared
    assert "撤回 8 项" not in prepared
    assert "共发现问题 56 项" in prepared
    assert "人工核实" in prepared

    ui_dir = Path(__file__).resolve().parents[1] / "ui"
    html_text = (ui_dir / "index.html").read_text(encoding="utf-8")
    js_text = (ui_dir / "app.js").read_text(encoding="utf-8")
    for icon_id in ("closeProgressIcon", "closeResultIcon", "closeUploadIcon"):
        assert f'id="{icon_id}"' in html_text
        assert icon_id in js_text
    assert "function closeProgressModal()" in js_text
    assert "function closeResultModal()" in js_text
    assert "function closeUploadModal()" in js_text
    assert "event.target.closest('#closeProgressIcon, #closeProgress')" in js_text













