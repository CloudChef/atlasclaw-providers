# -*- coding: utf-8 -*-
"""Tests for caller-scoped, traceable audit evidence retrieval."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from audit_evidence import EvidenceStore


def test_catalog_keeps_material_ids_and_excludes_bodies():
    store = EvidenceStore([{
        "reference_id": "M04", "filename": "rules.xlsx", "kind": "standard",
        "source": "shared_standard", "sha256": "filehash",
        "standard_id": "standard-4", "source_document_id": "document-4",
        "document_id": "source-4",
        "content": "## Sheet: Main\n[Main!A1:B1] A1=标准编号 | B1=名称\n[Main!A2:B2] A1=ABC-1 | B1=要求",
    }], "### Page 1\nReport text", 1)

    entries = store.catalog()
    assert [entry["reference_id"] for entry in entries] == ["M04", "REPORT"]
    assert entries[0]["source_position"]["sheets"][0]["name"] == "Main"
    assert entries[0]["source_position"]["sheets"][0]["first_nonempty_row_text"].startswith("[Main!A1:B1]")
    assert entries[0]["line_count"] == 3
    assert entries[0]["standard_id"] == "standard-4"
    assert entries[0]["source_document_id"] == "document-4"
    assert entries[0]["document_id"] == "source-4"
    assert all("content" not in entry and "lines" not in entry for entry in entries)


def test_search_is_or_normalized_unbounded_and_preserves_positions_and_sheet_header():
    content = "\n".join(
        ["## Sheet: First", "[First!A1:B1] A1=名称 | B1=结果"]
        + [f"[First!A{i}:B{i}] A{i}=相同内容 | B{i}=ABC-1" for i in range(2, 165)]
        + ["## Sheet: Second", "[Second!A1:B1] A1=名称 | B1=结果",
           "[Second!A2:B2] A2=相同内容 | B2=ABC-1"]
    )
    store = EvidenceStore([{"reference_id": "M01", "filename": "x.xlsx", "content": content}], "", 0)

    result = store.resolve({"reference_id": "M01", "operation": "search", "terms": ["abc 1", "other"]})
    hits = [location for location in result["matched_locations"]]
    assert result["status"] == "ok"
    assert len(hits) == 164
    assert "[line 2] [First!A1:B1]" in result["content"]
    assert "[line 167] [Second!A1:B1]" in result["content"]
    assert result["content"].count("相同内容") == 164
    assert result["content"].count("ABC-1") == 164
    assert all(location.get("source_position") for location in hits)
    assert result["locations"]


def test_read_exact_report_pages_and_no_page_truncation():
    pages = "\n".join(f"### Page {i}\nPAGE_{i}_START\n" + ("x" * 12000) + f"\nPAGE_{i}_END"
                       for i in range(1, 4))
    store = EvidenceStore([], pages, 3)

    result = store.resolve({"reference_id": "REPORT", "operation": "read", "page_start": 2, "page_end": 2})
    assert result["status"] == "ok"
    assert "PAGE_2_START" in result["content"] and "PAGE_2_END" in result["content"]
    assert "PAGE_1_START" not in result["content"] and "PAGE_3_START" not in result["content"]
    assert "x" * 12000 in result["content"]
    snap = store.snapshot()["sources"][-1]
    assert snap["retrieved_pages"] == [2]
    assert snap["unread_pages"] == [1, 3]
    assert store.resolve({"reference_id": "REPORT", "operation": "read", "page_start": 2})["status"] == "ok"


def test_search_page_progress_and_invalid_ranges_are_structured():
    store = EvidenceStore([], "### Page 1\nfirst\n### Page 2\nneedle\nlast", 2)
    found = store.resolve({"reference_id": "REPORT", "operation": "search", "terms": ["needle"]})
    assert found["status"] == "ok"
    assert store.snapshot()["sources"][0]["retrieved_pages"] == [2]
    for invalid in ("abc", True, 1.5):
        result = store.resolve({"reference_id": "REPORT", "operation": "read", "page_start": invalid})
        assert result["error"] == "range_parameters_must_be_integers"
        line_result = store.resolve({"reference_id": "REPORT", "operation": "read", "line_start": invalid})
        assert line_result["error"] == "range_parameters_must_be_integers"


def test_bad_or_reserved_material_references_fail_at_construction():
    import pytest

    with pytest.raises(ValueError, match="duplicate material reference_id"):
        EvidenceStore([{"reference_id": "M01"}, {"reference_id": "M01"}], "", 0)
    with pytest.raises(ValueError, match="REPORT is reserved"):
        EvidenceStore([{"reference_id": "REPORT"}], "", 0)


def test_errors_are_structured_and_snapshot_tracks_retrieval_not_review():
    store = EvidenceStore([
        {"reference_id": "M01", "filename": "broken.pdf", "content": "", "read_error": "parse_failed"},
        {"reference_id": "M02", "filename": "data.txt", "content": "alpha\nbeta\ngamma"},
    ], "", 0)

    assert store.resolve({"reference_id": "NOPE", "operation": "read"})["error"] == "unknown_reference"
    assert store.resolve({"reference_id": "M01", "operation": "read"})["status"] == "unreadable"
    assert store.resolve({"reference_id": "M02", "operation": "search", "terms": []})["error"] == "empty_query"
    result = store.resolve({"reference_id": "M02", "operation": "search", "terms": ["BETA"]})
    assert result["status"] == "ok"
    snapshot = store.snapshot()["sources"]
    m02 = next(source for source in snapshot if source["reference_id"] == "M02")
    assert m02["retrieved_lines"] == [1, 2, 3]
    assert m02["unread_lines"] == []
    assert "checked" not in str(m02).lower()


def test_parallel_sync_resolves_have_deterministic_snapshot():
    store = EvidenceStore([{"filename": "x.txt", "content": "one\ntwo\nthree"}], "", 0)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda term: store.resolve({
            "reference_id": "M01", "operation": "search", "terms": [term],
        }), ["one", "two", "three", "two"]))
    assert all(result["status"] == "ok" for result in results)
    assert store.snapshot()["sources"][0]["retrieved_lines"] == [1, 2, 3]


def test_document_level_anchor_is_preserved_without_guessing_line_mapping():
    store = EvidenceStore([{
        "filename": "document.docx", "content": "paragraph one\nparagraph two",
        "source_position": [{"document": "DOCX paragraphs and tables; P### paragraphs"}],
    }], "", 0)
    result = store.resolve({"reference_id": "M01", "operation": "read", "line_start": 2, "line_end": 2})
    assert result["locations"][0]["source_position"] == [
        {"document": "DOCX paragraphs and tables; P### paragraphs"},
    ]
