# -*- coding: utf-8 -*-
"""Tests for Excel row and header context in audit evidence retrieval."""

from __future__ import annotations

from pathlib import Path
import sys

from openpyxl import Workbook
from openpyxl.worksheet.table import Table
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from audit_evidence import EvidenceStore
from audit_materials import _read_excel
from audit_project_prompts import build_evidence_continuation_prompt
from audit_workflow import _model_evidence


def _make_workbook(path: Path) -> None:
    workbook = Workbook()
    first = workbook.active
    first.title = "Standards"
    first.merge_cells("A1:F1")
    first["A1"] = "Company register title\nOwner"
    first.merge_cells("A5:A6")
    first.merge_cells("B5:B6")
    first.merge_cells("C5:C6")
    first.merge_cells("D5:D6")
    first["A5"] = "No."
    first["B5"] = "Standard number"
    first["C5"] = "Latest version"
    first["D5"] = "Superseded\nversion"
    first["E5"] = "Standard title"
    first["F5"] = "Review"
    first.auto_filter.ref = "A6:F10"
    first.print_title_rows = "1:6"
    first["A7"] = 1
    first["B7"] = "STD-ALPHA"
    first["C7"] = "2026.01"
    first["E7"] = "Upper requirement\nneedle in continuation"
    first["F7"] = "current"
    first["A8"] = 2
    first["B8"] = "STD-BETA"
    first["C8"] = "2025.02"
    first["E8"] = "begin\r\nend\n"

    second = workbook.create_sheet("Other")
    second["A1"] = "Unrelated sheet title"
    second["A3"] = "Identifier"
    second["B3"] = "Description"
    second.auto_filter.ref = "A3:B5"
    second.print_title_rows = "1:3"
    second["A4"] = "OTHER-NEEDLE"
    second["B4"] = "second sheet evidence"

    structured = workbook.create_sheet("TableRegion")
    structured["A3"] = "Table group"
    structured["B3"] = "Table group details"
    structured["A4"] = "Table ID"
    structured["B4"] = "Table value"
    structured["A5"] = "TABLE-NEEDLE"
    structured["B5"] = "table body"
    table = Table(displayName="EvidenceTable", ref="A3:B5")
    table.headerRowCount = 2
    structured.add_table(table)

    printed = workbook.create_sheet("PrintOnly")
    printed["A1"] = "Repeated title"
    printed["A2"] = "Repeated column label"
    printed.print_title_rows = "1:2"
    printed["A5"] = "PRINT-NEEDLE"
    printed["B5"] = "print title context"

    unstructured = workbook.create_sheet("Unstructured")
    unstructured["A1"] = "Unstructured title"
    unstructured["A3"] = "NO-HEADER-NEEDLE"
    unstructured["B3"] = "unstructured evidence\r\n"
    workbook.save(path)
    workbook.close()


def test_excel_search_returns_filter_header_and_complete_multiline_row(tmp_path: Path) -> None:
    workbook_path = tmp_path / "context.xlsx"
    _make_workbook(workbook_path)
    content, source_position, _kind, _images = _read_excel(workbook_path)
    store = EvidenceStore([{
        "reference_id": "M01", "filename": workbook_path.name,
        "content": content, "source_position": source_position,
    }], "", 0)

    result = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["needle in continuation"],
    })

    assert result["status"] == "ok"
    assert "B5=Standard number" in result["content"]
    assert "C5=Latest version" in result["content"]
    assert "D5=Superseded\n[Standards] [line" in result["content"]
    assert "version | E5=Standard title" in result["content"]
    assert "E7=Upper requirement\n[Standards] [line" in result["content"]
    assert "needle in continuation" in result["content"]
    assert "Company register title" not in result["content"]
    assert any(location.get("source_position", [{}])[0].get("row") == 7
               for location in result["matched_locations"])
    standards = next(sheet for sheet in store.catalog()[0]["source_position"]["sheets"]
                     if sheet["name"] == "Standards")
    assert "Company register title" in standards["first_nonempty_row_text"]
    assert "Owner" not in standards["first_nonempty_row_text"]
    assert standards["contexts"]

    trailing = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["end"],
    })
    row_eight = next(location for location in trailing["matched_locations"]
                     if location.get("source_position", [{}])[0].get("row") == 8)
    row_lines = range(row_eight["line_start"], row_eight["line_end"] + 1)
    assert "begin\r\nend\n" in content
    assert len(list(row_lines)) == 3
    assert "E8=begin" in trailing["content"] and "end" in trailing["content"]


def test_excel_context_is_scoped_to_matching_sheet_and_missing_header_is_explicit(
    tmp_path: Path,
) -> None:
    workbook_path = tmp_path / "context.xlsx"
    _make_workbook(workbook_path)
    content, source_position, _kind, _images = _read_excel(workbook_path)
    store = EvidenceStore([{
        "reference_id": "M01", "filename": workbook_path.name,
        "content": content, "source_position": source_position,
    }], "", 0)
    catalog_sheets = {
        sheet["name"]: sheet for sheet in store.catalog()[0]["source_position"]["sheets"]
    }
    assert catalog_sheets["Standards"]["contexts"]
    assert catalog_sheets["Other"]["contexts"]
    assert catalog_sheets["TableRegion"]["contexts"]
    assert catalog_sheets["PrintOnly"]["contexts"]
    assert "contexts" not in catalog_sheets["Unstructured"]

    other = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["OTHER-NEEDLE"],
    })
    assert "Identifier" in other["content"]
    assert "Standard number" not in other["content"]
    assert "Company register title" not in other["content"]
    assert other.get("context_status") == "provided"
    table_result = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["TABLE-NEEDLE"],
    })
    assert "Table group" in table_result["content"] and "Table ID" in table_result["content"]
    assert table_result["contexts"][0]["sources"] == ["table_header"]
    print_result = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["PRINT-NEEDLE"],
    })
    assert "Repeated title" in print_result["content"]
    assert "Repeated column label" in print_result["content"]
    assert print_result["contexts"][0]["sources"] == ["print_title_rows"]

    unstructured = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["NO-HEADER-NEEDLE"],
    })
    assert "unstructured evidence" in unstructured["content"]
    assert unstructured.get("context_status") == "unavailable"
    assert "contexts" not in unstructured
    unstructured_sheet = next(sheet for sheet in store.catalog()[0]["source_position"]["sheets"]
                              if sheet["name"] == "Unstructured")
    assert "contexts" not in unstructured_sheet
    assert all(position.get("line_end", 1) <= len(content.splitlines())
               for position in source_position)
    mixed = store.resolve({
        "reference_id": "M01", "operation": "search",
        "terms": ["OTHER-NEEDLE", "NO-HEADER-NEEDLE"],
    })
    assert mixed["context_status"] == "partial"
    assert mixed["context_unavailable_sheets"] == ["Unstructured"]


def test_legacy_excel_snapshot_keeps_first_row_fallback() -> None:
    store = EvidenceStore([{
        "reference_id": "M01", "filename": "legacy.xlsx",
        "content": "## Sheet: Main\n[Main!A1:B1] Title\n[Main!A2:B2] KEY-1 | data",
    }], "", 0)

    result = store.resolve({
        "reference_id": "M01", "operation": "search", "terms": ["KEY-1"],
    })

    assert "[Main!A1:B1] Title" in result["content"]


def test_non_excel_line_locations_are_not_collapsed() -> None:
    store = EvidenceStore([{
        "reference_id": "M01", "filename": "document.txt", "kind": "supplement",
        "content": "needle first\nneedle second",
        "source_position": [
            {"line": 1, "document": "paragraph-1"},
            {"line": 2, "document": "paragraph-2"},
        ],
    }], "", 0)

    result = store.resolve({"reference_id": "M01", "operation": "search", "terms": ["needle"]})

    assert len(result["matched_locations"]) == 2
    assert result["locations"][0]["source_position"] == [
        {"document": "paragraph-1"}, {"document": "paragraph-2"},
    ]


def test_model_evidence_bridge_keeps_excel_context_in_continuation_prompt() -> None:
    evidence = {
        "reference_id": "M03", "operation": "search", "content": "[Sheet!A5:A6] header",
        "locations": [], "matched_locations": [], "context_status": "partial",
        "contexts": [{"sheet": "Sheet", "row_start": 5, "row_end": 6,
                      "sources": ["auto_filter"]}],
        "context_unavailable_sheets": ["Other"], "request_sha256": "internal-only",
        "response_file": "evidence/request.json", "resolve_duration_seconds": 0.02,
    }

    model_evidence = _model_evidence([evidence])
    continuation = build_evidence_continuation_prompt("base prompt", model_evidence)

    assert '"context_status": "partial"' in continuation
    assert '"contexts"' in continuation and '"context_unavailable_sheets"' in continuation
    assert '"row_start": 5' in continuation and '"row_end": 6' in continuation
    assert "internal-only" not in continuation
    assert "response_file" not in continuation and "resolve_duration_seconds" not in continuation


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
def test_last_excel_row_newline_does_not_create_out_of_range_positions(
    tmp_path: Path, ending: str,
) -> None:
    workbook_path = tmp_path / "trailing.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Trailing"
    sheet["A1"] = "MATCH-TERM"
    sheet["B1"] = f"last cell{ending}"
    workbook.save(workbook_path)
    workbook.close()

    content, source_position, _kind, _images = _read_excel(workbook_path)
    line_count = len(content.splitlines())
    assert all(position.get("line_end", 1) <= line_count for position in source_position)
    store = EvidenceStore([{
        "reference_id": "M01", "filename": workbook_path.name,
        "content": content, "source_position": source_position,
    }], "", 0)
    result = store.resolve({"reference_id": "M01", "operation": "search", "terms": ["MATCH-TERM"]})
    assert result["status"] == "ok"
    assert "last cell" in result["content"]
