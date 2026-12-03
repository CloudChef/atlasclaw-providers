# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
from pathlib import Path

from openpyxl import Workbook
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import _rules  # noqa: E402
import selected_rules  # noqa: E402


def test_reads_markdown_table_with_provenance_and_unknown_columns(tmp_path):
    source = tmp_path / "rules.md"
    source.write_text(
        "| 序号 | 检查项 | 不通过条件 | 等级 | 备注 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| X-7 | 记录完整 | 缺少原始记录 | B | 第三方要求 |\n",
        encoding="utf-8",
    )

    rules = selected_rules.read_rule_document(source, document_id="doc-2", file_name="委托规则.md")

    assert rules == [
        {
            "source_document_id": "doc-2",
            "source_document_name": "委托规则.md",
            "source_rule_id": "X-7",
            "source_position": "line:3",
            "title": "记录完整",
            "fail_when": "缺少原始记录",
            "severity": "B",
            "source_fields": {"备注": "第三方要求"},
        }
    ]


def test_markdown_missing_ids_use_physical_line_positions_across_tables(tmp_path):
    source = tmp_path / "two-tables.md"
    source.write_text(
        "| 检查要求 |\n| --- |\n| 第一条要求 |\n\n"
        "| 检查要求 |\n| --- |\n| 第二条要求 |\n",
        encoding="utf-8",
    )

    rules = selected_rules.read_rule_document(source, document_id="d", file_name=source.name)

    assert [rule["source_rule_id"] for rule in rules] == ["@line:3", "@line:7"]
    assert [rule["source_position"] for rule in rules] == ["line:3", "line:7"]


def test_reads_excel_chinese_headers_and_generates_missing_id_from_sheet_row(tmp_path):
    source = tmp_path / "selected.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "审核要求"
    sheet.append(["序号", "检查要求", "名称", "等级", "扩展字段"])
    sheet.append([None, "不得缺少签章", "签章", None, "原文"])
    workbook.save(source)

    rules = selected_rules.read_rule_document(source, document_id="d", file_name="selected.xlsx")

    assert rules[0]["source_rule_id"] == "@row:审核要求:2"
    assert rules[0]["source_position"] == "审核要求:2"
    assert rules[0]["title"] == "签章"
    assert rules[0]["requirement"] == "不得缺少签章"
    assert rules[0]["source_fields"] == {"扩展字段": "原文"}


def test_reads_numbered_plain_text_and_uses_line_identity_when_id_missing(tmp_path):
    source = tmp_path / "rules.txt"
    source.write_text(
        "1. 标签应清晰\n   标签文字须与报告信息一致\n\n2. 试验日期不可缺失\n",
        encoding="utf-8",
    )

    rules = selected_rules.read_rule_document(source, document_id="d", file_name="a.txt")

    assert [rule["source_rule_id"] for rule in rules] == ["1", "2"]
    assert [rule["requirement"] for rule in rules] == [
        "标签应清晰\n标签文字须与报告信息一致", "试验日期不可缺失"
    ]
    assert rules[0]["source_position"] == "line:1"


def test_json_rules_keep_unknown_source_fields_and_unmodified_source_id(tmp_path):
    source = tmp_path / "rules.json"
    source.write_text(json.dumps({"rules": [{"id": "7A", "title": "包装", "requirement": "包装破损", "extra": "x"}], "meta": 1}), encoding="utf-8")

    rules = selected_rules.read_rule_document(source, document_id="d", file_name="a.json")

    assert rules[0]["source_rule_id"] == "7A"
    assert rules[0]["title"] == "包装"
    assert rules[0]["requirement"] == "包装破损"
    assert rules[0]["source_fields"] == {"extra": "x"}


def test_json_rule_title_alone_is_not_treated_as_a_requirement(tmp_path):
    source = tmp_path / "title-only.json"
    source.write_text('{"rules": [{"id": "X1", "title": "检查签章"}]}', encoding="utf-8")

    with pytest.raises(ValueError, match="缺少 requirement/fail_when"):
        selected_rules.read_rule_document(source, document_id="d", file_name=source.name)


def test_excel_rejects_identified_rule_rows_without_requirement_or_fail_condition(tmp_path):
    source = tmp_path / "incomplete.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["编号", "名称", "审核要求", "备注"])
    sheet.append(["A1", "检查签章", None, "应看签章页"])
    workbook.save(source)

    with pytest.raises(ValueError, match="缺少.*要求|缺少.*条件"):
        selected_rules.read_rule_document(source, document_id="d", file_name="incomplete.xlsx")


def test_excel_accepts_rule_with_id_and_fail_condition_without_title(tmp_path):
    source = tmp_path / "condition-only-title.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["编号", "不通过条件"])
    sheet.append(["X01", "缺少签章"])
    workbook.save(source)

    rules = selected_rules.read_rule_document(source, document_id="d", file_name=source.name)

    assert len(rules) == 1
    assert rules[0]["source_rule_id"] == "X01"
    assert rules[0]["fail_when"] == "缺少签章"


def test_excel_preamble_id_heading_does_not_mask_later_rule_table_header(tmp_path):
    source = tmp_path / "preamble.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["编号"])
    sheet.append(["规则清单"])
    sheet.append(["编号", "审核要求"])
    sheet.append(["X02", "报告应有日期"])
    workbook.save(source)

    rules = selected_rules.read_rule_document(source, document_id="d", file_name=source.name)

    assert len(rules) == 1
    assert rules[0]["source_rule_id"] == "X02"
    assert rules[0]["requirement"] == "报告应有日期"


def test_markdown_requirement_stays_distinct_and_pack_makes_failure_condition_explicit(tmp_path):
    source = tmp_path / "rules.markdown"
    source.write_text(
        "| 序号 | 项目 | 检查要求 |\n| --- | --- | --- |\n| 1 | 签章 | 报告应有完整签章 |\n",
        encoding="utf-8",
    )

    raw = selected_rules.read_rule_document(source, document_id="d", file_name="rules.markdown")[0]
    pack = selected_rules.build_selected_rule_pack(
        [{"document_id": "d", "file_name": "rules.markdown", "path": source}]
    )

    assert raw["requirement"] == "报告应有完整签章"
    assert "fail_when" not in raw
    assert "不满足以下要求：报告应有完整签章" in pack["rules"][0]["fail_when"]


def test_json_invalid_rule_entry_is_not_silently_skipped(tmp_path):
    source = tmp_path / "bad.json"
    source.write_text(
        '{"rules": [{"id": "A1", "title": "有效", "requirement": "条件"}, null]}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="第 2 条规则.*对象"):
        selected_rules.read_rule_document(source, document_id="d", file_name="bad.json")


def test_bundled_workbook_explicit_sheet_preserves_original_ids_and_builds_pack(tmp_path):
    source = (
        Path(__file__).resolve().parents[1]
        / "rules" / "builtin" / "source" / "AI报告审核规则_final.xlsx"
    )

    rules = selected_rules.read_rule_document(
        source, document_id="authorized-source", file_name=source.name, rule_sheets=["Sheet1"]
    )

    assert len(rules) == 46
    assert rules[0]["source_sheet_name"] == "Sheet1"
    assert rules[0]["source_rule_id"] == "1"
    assert rules[25]["source_rule_id"] == "26"
    assert {rule["source_sheet_name"] for rule in rules} == {"Sheet1"}

    renamed = selected_rules.read_rule_document(
        source, document_id="authorized-source", file_name="renamed-rules.xlsx", rule_sheets=["Sheet1"]
    )
    assert [(rule["source_rule_identity"], rule["source_position"]) for rule in renamed] == [
        (rule["source_rule_identity"], rule["source_position"]) for rule in rules
    ]

    pack = selected_rules.build_selected_rule_pack(
        [{"document_id": "authorized-source", "file_name": source.name, "path": source, "rule_sheets": ["Sheet1"]}]
    )
    assert len(pack["rules"]) == 46
    low_risk = next(
        rule for rule in pack["rules"]
        if rule.get("source_sheet_name") == "Sheet1" and rule["source_original_rule_id"] == "1"
    )
    assert low_risk["severity"] == "C"
    assert low_risk["severity_source"] == "低"
    pack_path = tmp_path / "selected-pack.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    loaded = _rules.load_pack(pack_path)
    errors, _warnings = _rules.validate_pack(loaded, pack_path)
    assert errors == []


def test_excel_requires_explicit_sheet_and_rejects_unknown_or_duplicate_ids(tmp_path):
    source = tmp_path / "multi-sheet.xlsx"
    workbook = Workbook()
    first = workbook.active
    first.title = "Alpha"
    first.append(["编号", "审核要求"])
    first.append(["X1", "第一张表的要求"])
    second = workbook.create_sheet("Beta")
    second.append(["编号", "审核要求"])
    second.append(["X1", "第二张表的要求"])
    workbook.save(source)

    with pytest.raises(ValueError, match="多个可识别工作表"):
        selected_rules.read_rule_document(source, document_id="d", file_name=source.name)

    rules = selected_rules.read_rule_document(source, document_id="d", file_name=source.name,
                                               rule_sheets=["Alpha", "Beta"])

    assert [rule["source_rule_id"] for rule in rules] == ["X1", "X1"]
    assert [rule["source_position"] for rule in rules] == ["Alpha:2", "Beta:2"]
    assert [rule["source_rule_identity"] for rule in rules] == ["Alpha:X1", "Beta:X1"]

    with pytest.raises(ValueError, match="不存在"):
        selected_rules.read_rule_document(source, document_id="d", file_name=source.name,
                                          rule_sheets=["Missing"])

    first.append(["X1", "Alpha 中重复编号"])
    workbook.save(source)
    parsed = selected_rules.read_rule_document(source, document_id="d", file_name=source.name,
                                               rule_sheets=["Alpha"])
    with pytest.raises(ValueError, match="编号冲突"):
        selected_rules.build_selected_rule_pack([{"document_id": "d", "file_name": source.name,
                                                  "path": source, "rule_sheets": ["Alpha"]}])


def test_identical_repeated_rows_in_one_sheet_merge_with_both_positions(tmp_path):
    source = tmp_path / "same-sheet.md"
    source.write_text(
        "| 编号 | 审核要求 |\n| --- | --- |\n| X1 | 样品名称一致 |\n| X1 | 样品名称一致 |\n", encoding="utf-8")
    pack = selected_rules.build_selected_rule_pack([{"document_id": "d", "file_name": source.name, "path": source}])
    assert len(pack["rules"]) == 1
    assert {item["source_position"] for item in pack["rules"][0]["source_aliases"]} == {"line:3", "line:4"}


def test_excel_drawing_fingerprint_prevents_false_duplicate_merge(tmp_path):
    from io import BytesIO
    from PIL import Image
    from openpyxl.drawing.image import Image as XLImage

    def make(path, color):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Sheet1"
        sheet.append(["编号", "审核要求"])
        sheet.append(["X1", "图片核查一致"])
        image = Image.new("RGB", (2, 2), color=color)
        stream = BytesIO()
        image.save(stream, format="PNG")
        stream.seek(0)
        sheet.add_image(XLImage(stream), "D2")
        workbook.save(path)

    first, same, different = (tmp_path / name for name in ("first.xlsx", "same.xlsx", "different.xlsx"))
    make(first, "red")
    make(same, "red")
    make(different, "blue")
    same_pack = selected_rules.build_selected_rule_pack([
        {"document_id": "a", "file_name": first.name, "path": first},
        {"document_id": "b", "file_name": same.name, "path": same},
    ])
    assert len(same_pack["rules"]) == 1
    with pytest.raises(ValueError, match="编号冲突"):
        selected_rules.build_selected_rule_pack([
            {"document_id": "a", "file_name": first.name, "path": first},
            {"document_id": "c", "file_name": different.name, "path": different},
        ])


def test_unreadable_embedded_drawing_fails_instead_of_merging(tmp_path):
    class BrokenImage:
        anchor = object()

        def _data(self):
            raise OSError("corrupt image")

    class Sheet:
        _images = [BrokenImage()]

    with pytest.raises(ValueError, match="embedded drawing data is unreadable"):
        selected_rules._sheet_drawing_fingerprint(Sheet())


@pytest.mark.parametrize(("raw", "expected"), [("低", "C"), ("中", "B"), ("高", "A")])
def test_explicit_chinese_risk_levels_map_to_compatible_severity(raw, expected):
    assert selected_rules._severity(raw, "rules.xlsx", "1") == expected


def test_duplicate_explicit_ids_and_unstructured_documents_fail_clearly(tmp_path):
    duplicate = tmp_path / "duplicate.md"
    duplicate.write_text("| 编号 | 审核要求 |\n| --- | --- |\n| A1 | 条件一 |\n| A1 | 条件二 |\n", encoding="utf-8")
    with pytest.raises(ValueError, match="编号冲突"):
        selected_rules.build_selected_rule_pack([{"document_id": "d", "file_name": "dup.md", "path": duplicate}])

    unstructured = tmp_path / "plain.md"
    unstructured.write_text("规则也许应该检查签字完整性。", encoding="utf-8")
    with pytest.raises(ValueError, match="无法识别|没有可识别"):
        selected_rules.read_rule_document(unstructured, document_id="d", file_name="plain.md")


def test_docx_text_uses_existing_extractor_and_requires_explicit_numbering(tmp_path, monkeypatch):
    source = tmp_path / "rules.docx"
    source.write_bytes(b"placeholder")
    sys.path.insert(0, str(SCRIPTS))
    import audit_materials

    monkeypatch.setattr(
        audit_materials, "read_material",
        lambda path: {"content": "P001 | 8. 记录必须完整\nP002 | 补充说明"},
    )

    rules = selected_rules.read_rule_document(source, document_id="d", file_name="rules.docx")

    assert len(rules) == 1
    assert rules[0]["source_rule_id"] == "8"
    assert rules[0]["source_position"] == "P001"
    assert rules[0]["requirement"] == "记录必须完整\n补充说明"


def test_builds_stable_generic_rule_pack_without_builtin_semantics(tmp_path):
    first = tmp_path / "one.md"
    first.write_text("1. 样品信息应一致", encoding="utf-8")
    second = tmp_path / "two.md"
    second.write_text("| 规则编号 | 审核内容 | 等级 |\n| --- | --- | --- |\n| Q9 | 报告须签章 | A |\n", encoding="utf-8")
    docs = [
        {"document_id": "z", "file_name": "two.md", "path": second},
        {"document_id": "a", "file_name": "one.md", "path": first},
    ]

    pack = selected_rules.build_selected_rule_pack(docs)

    assert (pack["pack"], pack["version"], pack["selection_mode"]) == (
        "role-selected", "1.0.0", "authorized_documents"
    )
    assert [rule["id"] for rule in pack["rules"]] == ["R01", "R02"]
    assert [rule["source_document_id"] for rule in pack["rules"]] == ["a", "z"]
    assert pack["rules"][0]["source_rule_id"] == "1"
    assert pack["rules"][0]["severity"] == "C"
    assert pack["rules"][0]["severity_defaulted"] is True
    assert pack["rules"][0]["stage"] == "project"
    assert pack["rules"][0]["requires"] == ["text"]
    assert pack["rules"][0]["check"] == {"type": "manual"}
    assert "one.md" in pack["rules"][0]["title"]
    assert "one.md" in pack["rules"][0]["fail_when"]
    errors, _warnings = _rules.validate_pack(pack, tmp_path / "pack.json")
    assert errors == []


def test_authorized_subset_of_thirty_rules_keeps_gaps_and_excludes_other_source(tmp_path):
    source = tmp_path / "subset.md"
    authorized = list(range(1, 31))
    source.write_text("\n".join(f"{number}. 授权检查项 {number}" for number in authorized), encoding="utf-8")
    pack = selected_rules.build_selected_rule_pack([{
        "document_id": "authorized", "file_name": source.name, "path": source,
    }])
    assert len(pack["rules"]) == 30
    assert [pack["rules"][index]["id"] for index in (0, 25, 29)] == ["R01", "R26", "R30"]
    assert all(rule["source_document_id"] == "authorized" for rule in pack["rules"])



def test_markdown_source_position_does_not_shift_after_section_rows(tmp_path):
    path = tmp_path / "rules.md"
    path.write_text("| 编号 | 名称 | 审核要求 |\n| --- | --- | --- |\n| | 分组标题 | |\n| 7 | 名称 | 样品名称一致 |\n", encoding="utf-8")
    rules = selected_rules.read_rule_document(path, document_id="d", file_name=path.name)
    assert len(rules) == 1
    assert rules[0]["source_position"] == "line:4"
