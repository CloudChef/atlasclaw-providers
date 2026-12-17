# -*- coding: utf-8 -*-
"""Regression and verification tests for audit-report performance optimizations."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import openpyxl
import pymupdf
import pytest

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROVIDER_ROOT / "skills" / "audit-report" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit_delivery
import audit_evidence
import audit_materials
import audit_project_prompts
import audit_workflow


def test_project_prompt_places_static_prefix_before_project_metadata() -> None:
    p1 = audit_project_prompts.build_project_prompt(
        {"id": "3.1", "title": "Project Alpha", "page_start": 5, "page_end": 7},
        "## Page 5\nAlpha body",
        "## Page 1\nShared frontmatter",
        [],
        1,
    )
    p2 = audit_project_prompts.build_project_prompt(
        {"id": "3.2", "title": "Project Beta", "page_start": 8, "page_end": 10},
        "## Page 8\nBeta body",
        "## Page 1\nShared frontmatter",
        [],
        2,
    )
    # Find longest common prefix between two parallel project prompts.
    prefix_len = 0
    for a, b in zip(p1, p2):
        if a != b:
            break
        prefix_len += 1
    assert prefix_len > 40_000, f"Expected >40k shared static prefix for KV cache reuse, got {prefix_len}"
    assert p1[:prefix_len].find("Shared frontmatter") != -1


def test_failed_visual_material_is_eagerly_exposed_to_projects_and_groups() -> None:
    failed_visual = {
        "reference_id": "M05",
        "filename": "visual-review.md",
        "kind": "visual",
        "content": "# 视觉审核状态\n视觉核查阶段失败，未生成逐页观察记录。",
    }
    page_visual = {
        "reference_id": "M06",
        "filename": "visual-review-ok.md",
        "kind": "visual",
        "content": "# 视觉记录\n\n### Page 1\n封面正常。\n\n### Page 5\n第5页样品照片清晰。",
    }
    project_mats = audit_workflow._materials_for_project([failed_visual, page_visual], 2, 3)
    assert [m["reference_id"] for m in project_mats] == ["M05"]
    assert "视觉核查阶段失败" in project_mats[0]["content"]

    group_mats = audit_workflow._materials_for_group([failed_visual, page_visual], {2, 3}, [])
    assert [m["reference_id"] for m in group_mats] == ["M05"]


def test_evidence_store_prefetches_exact_excel_codes_without_unmatched_rows() -> None:
    ledger_content = "\n".join([
        "## Sheet: 设备台账",
        "[设备台账!A1:D1] A1=内部编号 | B1=设备名称 | C1=校准有效期 | D1=状态",
        "[设备台账!A2:D2] A2=DTS-SM-944 | B2=镀层测厚仪 | C2=2026-12-31 | D2=正常",
        "[设备台账!A3:D3] A3=DTS-BUF-001 | B3=缓冲行 | C3=2026-12-31 | D3=正常",
        "[设备台账!A4:D4] A4=DTS-XX-999 | B4=无关设备 | C4=2026-01-01 | D4=停用",
    ])
    materials = [{
        "reference_id": "M02",
        "filename": "2026年度仪器设备台账.xlsx",
        "kind": "ledger",
        "content": ledger_content,
        "sha256": "a" * 64,
        "source_position": [
            {"sheet": "设备台账", "row": 1, "line_start": 2, "line_end": 2},
            {"sheet": "设备台账", "row": 2, "line_start": 3, "line_end": 3},
            {"sheet": "设备台账", "row": 3, "line_start": 4, "line_end": 4},
            {"sheet": "设备台账", "row": 4, "line_start": 5, "line_end": 5},
        ],
    }]
    store = audit_evidence.EvidenceStore(materials, "## Page 1\n本次测试使用设备编号 DTS-SM-944。", 1)
    matches = store.prefetch_excel_matches("本次测试使用设备编号 DTS-SM-944。", ["M02"])
    assert len(matches) == 1
    assert matches[0]["reference_id"] == "M02"
    assert "DTS-SM-944" in matches[0]["content"]
    assert "DTS-XX-999" not in matches[0]["content"]


def test_splice_only_fenced_block_preserves_validated_markdown() -> None:
    prev_md = "## 项目审核\n\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n| R01 | 通过 | ok |"
    contract_only = '```audit_contract\n{"schema_version":1,"rules":[],"materials":[],"facts":[]}\n```'
    spliced = audit_workflow._splice_only_fenced_block(contract_only, prev_md, "audit_contract")
    assert spliced.startswith("## 项目审核")
    assert "```audit_contract" in spliced

    full_md = "# Full rewrite\n\n" + contract_only
    assert audit_workflow._splice_only_fenced_block(full_md, prev_md, "audit_contract") == full_md


def test_summary_coverage_compacts_large_ledgers_while_preserving_pending_signals() -> None:
    coverage = {
        "page_count": 50,
        "pages": [
            {
                "page": i,
                "submitted_to_project": ["P1"] if i <= 48 else [],
                "submitted_to_cross": i == 49,
                "project_requests": [{"status": "received", "stage": "project-review:P1"}],
                "cross_requests": [],
            }
            for i in range(1, 51)
        ],
        "requests": [{"sequence": i, "stage": "project-review:P1", "prompt_sha256": "x" * 64} for i in range(1, 30)],
        "cross_rules": {
            "R01": {"status": "responded", "result": "通过", "basis": "ok"},
            "R02": {"status": "missing_or_malformed", "result": "待复核", "basis": "missing evidence"},
        },
        "cross_group_plan": {
            "status": "complete",
            "group_count": 4,
            "fact_count": 12,
            "unresolved_fact_count": 1,
            "unresolved_facts": [{"id": "F1"}],
            "groups": [{"id": f"G{i}", "rule_ids": ["R01"] * 40} for i in range(1, 15)],
        },
        "stage_provenance": {
            "project-review:P1": {
                "status": "complete",
                "facts": [{"id": f"FACT-{i}", "value": "x" * 200} for i in range(20)],
                "snapshot": {"exposed_ranges": [1, 2, 3], "resolutions": [{"status": "ok"}]},
            }
        },
        "unavailable_project_scopes": [],
        "evidence_retrieval": {"sources": []},
    }
    records = [{
        "id": "P1", "status": "complete", "page_start": 1, "page_end": 48,
        "issue_ids": ["F-001-001"], "rule_warnings": [],
        "rule_responses": {
            "R01": {"status": "responded", "result": "通过"},
            "R05": {"status": "responded", "result": "待复核"},
        },
        "provenance": {"status": "complete", "affected_rule_ids": [], "affected_finding_ids": [], "material_dispositions": []},
    }]
    compact = audit_workflow._summary_coverage(coverage, records, {"provenance": {"status": "complete"}})
    assert "requests" not in compact
    assert compact["pages_summary"]["uncovered_pages"] == [[50, 50]]
    assert "R02" in compact["cross_rules_summary"]["flagged_or_pending"]
    assert "R01" not in compact["cross_rules_summary"]["flagged_or_pending"]
    assert "R05" in compact["projects"][0]["flagged_or_pending_rules"]
    assert "facts" not in compact["stage_provenance"]["project-review:P1"]


def test_read_material_uses_sha256_cache_on_repeated_excel_reads(tmp_path: Path, monkeypatch) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "台账"
    ws.append(["内部编号", "设备名称", "校准有效期"])
    ws.append(["DTS-001", "游标卡尺", "2026-12-31"])
    xlsx_path = tmp_path / "2026年度仪器设备台账.xlsx"
    wb.save(xlsx_path)

    calls = {"count": 0}
    orig_read_excel = audit_materials._read_excel

    def counted_read_excel(*args, **kwargs):
        calls["count"] += 1
        return orig_read_excel(*args, **kwargs)

    monkeypatch.setattr(audit_materials, "_read_excel", counted_read_excel)
    audit_materials._PARSED_MATERIAL_CACHE.clear()

    first = audit_materials.read_material(xlsx_path, tmp_path / "run1")
    second = audit_materials.read_material(xlsx_path, tmp_path / "run2")

    assert calls["count"] == 1
    assert first["content"] == second["content"]
    assert first["sha256"] == second["sha256"]
    assert first["kind"] == "ledger"


def test_delivery_captures_evidence_and_renders_html_in_process(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Report sample phrase: DTS-SM-944 calibration expired")
    doc.save(pdf_path)
    doc.close()

    md_path = tmp_path / "audit.md"
    md_path.write_text(
        "# 审核报告\n\n## 2. 问题详情\n\n"
        "### F-R01-0001 测试问题\n"
        "- **规则号**：`R01`\n"
        "- **页码**：第 1 页\n"
        "- **证据类型**：文字\n"
        "- **原文上下文**：`DTS-SM-944 calibration expired`\n"
        "- **判定依据**：校准有效期不一致。\n",
        encoding="utf-8",
    )

    out_docx = tmp_path / "audit-report.docx"
    result = audit_delivery.deliver_report(md_path, pdf_path, out_docx)
    assert result["errors"] == []
    assert Path(result["html"]).is_file()
    assert Path(result["report_docx"]).is_file()
    assert len(result["findings"]) == 1
    assert result["findings"][0]["status"] == "captured"
    assert Path(result["findings"][0]["image"]).is_file()
    sidecar = Path(result["findings"][0]["images"][0]["image"]).with_suffix(".png.json")
    assert json.loads(sidecar.read_text(encoding="utf-8"))["annotation_mode"] == "search"


def test_check_project_allows_contract_declared_materials_without_prose_mention() -> None:
    markdown = (
        "## 项目 3.1 燃烧特性\n\n"
        "### 核查依据\n已核查 M01、M02。\n\n"
        "### 数值核查\n无异常。\n\n"
        "### 设备台账\n已核对 M02。\n\n"
        "### 项目问题\n无已确认问题。\n\n"
        "### 跨项目核查事实索引\n无。\n"
    )
    materials = [
        {"reference_id": "M01", "filename": "标准表.xlsx"},
        {"reference_id": "M02", "filename": "设备台账.xlsx"},
        {"reference_id": "M03", "filename": "embedded-material-images.md"},
    ]
    # Without contract_materials, M03 missing in prose still raises.
    try:
        audit_workflow._check_project(markdown, 1, materials)
        raise AssertionError("expected ValueError for unmentioned M03")
    except ValueError as exc:
        assert "M03" in str(exc)

    # When M03 is explicitly declared in audit_contract.materials, prose mention is not required.
    assert audit_workflow._check_project(
        markdown, 1, materials, contract_materials={"M03"}
    ) == []


def test_evidence_store_prefetch_matches_whitespace_variant_standard_code() -> None:
    materials = [
        {
            "reference_id": "M01",
            "filename": "0-检测标准实时更新表202609.xlsx",
            "kind": "standard",
            "content": (
                "### Sheet: 标准查新表\n"
                "[标准查新表!A1:C1] A1=标准号 | B1=最新版 | C1=旧版\n"
                "[标准查新表!A384:C384] A384=Q/JLYJ7110335D | B384=2025 | C384=2022\n"
            ),
        },
    ]
    store = audit_evidence.EvidenceStore(
        materials,
        "### Page 5\n3.1.1 检测标准：Q/JLY J7110335D-2025_5.1\n",
        page_count=5,
    )
    results = store.prefetch_excel_matches("3.1.1 检测标准：Q/JLY J7110335D-2025_5.1")
    assert len(results) == 1
    assert results[0]["reference_id"] == "M01"
    assert "Q/JLYJ7110335D" in results[0]["content"]


def test_evidence_store_prefetch_short_equipment_ids_and_unmatched_standard_no_match() -> None:
    materials = [
        {
            "reference_id": "M01",
            "filename": "0-检测标准实时更新表202609.xlsx",
            "kind": "standard",
            "content": (
                "### Sheet: 标准查新表\n"
                "[标准查新表!A1:C1] A1=标准号 | B1=标准名称 | C1=状态\n"
                "[标准查新表!A12:C12] A12=GB/T 9286-2021 | B12=色漆和清漆 漆膜的划格试验 | C12=现行有效\n"
            ),
        },
        {
            "reference_id": "M03",
            "filename": "2026年度仪器设备台账.xlsx",
            "kind": "ledger",
            "content": (
                "### Sheet: 试验设备\n"
                "[试验设备!A1:D1] A1=设备编号 | B1=设备名称 | C1=型号规格 | D1=校准有效期\n"
                "[试验设备!A10:D10] A10=DTS-PM-017 | B10=美工刀 | C10=N/A | D10=N/A\n"
                "[试验设备!A11:D11] A11=S41 | B11=变色灰卡 | C11=N/A | D11=2026-08-09\n"
                "[试验设备!A15:D15] A15=DTS-SM-097 | B15=标准光源箱 | C15=P60+ | D15=2026-03-02\n"
                "[试验设备!A20:D20] A20=S44 | B20=评定变色用灰色样卡 | C20=N/A | D20=2026-10-12\n"
            ),
        },
    ]
    project_text = (
        "### Page 42\n"
        "检测项目：耐热老化\n"
        "检测依据：Q/SK J05.53-2022_5.18\n"
        "检测方法：根据 GB/T 9286-1998 进行划格\n"
        "检测设备：| DTS-PM-017 | 美工刀 | / | S41 | 变色灰卡 | / | DTS-S44-X |\n"
    )
    store = audit_evidence.EvidenceStore(materials, project_text, page_count=48)
    results = store.prefetch_excel_matches(project_text)
    m01_ok = [r for r in results if r["reference_id"] == "M01" and r["status"] == "ok"]
    m01_nomatch = [r for r in results if r["reference_id"] == "M01" and r["status"] == "no_match"]
    m03_ok = [r for r in results if r["reference_id"] == "M03" and r["status"] == "ok"]
    # Edition mismatch GB/T 9286-1998 prefetches GB/T 9286-2021 row on Round 0
    assert len(m01_ok) == 1
    assert "GB/T 9286-2021" in m01_ok[0]["content"]
    # Unregistered standard Q/SK J05.53-2022 records deterministic no_match on Round 0
    assert len(m01_nomatch) == 1
    assert "Q/SK J05.53-2022" in m01_nomatch[0]["request"]["terms"]
    # Short asset ID S41 is prefetched while hyphen-embedded DTS-S44-X does not false-match S44
    assert len(m03_ok) == 1
    assert "S41" in m03_ok[0]["request"]["terms"]
    assert "S44" not in m03_ok[0]["request"]["terms"]
    assert "S41" in m03_ok[0]["content"]
    assert "S44" not in m03_ok[0]["content"]


def test_lean_cross_group_plan_isolates_visual_cross_rules_from_text_cross_rules() -> None:
    import audit_cross_groups

    rules_map = {
        **{f"P{i:02d}": {"title": f"目录与页码核查 {i}", "fail_when": "目录章节号跳号"} for i in range(1, 13)},
        **{f"T{i:02d}": {"title": f"跨项目日期与信息一致性 {i}", "fail_when": "不同位置写法不一致或日期冲突"} for i in range(1, 10)},
        "R32": {"title": "照片复用或误用检查", "fail_when": "不同页面存在照片复用或误用", "requires": ["image"]},
    }
    projects = [f"6.{i}" for i in range(1, 8)]
    facts = [
        {"project_id": f"6.{(i % 7) + 1}", "id": f"FT-{i}", "rule_ids": [f"T{(i % 9) + 1:02d}"]}
        for i in range(27)
    ] + [
        {"project_id": "6.1", "id": "FV-1", "rule_ids": ["R32"]},
        {"project_id": "6.2", "id": "FV-2", "rule_ids": ["R32"]},
    ]
    plan, errs = audit_cross_groups.build_lean_cross_group_plan(
        projects, facts, list(rules_map.keys()), [1, 2, 3],
        rules_map=rules_map, has_report_attachments=False, has_standard_library=True,
    )
    assert errs == []
    # 12 public -> 2x6; 9 text cross -> 5+4; 1 visual cross (R32) -> isolated dedicated group!
    assert len(plan["groups"]) == 5
    r32_groups = [g for g in plan["groups"] if "R32" in g["rule_ids"]]
    assert len(r32_groups) == 1
    assert r32_groups[0]["rule_ids"] == ["R32"]
    assert set(r32_groups[0]["fact_ids"]) == {"6.1::FV-1", "6.2::FV-2"}
    for g in plan["groups"]:
        if "R32" not in g["rule_ids"]:
            assert not any(audit_cross_groups.is_visual_cross_rule(rules_map[rid]) for rid in g["rule_ids"])


def test_single_project_report_prunes_inter_project_rules_and_packs_into_two_groups() -> None:
    import audit_cross_groups
    import audit_workflow

    rules_map = {
        **{f"R{i:02d}": {"title": f"封面目录与页码核查 {i}", "fail_when": "目录章节号跳号或报告编号不一致"} for i in range(1, 13)},
        "R08": {"title": "检测标准的一致性", "fail_when": "相同检测标准在正文不同位置写法不一致"},
        "R10": {"title": "目录结果评价验证", "fail_when": "目录部分的结果评价与正文不一致"},
        "R12": {"title": "顺序试验日期冲突", "fail_when": "顺序试验中检测日期出现不合理先后"},
        "R20": {"title": "环境箱档期重合", "fail_when": "一天以上的重合检测日期内使用了相同设备"},
        "R22": {"title": "设备重复性检查", "fail_when": "在有重合的检测日期时段内重复使用相同编号设备"},
        "R32": {"title": "照片复用或误用检查", "fail_when": "不同检测项目存在照片复用或误用", "requires": ["image"]},
        "R35": {"title": "相同信息一致性核查", "fail_when": "报告中重复出现的内容信息需一致"},
        "R38": {"title": "签发日期逻辑性", "fail_when": "签发日期早于检测日期或到样日期"},
    }
    facts = [
        {"project_id": "3.1", "id": "F1", "rule_ids": ["R08", "R10", "R20", "R22", "R32", "R35", "R38"]},
    ]
    plan, errs = audit_cross_groups.build_lean_cross_group_plan(
        ["3.1"], facts, list(rules_map.keys()), [1, 2, 3, 4, 5],
        rules_map=rules_map, has_report_attachments=False, has_standard_library=True,
    )
    assert errs == []
    disp_map = {d["rule_id"]: d["disposition"] for d in plan["rule_dispositions"]}
    # Pure inter-project comparison rules are pruned on a 1-project report
    for pruned_id in ("R12", "R20", "R22", "R32"):
        assert disp_map[pruned_id] == "project_only"
    # Remaining 15 rules pack into 2 balanced groups (G1/G2) instead of 5 fragmented groups (G1..G5)!
    assert len(plan["groups"]) == 2
    assert [g["id"] for g in plan["groups"]] == ["G1", "G2"]

    # Bare numeric rule_id ("22" -> "R22", "2" -> "R02") normalizes cleanly without triggering retry
    raw_contract = (
        "正文说明\n```audit_contract\n"
        '{"rules":[{"rule_id":"22","evidence":null},{"rule_id":"2","evidence":[]}],'
        '"materials":[{"reference_id":"M01","status":"used","rule_ids":["22"],"evidence":[]}],'
        '"facts":[{"id":"F1","rule_ids":"r22","evidence":[]}]}\n```'
    )
    normalized = audit_workflow._normalize_contract_json_safe(
        raw_contract, "audit_contract", expected_rule_ids=["R02", "R22"],
    )
    assert '"rule_id":"R22"' in normalized
    assert '"rule_id":"R02"' in normalized
    assert '"rule_ids":["R22"]' in normalized

