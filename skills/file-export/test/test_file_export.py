# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""Standalone contract, security, format, and handler tests for the generic file-export skill."""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from jsonschema.validators import validator_for
from openpyxl import load_workbook

SKILL_ROOT = Path(__file__).resolve().parents[1]
ENGINE_SRC = SKILL_ROOT / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

from atlasclaw_file_export.engine import (  # noqa: E402
    MAX_CONTENT_BYTES,
    ExportFormat,
    ExportSheet,
    ExportSpec,
    export_file,
    safe_title_stem,
    sanitize_spreadsheet_cell,
)


def _load_handler():
    spec = importlib.util.spec_from_file_location("file_export_handler_test", SKILL_ROOT / "scripts" / "handler.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_ctx(workspace: Path, *, user_id: str = "alice", extra: dict | None = None):
    return SimpleNamespace(
        deps=SimpleNamespace(
            session_manager=SimpleNamespace(workspace_path=workspace),
            user_info=SimpleNamespace(user_id=user_id, tenant_id="default"),
            extra=extra if extra is not None else {},
        )
    )


def test_skill_frontmatter_and_json_schema_valid():
    """Validate SKILL.md YAML uniqueness, metadata, and JSON Schema contract."""
    text = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = text.split("---", 2)[1]
    node = yaml.compose(frontmatter)
    keys = [key.value for key, _ in node.value]
    assert len(keys) == len(set(keys))
    metadata = yaml.safe_load(frontmatter)
    assert metadata["name"] == "file-export"
    assert "provider_type" not in metadata
    assert metadata["tool_export_name"] == "export_file"
    assert metadata["tool_export_entrypoint"] == "scripts/handler.py:export_file_handler"
    assert metadata["tool_export_capability_class"] == "artifact:file_export"
    assert metadata["artifact_types"] == ["xlsx", "csv", "json", "md", "txt"]
    assert metadata["tool_export_result_mode"] == "llm"
    schema = json.loads(metadata["tool_export_parameters"])
    validator_for(schema).check_schema(schema)
    validator = validator_for(schema)(schema)
    assert validator.is_valid({"title": "Summary", "output_format": "txt", "content": "hello"})
    assert validator.is_valid({
        "title": "项目进度汇总",
        "output_format": "xlsx",
        "sheets": [{"name": "进度", "columns": ["任务", "状态"], "rows": [["开发", "完成"]]}],
    })
    assert not validator.is_valid({"title": "Bad", "output_format": "pdf"})


def test_multisheet_xlsx_chinese_and_english_and_formula_protection(tmp_path):
    """Export styled multi-sheet XLSX with language-aware chrome, CJK widths, and formula neutralization."""
    zh_spec = ExportSpec(
        title="项目进度汇总",
        subtitle="第一季度进展",
        sheets=[
            ExportSheet(
                name="任务清单",
                columns=["任务名称", "完成率", "公式测试"],
                column_types={"完成率": "percentage"},
                rows=[["接口联调", "0.85", "=CMD|'/c calc'!A0"], ["文档整理", 1, "+1+1"]],
                summary_metrics={"row_count": 2},
                metadata={"as_of": "2026-12-28T05:00:00Z", "coverage": {"complete": True, "fetched": 2, "total": 2}},
            ),
            ExportSheet(
                name="风险项",
                columns=["风险", "负责人"],
                rows=[["环境依赖", "张三"]],
            ),
        ],
    )
    res = export_file(zh_spec, tmp_path, format=ExportFormat.XLSX)
    assert res.filename == "项目进度汇总.xlsx"
    assert res.sheet_count == 2 and res.row_count == 3
    wb = load_workbook(res.path)
    try:
        assert wb.sheetnames == ["任务清单", "风险项", "报表元数据"]
        ws = wb["任务清单"]
        hdr = int(ws.freeze_panes[1:]) - 1
        intro = {r[0]: r[1] for r in ws.iter_rows(max_row=hdr - 1, values_only=True) if r[0]}
        assert intro["标题"] == "项目进度汇总"
        assert intro["关键指标 / 记录数"] == "2"
        assert ws.cell(hdr + 1, 2).value == 0.85
        assert ws.cell(hdr + 1, 2).number_format == "0.00%"
        assert ws.cell(hdr + 1, 3).value == "'=CMD|'/c calc'!A0"
        assert ws.cell(hdr + 1, 3).data_type == "s"
        assert wb["报表元数据"][1][0].value == "工作表"
    finally:
        wb.close()

    # English report with a Chinese proper noun in title stays English
    en_spec = ExportSpec(
        title="Tasks for 上海",
        sheets=[ExportSheet(name="Items", columns=["Name", "Status"], rows=[["Deploy", "Done"]])],
    )
    en_res = export_file(en_spec, tmp_path, format=ExportFormat.XLSX)
    wb2 = load_workbook(en_res.path)
    try:
        assert wb2.sheetnames == ["Items"]
        ws2 = wb2["Items"]
        assert ws2["A1"].value == "Title"
    finally:
        wb2.close()


def test_csv_txt_md_json_formats_and_edge_semantics(tmp_path):
    """Support CSV+metadata, MD, TXT (raw without formula mangling), and strict JSON."""
    # CSV with companion metadata + unique auto-suffixing
    csv_spec = ExportSpec(
        title="Orders",
        sheets=[ExportSheet(name="Orders", columns=["Item", "Note"], rows=[["A", "=1+1"]])],
    )
    csv_res = export_file(csv_spec, tmp_path, format=ExportFormat.CSV)
    assert csv_res.metadata_filename == "Orders.csv.metadata.json"
    assert "workspace://Orders.csv" in csv_res.summary
    assert "workspace://Orders.csv.metadata.json" in csv_res.summary
    with Path(csv_res.path).open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.reader(stream)) == [["Item", "Note"], ["A", "'=1+1"]]

    # Raw TXT preserves leading '=' and >4000 chars without spreadsheet truncation or escaping
    long_text = "=RAW_HEADER\n" + ("x" * 5000)
    txt_spec = ExportSpec(title="Notes", content=long_text, content_provided=True)
    txt_res = export_file(txt_spec, tmp_path, format=ExportFormat.TXT)
    assert Path(txt_res.path).read_text(encoding="utf-8") == long_text

    # Empty string TXT is valid when explicitly provided
    empty_txt = export_file(ExportSpec(title="Empty", content="", content_provided=True), tmp_path, format=ExportFormat.TXT)
    assert Path(empty_txt.path).read_text(encoding="utf-8") == ""

    # JSON supports "", 0, False, None, and Decimal; rejects NaN/Infinity
    for idx, val in enumerate(["", 0, False, None, {"amount": Decimal("12.5"), "formula": "=1+1"}]):
        jres = export_file(
            ExportSpec(title=f"Json_{idx}", content=val, content_provided=True),
            tmp_path,
            format=ExportFormat.JSON,
        )
        loaded = json.loads(Path(jres.path).read_text(encoding="utf-8"))
        if isinstance(val, dict):
            assert loaded == {"amount": "12.5", "formula": "=1+1"}
        else:
            assert loaded == val

    for bad_json in (float("nan"), float("inf"), {"x": Decimal("NaN")}):
        with pytest.raises(ValueError, match="NaN|Infinity|non-finite"):
            export_file(ExportSpec(title="BadJson", content=bad_json, content_provided=True), tmp_path, format=ExportFormat.JSON)

    # JSON rejects duplicate sheet column names instead of silently overwriting values
    dup_sheet = ExportSheet(name="Dup", columns=["amount", "amount"], rows=[[10, 20]])
    with pytest.raises(ValueError, match="unique column names"):
        export_file(ExportSpec(title="DupJson", sheets=[dup_sheet]), tmp_path, format=ExportFormat.JSON)

    # Raw Markdown content
    md_res = export_file(ExportSpec(title="Doc", content="# Hello\nWorld\n", content_provided=True), tmp_path, format=ExportFormat.MD)
    assert Path(md_res.path).read_text(encoding="utf-8") == "# Hello\nWorld\n"


@pytest.mark.parametrize("content,expected", [
    ('  {"title": "Summary", "records": [{"count": 2}]}\n', {"title": "Summary", "records": [{"count": 2}]}),
    ('\n [{"count": 2}, null, false]  ', [{"count": 2}, None, False]),
    ("[NOTE] summary", "[NOTE] summary"),
    ("  {plain text}  ", "  {plain text}  "),
])
def test_json_string_content_unwraps_only_objects_and_arrays(tmp_path, content, expected):
    """Decode stringified collections while preserving non-JSON text exactly."""
    result = export_file(
        ExportSpec(title="Content", content=content, content_provided=True),
        tmp_path,
        format=ExportFormat.JSON,
    )
    assert json.loads(Path(result.path).read_text(encoding="utf-8")) == expected


def test_json_string_content_preserves_non_json_nan_text(tmp_path):
    """Preserve NaN-like plain text while rejecting NaN in a JSON object."""
    result = export_file(
        ExportSpec(title="Content", content="[NaN is not a number]", content_provided=True),
        tmp_path,
        format=ExportFormat.JSON,
    )
    assert Path(result.path).read_text(encoding="utf-8") == '"[NaN is not a number]"\n'
    with pytest.raises(ValueError, match="NaN"):
        export_file(
            ExportSpec(title="Invalid", content='{"a": NaN}', content_provided=True),
            tmp_path,
            format=ExportFormat.JSON,
        )


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("template", ['{{"value": {token}}}', '[{token}]'])
def test_json_string_content_rejects_non_finite_constants(tmp_path, token, template):
    """Reject non-finite constants in stringified objects and arrays."""
    with pytest.raises(ValueError, match="JSON export does not allow NaN or Infinity values"):
        export_file(
            ExportSpec(title="Invalid", content=template.format(token=token), content_provided=True),
            tmp_path,
            format=ExportFormat.JSON,
        )


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("summary", [None, "Weekly summary"])
def test_handler_xlsx_compact_intro(tmp_path, language, summary):
    """Omit absent metadata and keep one separator before the styled, filtered table."""
    result = _load_handler().export_file_handler(
        _make_ctx(tmp_path),
        title="Tasks",
        output_format="xlsx",
        language=language,
        summary=summary,
        sheets=[{"name": "Tasks", "columns": ["Name", "Status"], "rows": [["Export", "Done"]]}],
    )
    assert result["success"] is True
    workbook = load_workbook(tmp_path / "users" / "alice" / "work_dir" / result["download_path"])
    try:
        worksheet = workbook["Tasks"]
        intro_count = 2 if summary else 1
        header_row = intro_count + 2
        labels = [row[0] for row in worksheet.iter_rows(max_row=header_row - 1, values_only=True)]
        assert not {"数据时间", "数据覆盖", "Source", "Coverage"}.intersection(labels)
        assert worksheet.cell(intro_count, 2).value == (summary or "Tasks")
        assert all(cell.value is None for cell in worksheet[header_row - 1])
        assert [cell.value for cell in worksheet[header_row]] == ["Name", "Status"]
        assert worksheet.cell(header_row, 1).font.bold
        assert worksheet.cell(header_row, 1).fill.fgColor.rgb == "0024476A"
        assert worksheet.freeze_panes == f"A{header_row + 1}"
        assert worksheet.auto_filter.ref == f"A{header_row}:B{header_row + 1}"
    finally:
        workbook.close()


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("metadata,expected_rows", [
    ({"as_of": "2026-12-28"}, 1),
    ({"source_tool": "test"}, 1),
    ({"coverage": {"complete": True, "fetched": 1, "total": 1}}, 1),
    ({"as_of": "2026-12-28", "coverage": {"complete": True, "fetched": 1, "total": 1}}, 2),
])
def test_compact_intro_preserves_provided_metadata(tmp_path, language, metadata, expected_rows):
    """Keep source and coverage rows independently when their metadata is provided."""
    result = export_file(
        ExportSpec(
            title="Tasks", language=language, compact_intro=True, metadata=metadata,
            sheets=[ExportSheet(name="Tasks", columns=["Name"], rows=[["Export"]])],
        ),
        tmp_path,
        format=ExportFormat.XLSX,
    )
    workbook = load_workbook(result.path)
    try:
        worksheet = workbook["Tasks"]
        labels = [row[0] for row in worksheet.iter_rows(values_only=True)]
        source_label, coverage_label = ("数据时间", "数据覆盖") if language == "zh" else ("Source", "Coverage")
        assert (source_label in labels) == bool(metadata.get("as_of") or metadata.get("source_tool"))
        assert (coverage_label in labels) == bool(metadata.get("coverage"))
        assert worksheet.freeze_panes == f"A{expected_rows + 4}"
    finally:
        workbook.close()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_default_intro_preserves_legacy_layout(tmp_path, language):
    """Keep legacy metadata placeholders and row-eight headers by default."""
    result = export_file(
        ExportSpec(title="Tasks", language=language, sheets=[
            ExportSheet(name="Tasks", columns=["Name", "Status"], rows=[["Export", "Done"]]),
        ]),
        tmp_path,
        format=ExportFormat.XLSX,
    )
    workbook = load_workbook(result.path)
    try:
        worksheet = workbook["Tasks"]
        expected = (["数据时间", "未知"], ["数据覆盖", "未提供"]) if language == "zh" else (
            ["Source", "Unknown / Unknown"], ["Coverage", "Not provided."],
        )
        assert [cell.value for cell in worksheet[2]] == expected[0]
        assert [cell.value for cell in worksheet[3]] == expected[1]
        assert [cell.value for cell in worksheet[8]] == ["Name", "Status"]
        assert worksheet.freeze_panes == "A9"
        assert worksheet.auto_filter.ref == "A8:B9"
    finally:
        workbook.close()


def test_mutual_exclusion_size_cap_and_safe_filenames(tmp_path):
    """Reject sheets+content together, oversized raw payloads, and unsafe filenames."""
    sheet = ExportSheet(name="S", columns=["A"], rows=[["1"]])
    with pytest.raises(ValueError, match="not both"):
        export_file(ExportSpec(title="Both", sheets=[sheet], content="hi", content_provided=True), tmp_path, format=ExportFormat.TXT)
    with pytest.raises(ValueError, match="at least one sheet"):
        export_file(ExportSpec(title="NoSheet", content="hi", content_provided=True), tmp_path, format=ExportFormat.XLSX)
    with pytest.raises(ValueError, match="exactly one sheet"):
        export_file(ExportSpec(title="TwoCsv", sheets=[sheet, sheet]), tmp_path, format=ExportFormat.CSV)
    with pytest.raises(ValueError, match="byte limit"):
        export_file(ExportSpec(title="Huge", content="a" * (MAX_CONTENT_BYTES + 1), content_provided=True), tmp_path, format=ExportFormat.TXT)
    assert ".." not in safe_title_stem("Costs Jan..Mar")
    for bad_name in ("../escape.txt", "CON.txt", "a:b.txt", "bad?.txt"):
        with pytest.raises(ValueError, match="safe basename"):
            export_file(ExportSpec(title="Safe", content="ok", content_provided=True), tmp_path, format=ExportFormat.TXT, output_filename=bad_name)


def test_handler_strict_work_dir_and_download_contract(tmp_path):
    """Enforce strict identity-bound work_dir, reject conflicts/anonymous users, and return relative download paths."""
    handler = _load_handler()

    # Valid export returns relative download_path and workspace:// link without leaking host paths
    ctx = _make_ctx(tmp_path, user_id="alice")
    res = handler.export_file_handler(
        ctx,
        title="周报汇总",
        output_format="xlsx",
        sheets=[{"name": "进度", "columns": ["事项", "状态"], "rows": [["重构", "已完成"]]}],
    )
    assert res["success"] is True
    assert res["download_path"] == "周报汇总.xlsx"
    assert res["artifact_path"] == "周报汇总.xlsx"
    assert "workspace://" in res["output"]
    assert str(tmp_path) not in json.dumps(res)
    assert (tmp_path / "users" / "alice" / "work_dir" / "周报汇总.xlsx").is_file()

    # Explicit JSON null content works via handler sentinel
    null_res = handler.export_file_handler(ctx, title="NullDoc", output_format="json", content=None)
    assert null_res["success"] is True
    assert json.loads((tmp_path / "users" / "alice" / "work_dir" / null_res["download_path"]).read_text(encoding="utf-8")) is None

    # Anonymous or missing user_id rejected even if extra.work_dir is present (no fallback!)
    bad_ctx = _make_ctx(tmp_path, user_id="anonymous", extra={"work_dir": str(tmp_path / "other")})
    rejected = handler.export_file_handler(bad_ctx, title="NoAuth", output_format="txt", content="x")
    assert rejected["success"] is False
    assert str(tmp_path) not in json.dumps(rejected)

    # Conflicting extra.work_dir rejected
    conflict_ctx = _make_ctx(tmp_path, user_id="alice", extra={"work_dir": str(tmp_path / "users" / "bob" / "work_dir")})
    conflict = handler.export_file_handler(conflict_ctx, title="Conflict", output_format="txt", content="x")
    assert conflict["success"] is False and "conflicts" in conflict["error"]


def test_smartcmp_declares_shared_package_and_imports_without_sibling_fallback():
    """Verify SmartCMP-Provider declares atlasclaw-file-export and imports the installed module cleanly."""
    import tomllib

    provider_root = SKILL_ROOT.parents[1] / "providers" / "SmartCMP-Provider"
    pyproject = tomllib.loads((provider_root / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject["project"]["dependencies"]
    assert any(dep.startswith("atlasclaw-file-export") for dep in deps)

    import atlasclaw_file_export.engine as shared_engine
    import smartcmp_provider._file_export_engine as provider_loader

    assert provider_loader._engine is shared_engine
    assert provider_loader.export_file is shared_engine.export_file
    assert provider_loader.sanitize_spreadsheet_cell is shared_engine.sanitize_spreadsheet_cell
