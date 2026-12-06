# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import capture_evidence  # noqa: E402

_HEADER = "\u6d4b\u8bd5\u70b9\u4f4d"
_ROWS = (
    ["2", "23.89", "-0.21", "-0.97", "24.00", "-0.19", "-1.02", "0.15"],
    ["6", "22.66", "-0.21", "-0.58", "22.61", "-0.22", "-0.60", "0.25"],
)


def _table_pdf(path: Path, *, header: str = _HEADER, header_column: int = 0,
               split_rows: bool = False, stray_values: bool = False,
               duplicate_numeric_row: bool = False) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    x_edges = [70 + 60 * index for index in range(9)]
    y_edges = [100, 150, 180, 210]
    for x in x_edges:
        page.draw_line((x, y_edges[0]), (x, y_edges[-1]), color=(0, 0, 0), width=0.5)
    for y in y_edges:
        page.draw_line((x_edges[0], y), (x_edges[-1], y), color=(0, 0, 0), width=0.5)
    header_box = pymupdf.Rect(x_edges[header_column], y_edges[0],
                              x_edges[header_column + 1], y_edges[1])
    if header == _HEADER:
        page.insert_textbox(header_box, "\u6d4b\u8bd5\u70b9\n\u4f4d", fontname="china-s",
                            fontsize=11, align=1)
    else:
        page.insert_textbox(header_box, header, fontsize=11, align=1)
    for row_index, cells in enumerate(_ROWS):
        y0, y1 = y_edges[row_index + 1], y_edges[row_index + 2]
        for column, value in enumerate(cells):
            box = pymupdf.Rect(x_edges[column], y0, x_edges[column + 1], y1)
            if split_rows:
                line_offset = 8 if column < 4 else 24
                page.insert_text((box.x0 + 8, y0 + line_offset), value, fontsize=9)
            else:
                page.insert_textbox(box, value, fontsize=9, align=1)
    if stray_values:
        page.insert_text((80, 260), "0.15", fontsize=10)
    if duplicate_numeric_row:
        page.insert_text((80, 300), " ".join(_ROWS[0]), fontsize=9)
    doc.save(path)
    doc.close()
    return path


def _row_quote(index: int, values: list[str], header: str = _HEADER) -> str:
    return "\u300c" + header + " " + values[0] + "\u3000" + "\u3000".join(values[1:]) + "\u300d"


def _two_row_quote(second: list[str] | None = None) -> str:
    return _row_quote(2, _ROWS[0]) + _row_quote(6, second or _ROWS[1])


def _numeric_row_group_quote(separator: str = ";", second: list[str] | None = None) -> str:
    rows = [" ".join(_ROWS[0]), " ".join(second or _ROWS[1])]
    return separator.join(rows)


def test_two_complete_rows_with_split_header_are_located_and_annotated(tmp_path: Path, monkeypatch):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    quote = _two_row_quote()

    hits = capture_evidence.find_quote(page, quote)
    assert len(hits) == 2
    assert all(abs(hit.height - 12) < 2 for hit in hits)
    assert capture_evidence.search_complete(page, quote) is True

    output = tmp_path / "evidence.png"
    monkeypatch.setattr(sys, "argv", [
        "capture_evidence.py", str(pdf), "--page", "1", "--search", quote, "--out", str(output),
    ])
    assert capture_evidence.main() == 0
    sidecar = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert sidecar["search_complete"] is True
    assert sidecar["annotation_mode"] == "search"
    assert len(sidecar["annotated_rects"]) == 2


def test_every_quoted_row_must_match_completely(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    wrong_second_row = list(_ROWS[1])
    wrong_second_row[-1] = "0.26"
    quote = _two_row_quote(wrong_second_row)

    assert capture_evidence.find_quote(page, quote) == []
    assert capture_evidence.search_complete(page, quote) is False


def test_plain_numeric_rows_separated_by_semicolon_or_newline_are_located(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]

    for separator in ("; ", "\n"):
        quote = _numeric_row_group_quote(separator)
        hits = capture_evidence.find_quote(page, quote)
        assert len(hits) == 2
        assert capture_evidence.search_complete(page, quote) is True


def test_plain_numeric_row_group_fails_if_any_row_has_a_wrong_number(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    wrong_second = list(_ROWS[1])
    wrong_second[-1] = "0.26"
    quote = _numeric_row_group_quote(second=wrong_second)

    assert capture_evidence.find_quote(page, quote) == []
    assert capture_evidence.search_complete(page, quote) is False


def test_plain_numeric_row_group_rejects_a_partial_or_short_segment(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    first = " ".join(_ROWS[0])
    partial_second = " ".join(_ROWS[1][:3])
    short_numeric = "0.15"

    for quote in (f"{first}; {partial_second}", f"{first}; {short_numeric}; {' '.join(_ROWS[1])}"):
        assert capture_evidence.find_quote(page, quote) == []
        assert capture_evidence.search_complete(page, quote) is False


def test_plain_numeric_row_group_rejects_ambiguous_duplicate_row(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf", duplicate_numeric_row=True)
    document = pymupdf.open(pdf)
    page = document[0]
    quote = " ".join(_ROWS[0])

    assert capture_evidence.find_quote(page, quote) == []
    assert capture_evidence.search_complete(page, quote) is False


def test_wrong_value_does_not_fall_back_to_another_numeric_cell(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    wrong_row = list(_ROWS[0])
    wrong_row[-1] = "0.16"

    assert capture_evidence.find_quote(page, _row_quote(2, wrong_row)) == []


def test_a_matching_value_elsewhere_cannot_substitute_for_the_complete_row(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf", split_rows=True, stray_values=True)
    document = pymupdf.open(pdf)
    page = document[0]

    assert capture_evidence.find_quote(page, _row_quote(2, _ROWS[0])) == []


def test_header_must_share_the_numeric_index_column(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf", header_column=1)
    document = pymupdf.open(pdf)
    page = document[0]

    assert capture_evidence.find_quote(page, _row_quote(2, _ROWS[0])) == []


def test_unparsed_quote_segment_prevents_partial_row_annotation(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf")
    document = pymupdf.open(pdf)
    page = document[0]
    quote = _two_row_quote() + "\u300cnot a complete row\u300d"

    assert capture_evidence.find_quote(page, quote) == []


def test_single_word_header_is_supported(tmp_path: Path):
    pdf = _table_pdf(tmp_path / "table.pdf", header="Point")
    document = pymupdf.open(pdf)
    page = document[0]

    hits = capture_evidence.find_quote(page, _row_quote(2, _ROWS[0], "Point"))

    assert len(hits) == 1


def test_ordinary_text_quotes_ending_in_numbers_keep_existing_search(tmp_path: Path):
    pdf = tmp_path / "ordinary-text.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((60, 80), "Chapter 2")
    page.insert_text((60, 130), "\u7b2c 4", fontname="china-s")
    page.insert_text((60, 180), "\u6e29\u5ea6 70.0", fontname="china-s")
    page.insert_text((60, 230), "Device 2   Model X")
    doc.save(pdf)
    doc.close()
    document = pymupdf.open(pdf)
    page = document[0]

    for quote in ("Chapter 2", "\u7b2c 4", "\u6e29\u5ea6 70.0", "Device 2   Model X"):
        assert capture_evidence.find_quote(page, quote)
        assert capture_evidence.search_complete(page, quote) is True


def test_non_whitespace_superscript_is_preserved_in_multi_cell_text_quote(tmp_path: Path):
    pdf = tmp_path / "model-text.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=200)
    values = [
        "DTS-SM-116", "\u9ad8\u4f4e\u6e29\u6e7f\u70ed\u4ea4\u53d8\u8bd5\u9a8c\u7bb1",
        "RTH-10m\u00b3-130-35", "2026-12-10",
    ]
    for x, value in zip((40, 160, 330, 480), values):
        page.insert_text((x, 100), value, fontsize=10,
                         fontname="china-s" if "\u9ad8\u4f4e" in value else "helv")
    doc.save(pdf)
    doc.close()
    document = pymupdf.open(pdf)
    page = document[0]
    quote = "\u3000".join(values)

    assert capture_evidence._query_cells(quote)[2] == "RTH-10m\u00b3-130-35"
    assert capture_evidence.find_quote(page, quote)
    assert capture_evidence.search_complete(page, quote) is True

    wrong_model = quote.replace("m\u00b3", "m3")
    assert capture_evidence.find_quote(page, wrong_model) == []
    assert capture_evidence.search_complete(page, wrong_model) is False
