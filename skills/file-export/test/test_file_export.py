# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""Standalone contract, security, format, and handler tests for the generic file-export skill."""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import json
import os
import sys
import shutil
import subprocess
from urllib.parse import quote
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
    result = asyncio.run(_load_handler().export_file_handler(
        _make_ctx(tmp_path),
        title="Tasks",
        output_format="xlsx",
        language=language,
        summary=summary,
        sheets=[{"name": "Tasks", "columns": ["Name", "Status"], "rows": [["Export", "Done"]]}],
    ))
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
    res = asyncio.run(handler.export_file_handler(
        ctx,
        title="周报汇总",
        output_format="xlsx",
        sheets=[{"name": "进度", "columns": ["事项", "状态"], "rows": [["重构", "已完成"]]}],
    ))
    assert res["success"] is True
    assert res["download_path"] == "周报汇总.xlsx"
    assert res["artifact_path"] == "周报汇总.xlsx"
    assert "workspace://" in res["output"]
    assert str(tmp_path) not in json.dumps(res)
    assert (tmp_path / "users" / "alice" / "work_dir" / "周报汇总.xlsx").is_file()

    # Explicit JSON null content works via handler sentinel
    null_res = asyncio.run(handler.export_file_handler(ctx, title="NullDoc", output_format="json", content=None))
    assert null_res["success"] is True
    assert json.loads((tmp_path / "users" / "alice" / "work_dir" / null_res["download_path"]).read_text(encoding="utf-8")) is None

    # Anonymous or missing user_id rejected even if extra.work_dir is present (no fallback!)
    bad_ctx = _make_ctx(tmp_path, user_id="anonymous", extra={"work_dir": str(tmp_path / "other")})
    rejected = asyncio.run(handler.export_file_handler(bad_ctx, title="NoAuth", output_format="txt", content="x"))
    assert rejected["success"] is False
    assert str(tmp_path) not in json.dumps(rejected)

    # Conflicting extra.work_dir rejected
    conflict_ctx = _make_ctx(tmp_path, user_id="alice", extra={"work_dir": str(tmp_path / "users" / "bob" / "work_dir")})
    conflict = asyncio.run(handler.export_file_handler(conflict_ctx, title="Conflict", output_format="txt", content="x"))
    assert conflict["success"] is False and "conflicts" in conflict["error"]


def test_installed_engine_import_without_sibling_fallback(tmp_path):
    """Load the provider adapter in isolation using a temporary installed package copy."""
    installed = tmp_path / "site-packages"
    shutil.copytree(ENGINE_SRC / "atlasclaw_file_export", installed / "atlasclaw_file_export",
                    ignore=shutil.ignore_patterns("__pycache__"))
    adapter = tmp_path / "isolated" / "provider" / "src" / "smartcmp_provider" / "_file_export_engine.py"
    adapter.parent.mkdir(parents=True)
    original = SKILL_ROOT.parents[1] / "providers" / "SmartCMP-Provider" / "src" / "smartcmp_provider" / "_file_export_engine.py"
    shutil.copyfile(original, adapter)
    code = """
import importlib.util
import sys
from pathlib import Path
installed, adapter, source = sys.argv[1:]
assert source not in sys.path
sys.path.insert(0, installed)
spec = importlib.util.spec_from_file_location("_file_export_engine", adapter)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
import atlasclaw_file_export.engine as engine
assert Path(engine.__file__).is_relative_to(Path(installed))
assert module._engine is engine
assert module.export_file is engine.export_file
assert source not in sys.path
assert not hasattr(module, "_sibling_src")
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(installed), str(adapter), str(ENGINE_SRC)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("user_id", ["alice@example.com", "auth0|123", "oidc:sub"])
def test_quoted_identity_and_matching_work_dir(tmp_path, user_id):
    """Use Core-compatible percent encoding for runtime user directories."""
    expected = tmp_path / "users" / quote(user_id, safe="-._~") / "work_dir"
    ctx = _make_ctx(tmp_path, user_id=user_id, extra={"work_dir": str(expected)})
    result = asyncio.run(_load_handler().export_file_handler(ctx, title="Identity", output_format="txt", content="ok"))
    assert result["success"] is True
    assert (expected / result["download_path"]).read_text(encoding="utf-8") == "ok"


@pytest.mark.parametrize("user_id", [None, 123, "", " alice", "alice ", "alice.", "anonymous", "atlasclaw-user",
                                     ".", "..", "a..b", "a/b", "a\\b", "a\x00b", "a\x7fb", "CON"])
def test_invalid_identity_does_not_create_directories(tmp_path, user_id):
    """Reject invalid identities before filesystem mutation."""
    with pytest.raises(ValueError):
        _load_handler().trusted_work_dir(_make_ctx(tmp_path, user_id=user_id))
    assert not (tmp_path / "users").exists()


def test_conflicting_extra_rejected_before_mkdir(tmp_path):
    """Validate runtime work_dir and raw traversal before creating user directories."""
    handler = _load_handler()
    for extra in (tmp_path / "other", tmp_path / "users" / "alice" / ".." / "alice" / "work_dir"):
        with pytest.raises(ValueError):
            handler.trusted_work_dir(_make_ctx(tmp_path, extra={"work_dir": str(extra)}))
        assert not (tmp_path / "users").exists()
    with pytest.raises(ValueError, match="parent traversal"):
        handler.trusted_work_dir(_make_ctx(tmp_path / ".." / tmp_path.name))


@pytest.mark.parametrize("fmt", ["xlsx", "csv", "md", "txt", "json"])
def test_nullable_content_with_sheets_and_csv_paths(tmp_path, fmt):
    """Treat nullable content as absent with sheets and expose both CSV artifacts."""
    result = asyncio.run(_load_handler().export_file_handler(
        _make_ctx(tmp_path), title="Nullable", output_format=fmt, content=None,
        sheets=[{"name": "Items", "columns": ["Name"], "rows": [["one"]]}],
    ))
    assert result["success"] is True
    expected = ["Nullable.csv", "Nullable.csv.metadata.json"] if fmt == "csv" else f"Nullable.{fmt}"
    assert result["download_path"] == result["artifact_path"] == expected
    for name in expected if isinstance(expected, list) else [expected]:
        assert (tmp_path / "users" / "alice" / "work_dir" / name).is_file()


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), Decimal("NaN"),
                                Decimal("Infinity"), Decimal("-Infinity")])
@pytest.mark.parametrize("nested", [False, True])
def test_tabular_non_finite_rejected_before_output(tmp_path, fmt, bad, nested):
    """Reject non-finite cells recursively before stringification and file creation."""
    value = {"values": [bad]} if nested else bad
    spec = ExportSpec(title="Finite", sheets=[ExportSheet(name="S", columns=["Value"], rows=[[value]])])
    with pytest.raises(ValueError, match="NaN|Infinity|non-finite"):
        export_file(spec, tmp_path, format=fmt)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
def test_plain_nan_string_allowed(tmp_path, fmt):
    """Keep ordinary NaN strings as text even with numeric column hints."""
    spec = ExportSpec(title="Text", sheets=[ExportSheet(name="S", columns=["Value"],
                      column_types={"Value": "decimal"}, rows=[["NaN"]])])
    result = export_file(spec, tmp_path, format=fmt)
    if fmt == ExportFormat.XLSX:
        workbook = load_workbook(result.path)
        try:
            assert workbook["S"].cell(9, 1).value == "NaN"
        finally:
            workbook.close()
    else:
        with Path(result.path).open(encoding="utf-8-sig", newline="") as stream:
            assert list(csv.reader(stream))[-1] == ["NaN"]


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
@pytest.mark.parametrize("columns", [["=A", "'=A"], ["x" * 4000 + "a", "x" * 4000 + "b"], ["\x01"], [" "]])
def test_sanitized_header_collisions_and_blanks(tmp_path, fmt, columns):
    """Reject headers that become blank or duplicate after spreadsheet sanitization."""
    with pytest.raises(ValueError, match="Display headers must be nonblank and unique after sanitization"):
        export_file(ExportSpec(title="Headers", sheets=[ExportSheet(name="S", columns=columns)]), tmp_path, format=fmt)
    assert not list(tmp_path.iterdir())


def test_markdown_headers_preserve_delta(tmp_path):
    """Keep Markdown headers independent from spreadsheet formula sanitization."""
    result = export_file(ExportSpec(title="Delta", sheets=[ExportSheet(name="S", columns=["+/- Delta"])]),
                         tmp_path, format=ExportFormat.MD)
    assert "| +/- Delta |" in Path(result.path).read_text(encoding="utf-8")


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
def test_tabular_cell_budget_precedes_workbook(tmp_path, monkeypatch, fmt):
    """Reject too many cells before any workbook or output file allocation."""
    import openpyxl

    def unexpected_workbook():
        pytest.fail("Workbook must not be constructed for oversized input")

    monkeypatch.setattr(openpyxl, "Workbook", unexpected_workbook)
    sheet = ExportSheet(name="S", columns=[f"C{i}" for i in range(50)], rows=[[0] * 50] * 4000)
    with pytest.raises(ValueError, match="cell limit"):
        export_file(ExportSpec(title="Cells", sheets=[sheet]), tmp_path, format=fmt)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
@pytest.mark.parametrize("field", ["title", "subtitle", "headers", "summary_metrics", "metadata", "cells"])
def test_tabular_byte_budget_before_serialization(tmp_path, monkeypatch, fmt, field):
    """Bound all tabular inputs before display conversion or workbook construction."""
    import atlasclaw_file_export.engine as engine
    import openpyxl

    monkeypatch.setattr(engine, "MAX_CONTENT_BYTES", 1024)
    def unexpected_workbook():
        pytest.fail("Workbook must not be constructed for oversized input")
    monkeypatch.setattr(openpyxl, "Workbook", unexpected_workbook)
    large = "x" * 1025
    sheet = ExportSheet(name="S", columns=[large if field == "headers" else "Value"],
                        rows=[[{"nested": [large]} if field == "cells" else "ok"]],
                        summary_metrics={"metric": large} if field == "summary_metrics" else {},
                        metadata={"source": large} if field == "metadata" else {})
    spec = ExportSpec(title=large if field == "title" else "Bytes", subtitle=large if field == "subtitle" else "", sheets=[sheet])
    with pytest.raises(ValueError, match="byte limit"):
        export_file(spec, tmp_path, format=fmt, output_filename=f"bounded.{fmt.value}")
    assert not list(tmp_path.iterdir())


def test_csv_companion_shares_byte_budget(tmp_path, monkeypatch):
    """Include companion metadata in the same budget as the CSV table."""
    import atlasclaw_file_export.engine as engine

    monkeypatch.setattr(engine, "MAX_CONTENT_BYTES", 1024)
    spec = ExportSpec(title="Bytes", sheets=[ExportSheet(name="S", columns=["Value"], metadata={"source": "x" * 600})])
    with pytest.raises(ValueError, match="byte limit"):
        export_file(spec, tmp_path, format=ExportFormat.CSV)


@pytest.mark.parametrize("filename", [" leading.xlsx", "trailing.xlsx ", ".xlsx", ".hidden.xlsx", "~tilde.xlsx",
                                      "x" * 251 + ".xlsx", "\u4e2d" * 84 + ".xlsx", "\ud800.xlsx"])
def test_filename_boundaries(tmp_path, filename):
    """Reject hidden, ambiguous, oversized, and invalid UTF-8 basenames."""
    with pytest.raises(ValueError):
        export_file(ExportSpec(title="Safe", sheets=[ExportSheet(name="S", columns=["A"])]),
                    tmp_path, output_filename=filename)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fmt", [ExportFormat.XLSX, ExportFormat.CSV])
def test_filename_suffix_headroom(tmp_path, fmt, monkeypatch):
    """Reserve room for collision suffixes, extensions, and CSV companions."""
    limit = 255 - len("_999") - len(f".{fmt.value}") - (len(".metadata.json") if fmt == ExportFormat.CSV else 0)
    spec = ExportSpec(title="Safe", sheets=[ExportSheet(name="S", columns=["A"])])
    with pytest.raises(ValueError, match="255 UTF-8 byte limit"):
        export_file(spec, tmp_path, format=fmt, output_filename="x" * (limit + 1))
    if os.name == "nt" and len(str(tmp_path)) + limit >= 250:
        # Stop at open after validating the exact ASCII boundary, without creating a long path.
        def stop_open(path, mode):
            assert path.name == "x" * limit + f".{fmt.value}"
            assert mode == "xb"
            raise OSError("Validated filename boundary")

        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", stop_open)
            with pytest.raises(OSError, match="Validated filename boundary"):
                export_file(spec, tmp_path, format=fmt, output_filename="x" * limit)
        return
    # Multibyte characters exercise the byte boundary without hitting Windows MAX_PATH.
    basename = "中" * (limit // 3) + "x" * (limit % 3)
    result = export_file(spec, tmp_path, format=fmt, output_filename=basename)
    assert result.filename == basename + f".{fmt.value}"


@pytest.mark.parametrize("title,language,is_zh", [("\u62a5\u8868", None, True), ("Report", None, False),
                                                 ("Report", "zh", True), ("\u62a5\u8868", "en", False)])
@pytest.mark.parametrize("fmt", [ExportFormat.CSV, ExportFormat.TXT])
def test_localized_summary(tmp_path, title, language, is_zh, fmt):
    """Honor explicit summary language overrides before structural auto-detection."""
    spec = ExportSpec(title=title, language=language,
                      sheets=[ExportSheet(name="S", columns=["A"])] if fmt == ExportFormat.CSV else [],
                      content="hello" if fmt == ExportFormat.TXT else None, content_provided=fmt == ExportFormat.TXT)
    result = export_file(spec, tmp_path, format=fmt)
    assert result.summary.startswith("\u5df2\u5bfc\u51fa" if is_zh else "Exported")
    assert f"[{result.filename}](workspace://{quote(result.filename)})" in result.summary
    if fmt == ExportFormat.CSV:
        label = "\u5143\u6570\u636e" if is_zh else "metadata"
        assert f"[{label}](workspace://{quote(result.metadata_filename)})" in result.summary


def _symlink_or_skip(link, target, *, directory=True):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        pytest.skip(f"Symlink creation is unavailable: {error}")


def test_symlinked_workspace_ancestor_allowed(tmp_path):
    """Allow trusted workspace ancestors to pass through symlinked mounts."""
    real = tmp_path / "real"
    workspace = real / "workspace"
    workspace.mkdir(parents=True)
    alias = tmp_path / "alias"
    _symlink_or_skip(alias, real)
    ctx = _make_ctx(alias / "workspace", extra={"work_dir": str(alias / "workspace" / "users" / "alice" / "work_dir")})
    result = asyncio.run(_load_handler().export_file_handler(ctx, title="Mounted", output_format="txt", content="ok"))
    assert result["success"] is True
    # Exercise the engine's lexical output boundary directly as well.
    export_file(ExportSpec(title="Direct", content="ok", content_provided=True),
                alias / "workspace" / "users" / "alice" / "work_dir", format=ExportFormat.TXT)


@pytest.mark.parametrize("segment", ["users", "work_dir", "file", "companion", "output_dir"])
def test_symlinks_inside_export_boundary_rejected(tmp_path, segment):
    """Reject interior links including dangling companion links before collision handling."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    work_dir = workspace / "users" / "alice" / "work_dir"
    if segment == "users":
        _symlink_or_skip(workspace / "users", target)
    elif segment in ("work_dir", "output_dir"):
        work_dir.parent.mkdir(parents=True)
        _symlink_or_skip(work_dir, target)
    else:
        work_dir.mkdir(parents=True)
        name = "Report.csv.metadata.json" if segment == "companion" else "Report.csv"
        _symlink_or_skip(work_dir / name, target / "missing", directory=False)
    if segment in ("users", "work_dir"):
        with pytest.raises(ValueError, match="symbolic links"):
            _load_handler().trusted_work_dir(_make_ctx(workspace))
    else:
        with pytest.raises(ValueError, match="symbolic links"):
            export_file(ExportSpec(title="Report", sheets=[ExportSheet(name="S", columns=["A"])]),
                        work_dir, format=ExportFormat.CSV)
    assert not list(target.iterdir())


def test_handler_offloads_filesystem_and_export(tmp_path, monkeypatch):
    """Run both workspace resolution and export outside the event-loop thread."""
    import threading

    handler = _load_handler()
    main_thread = threading.get_ident()
    seen = []
    original_work_dir, original_export = handler.trusted_work_dir, handler.export_file
    def work_dir(ctx):
        seen.append(threading.get_ident())
        return original_work_dir(ctx)
    def generate(*args, **kwargs):
        seen.append(threading.get_ident())
        return original_export(*args, **kwargs)
    monkeypatch.setattr(handler, "trusted_work_dir", work_dir)
    monkeypatch.setattr(handler, "export_file", generate)
    result = asyncio.run(handler.export_file_handler(_make_ctx(tmp_path), title="Thread", output_format="txt", content="ok"))
    assert result["success"] is True
    assert len(seen) == 2 and all(thread != main_thread for thread in seen)


def test_cell_budget_accumulates_across_sheets_and_allows_limit(tmp_path, monkeypatch):
    """Count headers and data across sheets, accepting exactly the configured limit."""
    import atlasclaw_file_export.engine as engine

    monkeypatch.setattr(engine, "MAX_TOTAL_CELLS", 6)
    sheet = ExportSheet(name="S", columns=["Value"], rows=[[1], [2]])
    result = export_file(ExportSpec(title="Boundary", sheets=[sheet, sheet]), tmp_path)
    assert result.row_count == 4
    with pytest.raises(ValueError, match="cell limit"):
        export_file(ExportSpec(title="Over", sheets=[sheet, sheet, sheet]), tmp_path)
    assert not (tmp_path / "Over.xlsx").exists()


def test_byte_budget_accumulates_across_fields(tmp_path, monkeypatch):
    """Combine individually small fields in one UTF-8 byte budget."""
    import atlasclaw_file_export.engine as engine

    monkeypatch.setattr(engine, "MAX_CONTENT_BYTES", 1024)
    spec = ExportSpec(title="x" * 400, subtitle="x" * 400, metadata={"source": "x" * 400},
                      sheets=[ExportSheet(name="S", columns=["Value"])])
    with pytest.raises(ValueError, match="byte limit"):
        export_file(spec, tmp_path)
    assert not list(tmp_path.iterdir())
