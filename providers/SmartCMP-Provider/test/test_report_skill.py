"""Builtin report, general export, and dataset adapter contracts."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from openpyxl import load_workbook
from jsonschema.validators import validator_for

from smartcmp_provider.domain.reports import sanitize_spreadsheet_cell
from smartcmp_provider.models.datasets import make_dataset
from smartcmp_provider.models.reports import BuiltinReportId, BuiltinReportQuery, CustomReportSheet, CustomReportSpec, ReportFormat
from smartcmp_provider.operations.reports import BUILTIN_ENDPOINTS
from smartcmp_provider.services import reports
from smartcmp_provider.services.dataset_store import DatasetScope, DatasetStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("report_id", list(BuiltinReportId))
async def test_builtin_endpoint_allowlist(report_id):
    """Use only verified relative endpoints; retain genuine zero-valued rows."""
    client = SimpleNamespace(request_json=AsyncMock(return_value=[{"Count": 0}]))
    result = await reports.query_builtin_report(client, BuiltinReportQuery(report_id=report_id))
    client.request_json.assert_awaited_once_with("GET", BUILTIN_ENDPOINTS[report_id], params={})
    assert result.rows == [{"Count": 0}] and result.coverage.complete
    assert not BUILTIN_ENDPOINTS[report_id].startswith("/platform-api")


@pytest.mark.asyncio
@pytest.mark.parametrize("rows,expected", [
    ([{"Name": "", "Count": None}], []), ([{"Name": "", "Count": 0}], [{"Name": "", "Count": 0}]),
    ([{"Name": ""}, {"Name": ""}], [{"Name": ""}, {"Name": ""}]),
])
async def test_empty_report_cleanup_only_single_all_empty(rows, expected):
    """Only the exact single-row emptyReport placeholder is removed."""
    client = SimpleNamespace(request_json=AsyncMock(return_value=rows))
    result = await reports.query_builtin_report(client, BuiltinReportQuery(report_id="ippool"))
    assert result.rows == expected and result.coverage.fetched == len(expected)


def test_builtin_rejects_unlisted_ids_and_parameters():
    """Reject arbitrary endpoints and inappropriate optional parameters before a request."""
    for query in ({"report_id": "/stats/arbitrary"}, {"report_id": "ippool", "params": {"accountId": "x"}},
                  {"report_id": "cost_center_charge", "params": {"ownerId": "x"}}):
        with pytest.raises(ValueError):
            BuiltinReportQuery(**query)
    assert BuiltinReportQuery(report_id="cost_center_charge", params={"costCenterId": "c", "startDate": "2026-01-01"})
    assert BuiltinReportQuery(report_id="public_cloud_account_cost", params={"accountId": "a", "endDate": "2026-01-31"})


@pytest.fixture
def report_spec():
    """Provide one inline sheet with malicious-looking text and real numeric data."""
    return CustomReportSpec(title="Example", sheets=[CustomReportSheet(
        name="Data", columns=["Name", "Amount"], rows=[["=SUM(1,1)", -12.5]],
    )])


@pytest.mark.parametrize("value", ["=1+1", "+CMD", "-CMD", "@SUM(1)", " \t=1", "\tname", "\rname", "\n=1"])
def test_formula_injection_neutralized(value):
    """Formula-leading text is escaped while numeric values remain numeric."""
    assert sanitize_spreadsheet_cell(value).startswith("'")
    assert sanitize_spreadsheet_cell(-2.5) == -2.5


@pytest.mark.parametrize("illegal", ["\x01", "\ufffe", "\uffff", "\ud800", "\udfff"])
def test_xlsx_strips_xml_illegal_characters(tmp_path, illegal):
    """Round-trip cleaned cells and unique sheet names while preserving formula protection."""
    spec = CustomReportSpec(title="Example", sheets=[CustomReportSheet(
        name=name, columns=[illegal + "=Header"], rows=[[illegal + "=1+1"]],
    ) for name in ["Data" + illegal, "Data"]])
    result = reports.export_custom_report(spec, tmp_path)
    workbook = load_workbook(result.path)
    try:
        assert workbook.sheetnames == ["Data", "Data_2"]
        for sheet in workbook:
            header = int(sheet.freeze_panes[1:]) - 1
            assert sheet.cell(header, 1).value == "'=Header"
            assert sheet.cell(header + 1, 1).value == "'=1+1"
            assert sheet.cell(header + 1, 1).data_type == "s"
    finally:
        workbook.close()


@pytest.mark.parametrize("illegal", ["\ufffe", "\uffff", "\ud800"])
def test_xml_cleanup_precedes_header_validation(transform_source, illegal):
    """Reject blank or colliding labels after stripping XML-illegal characters."""
    store, ref = transform_source
    for labels in [{"left": illegal}, {"left": "A" + illegal, "right": "A"}]:
        with pytest.raises(ValueError, match="blank|unique after sanitization"):
            reports.compose_report("Report", [{"dataset_ref": ref, "column_labels": labels}], [], store)


def test_multisheet_dataset_export_preserves_all_rows_and_source_metadata(tmp_path):
    """Use complete snapshots rather than previews and keep partial warnings on each sheet."""
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    first = make_dataset("Capacity", "capacity_query", [{"Name": str(i), "Amount": i} for i in range(20)],
                         query_params={}, total=20, complete=True, unit="ratio")
    second = make_dataset("Billing", "billing_query", [{"Name": "=HYPERLINK(1)", "Amount": 1}],
                          query_params={"period": "last_month"}, total=10, complete=False, reason="Page limit", currency="USD")
    refs = [store.save(first), {"dataset_ref": store.save(second), "sheet_name": "Cost/Sheet"}]
    spec = reports.compose_report("Operations", refs, [], store, "Current evidence")
    result = reports.export_custom_report(spec, tmp_path, output_filename="operations.xlsx")
    assert result.row_count == 21 and result.sheet_count == 2
    workbook = load_workbook(result.path)
    assert workbook.sheetnames == ["Capacity", "Cost_Sheet", "Metadata"]
    for sheet in workbook.worksheets[:2]:
        cells = [cell for row in sheet for cell in row]
        assert not any(cell.data_type == "f" for cell in cells)
        assert sheet.freeze_panes and sheet.auto_filter.ref
        text = " ".join(str(cell.value) for cell in cells)
        assert "Source" in text and "Coverage" in text
    text = " ".join(str(cell.value) for row in workbook["Cost_Sheet"] for cell in row)
    assert "Partial source coverage" in text and "USD" in text
    workbook.close()
    markdown = reports.export_custom_report(spec, tmp_path, format="md")
    assert "Partial source coverage" in Path(markdown.path).read_text(encoding="utf-8")


def test_csv_single_table_and_metadata(tmp_path, report_spec):
    """CSV is one protected UTF-8 table with separate provenance metadata."""
    result = reports.export_custom_report(report_spec, tmp_path, format="csv")
    data = Path(result.path).read_text(encoding="utf-8-sig")
    assert data.startswith("Name,Amount") and "'=SUM(1,1)" in data
    metadata = Path(result.path + ".metadata.json")
    assert json.loads(metadata.read_text(encoding="utf-8"))["title"] == "Example"
    second = reports.export_custom_report(report_spec, tmp_path, format="csv")
    assert second.filename != result.filename
    spec = report_spec.model_copy(update={"sheets": report_spec.sheets * 2})
    with pytest.raises(ValueError, match="exactly one"):
        reports.export_custom_report(spec, tmp_path, format="csv")


def test_inline_sections_can_accompany_snapshot_sheets(tmp_path):
    """Combine stored source data and inline analysis without dropping either table."""
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    dataset = make_dataset("Source", "source_query", [{"Count": 3}], query_params={}, total=1, complete=True)
    ref = store.save(dataset)
    spec = reports.compose_report("Combined", [ref], [{"name": "Notes", "columns": ["Conclusion"],
                                  "rows": [["Review capacity"]]}], store)
    assert len(spec.sheets) == 2
    assert spec.sheets[0].metadata["source_tool"] == "source_query"
    assert spec.sheets[1].rows == [["Review capacity"]]


@pytest.mark.asyncio
async def test_builtin_malformed_payload_is_not_reported_as_empty():
    """Unexpected payloads fail rather than producing a false complete-empty report."""
    client = SimpleNamespace(request_json=AsyncMock(return_value={"unexpected": "payload"}))
    with pytest.raises(ValueError, match="Invalid builtin report"):
        await reports.query_builtin_report(client, BuiltinReportQuery(report_id="ippool"))


@pytest.mark.parametrize("filename", ["../bad.md", "D:\\bad.md", "file:stream", "CON.md", "bad?.md", "bad.md ", "CONIN$.md", "AUX .md", "COM1.md", "LPT1.md"])
def test_export_rejects_unsafe_filenames(tmp_path, report_spec, filename):
    """Reject traversal, alternate streams, device names, and unsafe Windows basenames."""
    with pytest.raises(ValueError, match="safe basename"):
        reports.export_custom_report(report_spec, tmp_path, format="md", output_filename=filename)
    assert not list(tmp_path.iterdir())


def test_export_rejects_mismatched_rows_and_traversal(tmp_path, report_spec):
    """Invalid table widths and parent traversal fail before output creation."""
    with pytest.raises(ValueError, match="parent traversal"):
        reports.export_custom_report(report_spec, tmp_path / "child" / "..", format="md")
    report_spec.sheets[0].rows = [["short"]]
    with pytest.raises(ValueError, match="Row width"):
        reports.export_custom_report(report_spec, tmp_path, format="xlsx")


@pytest.fixture
def report_adapter(isolated_provider_import_state):
    """Load the real report adapter without introducing a test-only implementation."""
    spec = importlib.util.spec_from_file_location("report_adapter_tests", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _context(workspace):
    return SimpleNamespace(deps=SimpleNamespace(session_manager=SimpleNamespace(workspace_path=workspace),
        user_info=SimpleNamespace(user_id="user", tenant_id="tenant"), session_key="session",
        extra={"provider_instance_name": "instance"}))


@pytest.mark.asyncio
async def test_adapter_query_export_chain_without_requery(tmp_path, report_adapter, monkeypatch):
    """A persisted query ref exports all rows and refuses cross-session reuse without re-query."""
    import _dataset_adapter
    ctx = _context(tmp_path)
    dataset = make_dataset("Builtin", "smartcmp_query_builtin_report", [{"Name": str(i)} for i in range(15)],
                           query_params={}, total=15, complete=True)
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance", ui_base_url="https://example.org"), trace_id="trace"))
    operation = AsyncMock(return_value=(dataset, request))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", operation)
    result = await report_adapter.query_builtin_report(ctx, "ippool")
    assert result["success"] and "preview" not in result
    assert len([line for line in result["output"].splitlines() if line.startswith("| ")]) == 12
    ref = result["dataset_ref"]
    exported = await report_adapter.export_custom_report(ctx, title="Combined", dataset_refs=[ref], output_format="md")
    assert exported["success"] and "workspace://" in exported["output"]
    path = tmp_path / "users/user/work_dir" / exported["download_path"]
    assert "14" in path.read_text(encoding="utf-8")
    assert str(tmp_path) not in json.dumps(exported)
    ctx.deps.session_key = "other"
    rejected = await report_adapter.export_custom_report(ctx, title="Combined", dataset_refs=[ref])
    assert not rejected["success"] and "scope mismatch" in rejected["error"]
    operation.assert_awaited_once()


@pytest.mark.asyncio
async def test_adapter_csv_multi_ref_rejected_before_read(tmp_path, report_adapter):
    """A multi-table CSV request fails clearly before reading its references."""
    result = await report_adapter.export_custom_report(_context(tmp_path), title="Invalid", output_format="csv", dataset_refs=["ds_a", "ds_b"])
    assert not result["success"] and "exactly one" in result["error"]


@pytest.mark.parametrize("skill", ["report", "resource-pool", "alarm", "cost-optimization"])
def test_skill_schemas_and_new_tools_use_llm_provider_capability(skill):
    """Validate JSON schemas and LLM data-chaining metadata for every new query/export tool."""
    text = (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    node = yaml.compose(text.split("---", 2)[1])
    keys = [key.value for key, _ in node.value]
    assert len(keys) == len(set(keys))
    metadata = yaml.safe_load(text.split("---", 2)[1])
    new_names = {"smartcmp_query_builtin_report", "smartcmp_export_custom_report", "smartcmp_query_billing_analysis",
                 "smartcmp_get_resource_pool_usage", "smartcmp_summarize_alerts", "smartcmp_summarize_cost_recommendations"}
    seen = set()
    for key, name in metadata.items():
        if not (key.startswith("tool_") and key.endswith("_name")):
            continue
        prefix = key.removesuffix("_name")
        schema = json.loads(metadata[f"{prefix}_parameters"])
        validator_for(schema).check_schema(schema)
        if name in new_names:
            seen.add(name)
            assert metadata[f"{prefix}_result_mode"] == "llm"
            assert metadata[f"{prefix}_capability_class"] == "provider:smartcmp"
            description = metadata[f"{prefix}_description"]
            assert len(description) <= 260 and "dataset_ref" in description
    assert seen == (new_names if skill == "report" else set())
    if skill == "report":
        for prefix in ("billing", "capacity", "alerts", "savings", "builtin"):
            assert metadata[f"tool_{prefix}_read_only"] is True
        assert metadata.get("tool_export_read_only") is not True
        assert {key for key in metadata if key.endswith("_name") and key.startswith("tool_")} == {
            f"tool_{prefix}_name" for prefix in ("billing", "capacity", "alerts", "savings", "builtin", "export")
        }
    assert "smartcmp_query_statistics" not in text
    if skill == "resource-pool":
        assert metadata["tool_list_result_mode"] == "tool_only_ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("report_id", ["expired_resource", "overview_resource", "ippool"])
@pytest.mark.parametrize("value", [None, "", " \t\r\n", 0, 0.0, False])
async def test_placeholder_timestamp_preserves_headers_and_zero_values(report_id, value):
    """Ignore report generation metadata while preserving real columns and valid zero values."""
    raw = {"Name": "  ", "Count": value, "reportDate": "2026-12-24T12:00:00Z"}
    client = SimpleNamespace(request_json=AsyncMock(return_value=[raw]))
    result = await reports.query_builtin_report(client, BuiltinReportQuery(report_id=report_id))
    empty = value is None or (isinstance(value, str) and not value.strip())
    assert result.columns == list(raw)
    assert result.rows == ([] if empty else [raw])
    assert result.summary["row_count"] == result.coverage.fetched == result.coverage.total == (0 if empty else 1)


@pytest.mark.parametrize("rows", [[], [["item", 0]]])
def test_xlsx_exact_header_style_filter_and_freeze_row(tmp_path, rows):
    """Style the actual header after the blank separator, including an empty table."""
    spec = CustomReportSpec(title="Headers", sheets=[CustomReportSheet(
        name="Table", columns=["Name", "Count"], rows=rows,
    )])
    result = reports.export_custom_report(spec, tmp_path)
    workbook = load_workbook(result.path)
    try:
        sheet = workbook.active
        header_row = 8
        assert [cell.value for cell in sheet[header_row]] == ["Name", "Count"]
        assert all(cell.value is None for cell in sheet[header_row - 1])
        for cell in sheet[header_row]:
            assert cell.font.bold and cell.font.color.rgb == "00FFFFFF"
            assert cell.fill.fgColor.rgb == "0024476A"
            assert cell.alignment.horizontal == "center"
        assert sheet.freeze_panes == "A9"
        assert sheet.auto_filter.ref == f"A8:B{8 + len(rows)}"
    finally:
        workbook.close()


def test_xlsx_strips_illegal_xml_controls_before_formula_sanitization(tmp_path):
    """Remove illegal controls from metadata, headers, and cells without enabling formulas."""
    assert sanitize_spreadsheet_cell("\x01=1+1") == "'=1+1"
    assert sanitize_spreadsheet_cell("line\tpart\nnext") == "line\tpart\nnext"
    spec = CustomReportSpec(title="Title\x01suffix", sheets=[CustomReportSheet(
        name="Data", columns=["Name\x01suffix"], rows=[["name\x01suffix"]],
    )])
    result = reports.export_custom_report(spec, tmp_path)
    workbook = load_workbook(result.path)
    try:
        sheet = workbook.active
        assert sheet["B1"].value == "Titlesuffix"
        assert sheet["A8"].value == "Namesuffix"
        assert sheet["A9"].value == "namesuffix"
    finally:
        workbook.close()


def test_billing_skill_and_model_category_contracts_match():
    """Make the default distribution and explicit ranking/trend categories discoverable."""
    from smartcmp_provider.models.billing import BillingQuery

    text = (ROOT / "skills/report/SKILL.md").read_text(encoding="utf-8")
    metadata = yaml.safe_load(text.split("---", 2)[1])
    category = json.loads(metadata["tool_billing_parameters"])["properties"]["category"]
    model_category = BillingQuery.model_json_schema()["properties"]["category"]
    assert category["default"] == model_category["default"] == "COST_AGGREGATE"
    for description in (category["description"], model_category["description"], metadata["tool_billing_description"]):
        assert all(term in description for term in ("COST_AGGREGATE", "TOP_SPEND", "COST_TREND", "DAY", "WEEK", "MONTH"))


@pytest.fixture
def transform_source(tmp_path):
    """Provide a stored dataset with numeric types and raw columns for transformations."""
    dataset = make_dataset("Data", "query", [{"id": "internal", "left": "0.3", "right": "0.1", "status": "ok"}],
                           query_params={}, total=1, complete=True,
                           column_types={"left": "decimal", "right": "decimal", "status": "text"})
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    return store, store.save(dataset)


def test_selected_labels_types_and_snapshot_integrity(transform_source):
    """Reorder and rename data and types together without changing the stored snapshot."""
    store, ref = transform_source
    sheet = reports.compose_report("Report", [{"dataset_ref": ref, "columns": ["status", "left"],
        "column_labels": {"status": "State", "left": "Amount"}}], [], store).sheets[0]
    assert sheet.columns == ["State", "Amount"]
    assert sheet.rows == [{"State": "ok", "Amount": "0.3"}]
    assert sheet.column_types == {"State": "text", "Amount": "decimal"}
    assert store.read(ref).columns == ["id", "left", "right", "status"]


@pytest.mark.parametrize("options", [
    {"columns": []}, {"columns": ["left", "left"]}, {"columns": ["missing"]},
    {"columns": "left"}, {"columns": [1]}, {"columns": None}, {"unknown": True},
    {"column_labels": {"missing": "Unknown"}}, {"column_labels": {"left": " "}},
    {"column_labels": {"left": "\x01"}}, {"column_labels": {"left": "\x01\t"}}, {"column_labels": {"left": "status"}},
    {"column_labels": {"left": "A\x01", "right": "A"}},
    {"column_labels": {"left": 2}}, {"sheet_name": 1},
])
def test_invalid_column_selection_and_labels(transform_source, options):
    """Reject invalid input and display-header collisions after XML cleanup."""
    store, ref = transform_source
    with pytest.raises(ValueError):
        reports.compose_report("Report", [{"dataset_ref": ref, **options}], [], store)


def test_all_declarative_operations_and_default_types(transform_source):
    """Compute from raw values with Decimal precision, keeping un-named id and append order/types."""
    store, ref = transform_source
    extras = [{"name": op, "op": op, "left": "left", "right": "right"} for op in ("diff", "sum", "ratio")]
    extras += [{"name": "state", "op": "map", "source": "status", "mapping": {"ok": "Healthy"}},
               {"name": "note", "op": "constant", "value": "Reviewed"}]
    sheet = reports.compose_report("Report", [{"dataset_ref": ref, "extra_columns": extras}], [], store).sheets[0]
    assert sheet.columns == ["id", "left", "right", "status", "diff", "sum", "ratio", "state", "note"]
    assert {key: sheet.rows[0][key] for key in ("diff", "sum", "ratio", "state", "note")} == {
        "diff": Decimal("0.2"), "sum": Decimal("0.4"), "ratio": Decimal("3"), "state": "Healthy", "note": "Reviewed"}
    assert {key: sheet.column_types[key] for key in ("diff", "sum", "ratio", "state", "note")} == {
        "diff": "decimal", "sum": "decimal", "ratio": "percentage", "state": "text", "note": "text"}


def test_default_export_omits_technical_id_columns_unless_explicitly_requested():
    """Omit internal IDs and superseded keys by default while allowing explicit columns or column_labels."""
    dataset = make_dataset(
        "Resources", "query",
        [{"id": "u1", "name": "vm-1", "updatedBy": "u-admin", "updatedByName": "Admin", "cloudEntryId": "ce-1", "cloudEntryName": "Aliyun"}],
        query_params={}, total=1, complete=True,
    )
    store = SimpleNamespace(read=lambda ref: dataset)
    default_sheet = reports.compose_report("Report", [{"dataset_ref": "ref"}], [], store).sheets[0]
    assert default_sheet.columns == ["name", "updatedByName", "cloudEntryName"]
    labeled_sheet = reports.compose_report("Report", [{"dataset_ref": "ref", "column_labels": {"id": "ID"}}], [], store).sheets[0]
    assert labeled_sheet.columns == ["ID", "name", "updatedByName", "cloudEntryName"]
    explicit_sheet = reports.compose_report("Report", [{"dataset_ref": "ref", "columns": ["id", "name"]}], [], store).sheets[0]
    assert explicit_sheet.columns == ["id", "name"]


@pytest.mark.parametrize("extra", [
    {"name": "left", "op": "constant", "value": "x"},
    {"name": " ", "op": "constant", "value": "x"},
    {"name": "new", "op": "constant", "value": 1},
    {"name": "new", "op": "constant", "value": "x", "source": "left"},
    {"name": "new", "op": "map", "source": "missing", "mapping": {}},
    {"name": "new", "op": "map", "source": "left", "mapping": {"1": 1}},
    {"name": "new", "op": "map", "source": "left", "mapping": {}, "default": None},
    {"name": "new", "op": "map", "source": "left", "mapping": {}, "type": "text"},
    {"name": "new", "op": "diff", "left": "missing", "right": "left"},
    {"name": "new", "op": "sum", "left": "left", "right": "right", "value": "x"},
    {"name": "new", "op": "ratio", "left": "left", "right": "right", "type": "text"},
    {"name": "new", "op": "eval", "value": "1+1"},
])
def test_invalid_extra_definitions(transform_source, extra):
    """Reject unsupported fields, operations, types, names, and raw-column references."""
    store, ref = transform_source
    with pytest.raises(ValueError):
        reports.compose_report("Report", [{"dataset_ref": ref, "extra_columns": [extra]}], [], store)


@pytest.mark.parametrize("second", [
    {"name": "note", "op": "constant", "value": "duplicate"},
    {"name": "other", "op": "map", "source": "note", "mapping": {}},
    {"name": "other", "op": "diff", "left": "note", "right": "left"},
])
def test_extra_columns_cannot_chain_or_duplicate(transform_source, second):
    """Derived columns never become operands for another derived column."""
    store, ref = transform_source
    with pytest.raises(ValueError):
        reports.compose_report("Report", [{"dataset_ref": ref, "extra_columns": [
            {"name": "note", "op": "constant", "value": "1"}, second]}], [], store)


@pytest.mark.parametrize("operand", [True, False, "NaN", "Infinity", "-Infinity", float("nan"), float("inf")])
@pytest.mark.parametrize("op", ["diff", "sum", "ratio"])
def test_arithmetic_rejects_boolean_and_nonfinite(operand, op):
    """Reject booleans and nonfinite numbers even if another operand is null."""
    dataset = make_dataset("Data", "query", [{"a": operand, "b": None}], query_params={}, total=1, complete=True)
    store = SimpleNamespace(read=lambda ref: dataset)
    with pytest.raises(ValueError, match="boolean|finite"):
        reports.compose_report("Report", [{"dataset_ref": "ref", "extra_columns": [
            {"name": "result", "op": op, "left": "a", "right": "b"}]}], [], store)


@pytest.mark.parametrize("left,right", [(None, 1), ("invalid", 1), ({}, 1), (1, None), (1, "invalid")])
@pytest.mark.parametrize("op", ["diff", "sum", "ratio"])
def test_missing_and_nonnumeric_operands_yield_null(left, right, op):
    """Null and nonnumeric operands produce empty derived cells."""
    dataset = make_dataset("Data", "query", [{"a": left, "b": right}], query_params={}, total=1, complete=True)
    sheet = reports.compose_report("Report", [{"dataset_ref": "ref", "extra_columns": [
        {"name": "result", "op": op, "left": "a", "right": "b"}]}], [], SimpleNamespace(read=lambda ref: dataset)).sheets[0]
    assert sheet.rows[0]["result"] is None


@pytest.mark.parametrize("default,expected", [(False, ["One", None, "unknown", 2]), (True, ["One", "Fallback", "Fallback", "Fallback"])])
def test_map_null_unmatched_and_string_lookup(default, expected):
    """Map nonnull string keys, preserving unmatched raw values unless a default exists."""
    dataset = make_dataset("Data", "query", [{"a": value} for value in [1, None, "unknown", 2]], query_params={}, total=4, complete=True)
    extra = {"name": "label", "op": "map", "source": "a", "mapping": {"1": "One", "None": "Wrong"}}
    if default:
        extra["default"] = "Fallback"
    sheet = reports.compose_report("Report", [{"dataset_ref": "ref", "extra_columns": [extra]}], [], SimpleNamespace(read=lambda ref: dataset)).sheets[0]
    assert [row["label"] for row in sheet.rows] == expected


def test_output_limit_applies_after_selection(transform_source):
    """Selecting fewer raw columns leaves room for all auto-appended derived columns."""
    store, ref = transform_source
    options = {"dataset_ref": ref, "extra_columns": [
        {"name": f"extra_{index}", "op": "constant", "value": "x"} for index in range(47)]}
    with pytest.raises(ValueError, match="50 output columns"):
        reports.compose_report("Report", [options], [], store)
    sheet = reports.compose_report("Report", [{**options, "columns": ["extra_46", "left"]}], [], store).sheets[0]
    assert sheet.columns == ["extra_46", "left", *[f"extra_{index}" for index in range(46)]]


@pytest.mark.parametrize("columns,expected", [
    (["status", "left"], ["status", "left", "diff", "note", "state"]),
    (["note", "left", "status"], ["note", "left", "status", "diff", "state"]),
])
def test_selected_columns_auto_append_missing_extras(transform_source, columns, expected):
    """Keep selected positions and append missing extras in definition order with values and types."""
    store, ref = transform_source
    sheet = reports.compose_report("Report", [{"dataset_ref": ref, "columns": columns, "extra_columns": [
        {"name": "diff", "op": "diff", "left": "left", "right": "right"},
        {"name": "note", "op": "constant", "value": "Reviewed"},
        {"name": "state", "op": "map", "source": "status", "mapping": {"ok": "Healthy"}},
    ]}], [], store).sheets[0]
    assert sheet.columns == expected
    assert list(sheet.rows[0]) == expected
    assert sheet.rows == [{"status": "ok", "left": "0.3", "diff": Decimal("0.2"),
                           "note": "Reviewed", "state": "Healthy"}]
    assert sheet.column_types == {"status": "text", "left": "decimal", "diff": "decimal",
                                  "note": "text", "state": "text"}


@pytest.mark.parametrize("extra_count", [48, 49])
def test_column_limit_after_auto_append(transform_source, extra_count):
    """Accept fifty combined outputs and reject fifty-one after appending missing extras."""
    store, ref = transform_source
    options = {"dataset_ref": ref, "columns": ["extra_0", "status", "left"], "extra_columns": [
        {"name": f"extra_{index}", "op": "constant", "value": "x"} for index in range(extra_count)]}
    if extra_count == 49:
        with pytest.raises(ValueError, match="50 output columns"):
            reports.compose_report("Report", [options], [], store)
    else:
        sheet = reports.compose_report("Report", [options], [], store).sheets[0]
        assert sheet.columns == ["extra_0", "status", "left", *[f"extra_{index}" for index in range(1, extra_count)]]
        assert len(sheet.columns) == len(sheet.rows[0]) == 50


def test_empty_dataset_auto_appends_extra_columns():
    """Preserve selected and derived headers and types without inventing rows."""
    dataset = make_dataset("Empty", "query", [], columns=["raw", "unused"], query_params={},
                           total=0, complete=True, column_types={"raw": "decimal"})
    sheet = reports.compose_report("Report", [{"dataset_ref": "ref", "columns": ["raw"], "extra_columns": [
        {"name": "note", "op": "constant", "value": "Reviewed"},
        {"name": "sum", "op": "sum", "left": "raw", "right": "raw"},
    ]}], [], SimpleNamespace(read=lambda ref: dataset)).sheets[0]
    assert sheet.columns == ["raw", "note", "sum"]
    assert sheet.rows == []
    assert sheet.column_types == {"raw": "decimal", "note": "text", "sum": "decimal"}


@pytest.mark.parametrize("columns", [[], ["left", "left"], ["missing"]])
def test_invalid_selection_still_rejected_with_extras(transform_source, columns):
    """Auto-appended extras cannot repair an empty, duplicate, or unknown selection."""
    store, ref = transform_source
    with pytest.raises(ValueError):
        reports.compose_report("Report", [{"dataset_ref": ref, "columns": columns, "extra_columns": [
            {"name": "note", "op": "constant", "value": "Reviewed"}]}], [], store)


@pytest.mark.parametrize("raw_label,extra_label", [("=A", "'=A"), ("a" * 4001, "a" * 4000)])
@pytest.mark.parametrize("append", [False, True])
@pytest.mark.parametrize("format", [ReportFormat.XLSX, ReportFormat.CSV])
def test_headers_must_be_unique_after_spreadsheet_sanitization(transform_source, tmp_path, raw_label, extra_label, append, format):
    """Reject formula/truncation collisions at spreadsheet export, including appended headers."""
    store, ref = transform_source
    other = "note" if append else "right"
    options = {"columns": ["left"] if append else ["left", "right"],
               "column_labels": {"left": raw_label, other: extra_label}}
    if append:
        options["extra_columns"] = [{"name": "note", "op": "constant", "value": "Reviewed"}]
    spec = reports.compose_report("Report", [{"dataset_ref": ref, **options}], [], store)
    with pytest.raises(ValueError, match="unique after sanitization"):
        reports.export_custom_report(spec, tmp_path, format=format)


def test_auto_appended_headers_reject_xml_collision(transform_source):
    """Reject XML-cleaned duplicate headers during composition."""
    store, ref = transform_source
    with pytest.raises(ValueError, match="unique after sanitization"):
        reports.compose_report("Report", [{"dataset_ref": ref, "columns": ["left"],
            "column_labels": {"left": "A\x01", "note": "A"}, "extra_columns": [
                {"name": "note", "op": "constant", "value": "Reviewed"}]}], [], store)


@pytest.mark.parametrize("label", ["+/- Delta", "- Delta"])
def test_markdown_preserves_formula_like_headers(transform_source, tmp_path, label):
    """Markdown headers retain leading signs without spreadsheet escaping."""
    store, ref = transform_source
    spec = reports.compose_report("Report", [{"dataset_ref": ref, "columns": ["left"],
        "column_labels": {"left": label}}], [], store)
    result = reports.export_custom_report(spec, tmp_path, format=ReportFormat.MD)
    text = Path(result.path).read_text(encoding="utf-8")
    assert f"| {label} |" in text
    assert f"'{label}" not in text


@pytest.mark.parametrize("format", [ReportFormat.XLSX, ReportFormat.CSV])
def test_wide_raw_dataset_persists_and_exports_projection(tmp_path, format):
    """Preserve all 55 raw columns while exporting a valid 50-column projection."""
    dataset = make_dataset("Wide", "query", [{f"c{i}": i for i in range(55)}],
                           query_params={}, total=1, complete=True)
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    ref = store.save(dataset)
    assert store.read(ref) == dataset and len(dataset.columns) == 55
    spec = reports.compose_report("Wide", [{"dataset_ref": ref, "columns": dataset.columns[:50]}], [], store)
    assert len(spec.sheets[0].columns) == 50
    result = reports.export_custom_report(spec, tmp_path, format=format)
    assert result.row_count == 1 and Path(result.path).is_file()


@pytest.mark.parametrize("format", ["xlsx", "csv"])
def test_transformed_export_values_and_formats(tmp_path, format):
    """Export ordered derived headers and values with correct XLSX numeric formatting or CSV metadata."""
    dataset = make_dataset("Data", "query", [{"a": "1", "b": "4"}, {"a": "1", "b": "0"}],
                           query_params={}, total=2, complete=True, column_types={"a": "integer"})
    spec = reports.compose_report("Report", [{"dataset_ref": "ref", "columns": ["ratio", "a", "note"],
        "column_labels": {"ratio": "Share", "a": "Count", "note": "=Note"}, "extra_columns": [
            {"name": "ratio", "op": "ratio", "left": "a", "right": "b"},
            {"name": "note", "op": "constant", "value": "=unsafe"}]}], [], SimpleNamespace(read=lambda ref: dataset))
    assert spec.sheets[0].rows[1]["Share"] is None
    result = reports.export_custom_report(spec, tmp_path, format=format)
    if format == "csv":
        import csv
        with Path(result.path).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        assert rows == [["Share", "Count", "'=Note"], ["0.25", "1", "'=unsafe"], ["", "1", "'=unsafe"]]
        assert json.loads(Path(result.path + ".metadata.json").read_text())["source"]["source_tool"] == "query"
    else:
        workbook = load_workbook(result.path)
        try:
            sheet = workbook.active
            header = int(sheet.freeze_panes[1:]) - 1
            assert [cell.value for cell in sheet[header]] == ["Share", "Count", "'=Note"]
            assert sheet.cell(header + 1, 1).value == 0.25
            assert sheet.cell(header + 1, 1).number_format == "0.00%"
            assert sheet.cell(header + 1, 2).number_format == "#,##0"
        finally:
            workbook.close()


@pytest.mark.parametrize("names,audit_name", [(["Data"], "Metadata"), (["Metadata"], "Report Metadata"),
    (["metadata", "Report Metadata"], "Report Metadata_2")])
def test_compact_intro_and_unique_trailing_audit(tmp_path, names, audit_name):
    """Keep business headers compact and preserve verbose details safely in one trailing audit sheet."""
    metrics = {"first": 1, "nested": {"deep": "Only in audit"}, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
    long_value = "=formula" + "x" * 9000
    spec = CustomReportSpec(title="Audit", subtitle="Details", sheets=[CustomReportSheet(
        name=name, columns=["Name", "Count"], rows=[["item", 1]], summary_metrics=metrics,
        metadata={"source_tool": "query", "as_of": "2026-12-24", "currency": "USD", "unit": "items",
                  "query_params": {"long": long_value, "unsafe": "\x01=1"},
                  "coverage": {"complete": False, "fetched": 10, "total": None, "reason": "Page limit"}}
    ) for name in names])
    result = reports.export_custom_report(spec, tmp_path)
    assert result.sheet_count == len(names)
    workbook = load_workbook(result.path)
    try:
        assert workbook.sheetnames == names + [audit_name]
        for sheet in workbook.worksheets[:-1]:
            header = int(sheet.freeze_panes[1:]) - 1
            assert 8 <= header <= 15
            assert sheet.auto_filter.ref == f"A{header}:B{header + 1}"
            assert sheet.cell(header, 1).fill.fgColor.rgb == "0024476A"
            intro = {row[0]: row[1] for row in sheet.iter_rows(max_row=header - 1, values_only=True) if row[0]}
            assert intro["Coverage"] == "Partial (10 fetched) - Page limit"
            assert intro["Currency / Unit"] == "USD / items"
            assert "Warning" in intro
            assert len([key for key in intro if key.startswith("Key Metrics")]) == 4
            assert "Only in audit" not in str(intro)
        audit = workbook.worksheets[-1]
        assert [cell.value for cell in audit[1]] == ["Sheet", "Field", "Value"]
        chunks = [row[2] for row in audit.iter_rows(min_row=2, values_only=True)
                  if row[0] == names[0] and row[1] == "Query params / Long"]
        assert "".join(chunks) == "'" + long_value
        assert all(len(chunk) <= 4000 for chunk in chunks)
        assert "Only in audit" in str(list(audit.values))
        assert not any(cell.data_type == "f" or (isinstance(cell.value, str) and "\x01" in cell.value)
                       for sheet in workbook for row in sheet for cell in row)
    finally:
        workbook.close()


@pytest.mark.parametrize("op,column_type", [("diff", "integer"), ("sum", "percentage"), ("ratio", "decimal"), ("ratio", "integer")])
def test_explicit_arithmetic_type_is_preserved(transform_source, op, column_type):
    """Honor an explicit numeric display type while retaining Decimal calculation values."""
    store, ref = transform_source
    sheet = reports.compose_report("Report", [{"dataset_ref": ref, "columns": ["result"],
        "column_labels": {"result": "Result"}, "extra_columns": [
            {"name": "result", "op": op, "left": "left", "right": "right", "type": column_type}]}], [], store).sheets[0]
    assert sheet.column_types == {"Result": column_type}
    assert isinstance(sheet.rows[0]["Result"], Decimal)


def test_extra_definitions_are_validated_for_empty_datasets():
    """Validate raw source references even when there are no rows to compute."""
    dataset = make_dataset("Empty", "query", [], columns=["raw"], query_params={}, total=0, complete=True)
    with pytest.raises(ValueError, match="raw dataset columns only"):
        reports.compose_report("Report", [{"dataset_ref": "ref", "extra_columns": [
            {"name": "new", "op": "map", "source": "missing", "mapping": {}}]}], [], SimpleNamespace(read=lambda ref: dataset))


def test_column_limit_accepts_exactly_fifty_outputs(transform_source):
    """Allow exactly fifty readable raw and derived columns in default append order."""
    store, ref = transform_source
    sheet = reports.compose_report("Report", [{"dataset_ref": ref, "extra_columns": [
        {"name": f"extra_{index}", "op": "constant", "value": "x"} for index in range(46)]}], [], store).sheets[0]
    assert len(sheet.columns) == len(sheet.rows[0]) == 50


@pytest.mark.parametrize("options,valid", [
    ({"columns": ["amount"], "column_labels": {"amount": "Amount"}}, True),
    ({"columns": []}, False), ({"columns": ["amount", "amount"]}, False),
    ({"extra_columns": [{"name": "note", "op": "constant", "value": "Reviewed", "label": "Review Note"}]}, True),
    ({"extra_columns": [{"name": "note", "op": "constant", "value": "Reviewed", "label": ""}]}, False),
    ({"extra_columns": [{"name": "note", "op": "constant", "value": "Reviewed", "unknown": True}]}, False),
    ({"extra_columns": [{"name": "share", "op": "ratio", "left": "used", "right": "total", "label": "Usage Share"}]}, True),
    ({"extra_columns": [{"name": "label", "op": "map", "source": "status", "mapping": {"ok": "Healthy"}, "label": "Health"}]}, True),
])
def test_export_schema_describes_column_contract(options, valid):
    """Expose the implemented transformation contract in the tool's public JSON schema."""
    metadata = yaml.safe_load((ROOT / "skills/report/SKILL.md").read_text(encoding="utf-8").split("---", 2)[1])
    schema = json.loads(metadata["tool_export_parameters"])
    validator = validator_for(schema)(schema)
    assert validator.is_valid({"title": "Report", "dataset_refs": [{"dataset_ref": "ref", **options}]}) is valid


def test_extra_column_inline_label_and_conflict_validation(transform_source):
    """Apply optional inline extra_columns labels and reject blanks, collisions, and conflicts."""
    store, ref = transform_source
    extras = [
        {"name": "avail", "op": "diff", "left": "left", "right": "right", "label": "Available (GB)"},
        {"name": "advice", "op": "map", "source": "status", "mapping": {"ok": "Healthy"}, "label": "Advice"},
        {"name": "note", "op": "constant", "value": "Checked", "label": "Note"},
    ]
    sheet = reports.compose_report("Report", [{
        "dataset_ref": ref,
        "columns": ["status"],
        "column_labels": {"status": "State", "advice": "Advice"},
        "extra_columns": extras,
    }], [], store).sheets[0]
    assert sheet.columns == ["State", "Available (GB)", "Advice", "Note"]
    assert sheet.rows == [{"State": "ok", "Available (GB)": Decimal("0.2"), "Advice": "Healthy", "Note": "Checked"}]
    assert sheet.column_types == {"State": "text", "Available (GB)": "decimal", "Advice": "text", "Note": "text"}

    for bad_options in (
        {"column_labels": {"avail": "Other"}, "extra_columns": [extras[0]]},
        {"extra_columns": [{"name": "note", "op": "constant", "value": "x", "label": "   "}]},
        {"extra_columns": [{"name": "note", "op": "constant", "value": "x", "label": "\x01"}]},
        {"extra_columns": [{"name": "note", "op": "constant", "value": "x", "label": ""}]},
        {"extra_columns": [{"name": "note", "op": "constant", "value": "x", "label": 123}]},
        {"columns": ["left"], "column_labels": {"left": "Dup"}, "extra_columns": [
            {"name": "note", "op": "constant", "value": "x", "label": "Dup"}]},
    ):
        with pytest.raises(ValueError):
            reports.compose_report("Report", [{"dataset_ref": ref, **bad_options}], [], store)


def test_chinese_report_localizes_intro_audit_cells_and_default_filename(tmp_path):
    """Localize XLSX/CSV intro, audit sheet, status enums, component types, and title-derived filenames for Chinese reports."""
    dataset = make_dataset(
        "Resources", "smartcmp_query_builtin_report",
        [
            {"name": "vm-1", "status": "started", "componentType": "resource.iaas.machine.instance.vsphere"},
            {"name": "host-1", "status": "lost", "componentType": "resource.iaas.machine.physical_machine.host.sangforcloud_host"},
        ],
        query_params={}, total=2, complete=True,
        summary={"row_count": 2, "category": "COST_AGGREGATE"},
    )
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    ref = store.save(dataset)
    spec = reports.compose_report(
        "全部云资源总览",
        [{"dataset_ref": ref, "sheet_name": "资源总览",
          "column_labels": {"name": "资源名称", "status": "资源状态", "componentType": "资源类型"}}],
        [],
        store,
        "共 2 条记录",
    )
    result = reports.export_custom_report(spec, tmp_path, format="xlsx")
    assert result.filename == "全部云资源总览.xlsx"
    workbook = load_workbook(result.path)
    try:
        assert workbook.sheetnames == ["资源总览", "报表元数据"]
        ws = workbook["资源总览"]
        header = int(ws.freeze_panes[1:]) - 1
        intro = {row[0]: row[1] for row in ws.iter_rows(max_row=header - 1, values_only=True) if row[0]}
        assert intro["标题"] == "全部云资源总览"
        assert intro["说明"] == "共 2 条记录"
        assert "数据时间" in intro and "数据覆盖" in intro and "完整" in intro["数据覆盖"]
        assert "关键指标 / 记录数" in intro and intro["关键指标 / 记录数"] == "2"
        assert "Title" not in intro and "Source" not in intro and "Coverage" not in intro
        assert ws.cell(header + 1, 2).value == "运行中"
        assert ws.cell(header + 1, 3).value == "vSphere 云主机"
        assert ws.cell(header + 2, 2).value == "失联"
        assert ws.cell(header + 2, 3).value == "深信服 物理主机"
        audit = workbook["报表元数据"]
        assert [cell.value for cell in audit[1]] == ["工作表", "字段", "内容"]
    finally:
        workbook.close()


def test_default_export_retains_unresolved_id_and_safe_filename_strips_double_dots(tmp_path):
    """Keep ID column when any row lacks a resolved companion name; strip '..' from title-derived filenames."""
    dataset = make_dataset(
        "Accounts", "query",
        [
            {"cloudEntryId": "ce-1", "cloudEntryName": "Account A", "amount": 1},
            {"cloudEntryId": "ce-2", "cloudEntryName": None, "amount": 2},
        ],
        query_params={}, total=2, complete=True,
    )
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    spec = reports.compose_report("Costs Jan..Mar", [store.save(dataset)], [], store)
    assert spec.sheets[0].columns == ["cloudEntryId", "cloudEntryName", "amount"]
    exported = reports.export_custom_report(spec, tmp_path, format="xlsx")
    assert ".." not in exported.filename and exported.filename.endswith(".xlsx")


def test_localization_respects_raw_columns_and_explicit_language(tmp_path):
    """Localize only explicit status/componentType raw columns; keep English reports English despite CJK proper nouns."""
    dataset = make_dataset(
        "Items", "query",
        [{"name": "ALERT_FIRING", "estate": "started", "status": "running", "componentType": "resource.iaas.machine.instance.vsphere"}],
        query_params={}, total=1, complete=True,
    )
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    ref = store.save(dataset)
    # Chinese report with renamed status column ("运行情况") still localizes raw status, leaves name/estate/extra untouched
    zh_spec = reports.compose_report(
        "资源状态报表",
        [{"dataset_ref": ref, "sheet_name": "明细",
          "column_labels": {"name": "名称", "estate": "资产域", "status": "运行情况", "componentType": "类型"},
          "extra_columns": [{"name": "tag", "op": "constant", "value": "ALERT_FIRING", "label": "标签"}]}],
        [], store,
    )
    zh_xlsx = reports.export_custom_report(zh_spec, tmp_path, format="xlsx")
    wb = load_workbook(zh_xlsx.path)
    try:
        ws = wb["明细"]
        hdr = int(ws.freeze_panes[1:]) - 1
        row = [c.value for c in ws[hdr + 1]]
        assert row == ["ALERT_FIRING", "started", "运行中", "vSphere 云主机", "ALERT_FIRING"]
    finally:
        wb.close()
    zh_md = reports.export_custom_report(zh_spec, tmp_path, format="md")
    md_text = Path(zh_md.path).read_text(encoding="utf-8")
    assert "| ALERT_FIRING | started | 运行中 | vSphere 云主机 | ALERT_FIRING |" in md_text

    # Derived-only extra column named "status" with value "running" must NOT be localized in XLSX/CSV/MD
    derived_only = make_dataset("Raw", "query", [{"x": "1"}], query_params={}, total=1, complete=True)
    dref = store.save(derived_only)
    dspec = reports.compose_report(
        "派生状态报表",
        [{"dataset_ref": dref, "sheet_name": "派生", "columns": ["status"],
          "extra_columns": [{"name": "status", "op": "constant", "value": "running"}]}],
        [], store,
    )
    assert dspec.sheets[0].raw_columns == {}
    d_xlsx = reports.export_custom_report(dspec, tmp_path, format="xlsx")
    wb3 = load_workbook(d_xlsx.path)
    try:
        ws3 = wb3["派生"]
        hdr3 = int(ws3.freeze_panes[1:]) - 1
        assert ws3.cell(hdr3 + 1, 1).value == "running"
    finally:
        wb3.close()
    d_csv = reports.export_custom_report(dspec, tmp_path, format="csv")
    assert "running" in Path(d_csv.path).read_text(encoding="utf-8-sig")
    d_md = reports.export_custom_report(dspec, tmp_path, format="md")
    assert "| running |" in Path(d_md.path).read_text(encoding="utf-8")

    # English report with a Chinese proper noun in title stays English
    en_spec = reports.compose_report(
        "Resources for 上海",
        [{"dataset_ref": ref, "sheet_name": "Data",
          "column_labels": {"name": "Name", "estate": "Estate", "status": "Status", "componentType": "Type"}}],
        [], store,
    )
    en_xlsx = reports.export_custom_report(en_spec, tmp_path, format="xlsx")
    wb2 = load_workbook(en_xlsx.path)
    try:
        assert wb2.sheetnames == ["Data", "Metadata"]
        ws2 = wb2["Data"]
        hdr2 = int(ws2.freeze_panes[1:]) - 1
        assert ws2.cell(hdr2 + 1, 3).value == "running"
    finally:
        wb2.close()
