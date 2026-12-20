#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Capture an evidence screenshot from a PDF page.

The report should cite page + section + surrounding text, not internal line
numbers. This helper crops the region around a search phrase (or a given
rectangle) and saves a PNG that can be embedded in the HTML report.

Examples:
    python capture_evidence.py report.pdf --page 427 --search "2025-12-11" \
        --out evidence/F-01.png --above 80 --below 120 --margin 50
    python capture_evidence.py report.pdf --page 406 --full --border \
        --out evidence/F-05.png
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import pymupdf


def parse_rect(value: str) -> pymupdf.Rect:
    try:
        parts = [float(item) for item in value.split(",")]
    except ValueError as error:
        raise argparse.ArgumentTypeError("rect coordinates must be numbers") from error
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("rect must be x0,y0,x1,y1")
    return pymupdf.Rect(*parts)


def _rect_values(rect: pymupdf.Rect) -> list[float]:
    return [round(value, 2) for value in (rect.x0, rect.y0, rect.x1, rect.y1)]


def _validate_highlight_rect(rect: pymupdf.Rect, page: pymupdf.Page) -> None:
    values = (rect.x0, rect.y0, rect.x1, rect.y1)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("highlight rectangle coordinates must be finite")
    if rect.x1 <= rect.x0 or rect.y1 <= rect.y0:
        raise ValueError("highlight rectangle must have positive width and height")
    if not page.rect.contains(rect):
        raise ValueError(f"highlight rectangle must be within page bounds {page.rect}")
    if rect == page.rect:
        raise ValueError("highlight rectangle cannot cover the full page")


def find_quote(page: pymupdf.Page, quote: str) -> list[pymupdf.Rect]:
    """Locate complete quoted lines and sentences explicitly present in them."""
    composite_table_quote, table_hits = _composite_table_rows(page, quote)
    if composite_table_quote:
        return table_hits
    normalized = re.sub(r"\s+", " ", quote).strip()
    candidates = [normalized]
    matches: dict[tuple[float, float, float, float], pymupdf.Rect] = {}
    for raw_line in quote.splitlines():
        cells = _query_cells(raw_line)
        if len(cells) > 1:
            for cell_hit in _same_text_line_hits(page, cells):
                rect = pymupdf.Rect(cell_hit)
                matches[(rect.x0, rect.y0, rect.x1, rect.y1)] = rect
            continue
        for cell in cells:
            if cell and cell not in candidates:
                candidates.append(cell)
        line = re.sub(r"\s+", " ", raw_line).strip(" \t，,：:。；;“”‘’\"'")
        if line and line not in candidates:
            candidates.append(line)
        for sentence in re.split(r"[；;]|(?<=[。.!?！？])\s*", line):
            sentence = sentence.strip(" \t，,：:。；;“”‘’\"'")
            if len(sentence) >= 12 and sentence not in candidates:
                candidates.append(sentence)
    if any(len(_query_cells(line)) > 1 for line in quote.splitlines()):
        if len(page.search_for(normalized)) != 1:
            candidates = [candidate for candidate in candidates if candidate != normalized]
    for candidate in sorted(dict.fromkeys(candidates), key=len, reverse=True):
        hits = page.search_for(candidate)
        for hit in hits:
            rect = pymupdf.Rect(hit)
            matches[(rect.x0, rect.y0, rect.x1, rect.y1)] = rect
    # PyMuPDF's literal search does not cross a visual line break.  Validate
    # and locate the complete character sequence from ordered PDF words after
    # removing layout whitespace; this keeps wrapped Chinese/table text exact
    # without accepting an arbitrary partial sentence.
    has_grouped_cells = any(len(_query_cells(line)) > 1 for line in quote.splitlines())
    if not matches and not has_grouped_cells:
        fragments = _quote_fragments(quote)
        fragment_hits = [_normalized_word_hits(page, fragment) for fragment in fragments]
        # When the model supplied multiple quoted groups, every group must be
        # located before any of their rectangles are accepted.
        if all(fragment_hits[1:] or fragment_hits):
            for hits in fragment_hits:
                for rect in hits:
                    matches[(rect.x0, rect.y0, rect.x1, rect.y1)] = rect
    return list(matches.values())


def _quote_fragments(quote: str) -> list[str]:
    """Return the full quote plus separately quoted groups when present."""
    fragments = [quote]
    groups = []
    if "」「" in quote:
        groups = [part.strip("「」") for part in quote.split("」「")]
    if not groups:
        groups = re.findall(r"「([^」]+)」", quote)
    if len(groups) > 1:
        fragments.extend(groups)
    return list(dict.fromkeys(fragment for fragment in fragments if fragment.strip()))


def _normalized_word_hits(page: pymupdf.Page, query: str) -> list[pymupdf.Rect]:
    """Map an exact whitespace-insensitive word stream back to its word boxes."""
    def compact(value: str) -> str:
        # Dot leaders are layout punctuation, not substantive quoted content;
        # their extracted count can differ while the two headings and page
        # value remain exact.
        return re.sub(r"[.。·…]{2,}", "", re.sub(r"\s+", "", value))

    needle = compact(query)
    if not needle:
        return []
    query_numbers = re.findall(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", re.sub(r"[.。·…]{2,}", "", query)
    )
    words_by_block: dict[int, list[tuple[str, pymupdf.Rect]]] = {}
    for word in page.get_text("words"):
        text = compact(str(word[4]))
        if text:
            words_by_block.setdefault(int(word[5]), []).append((text, pymupdf.Rect(word[:4])))
    for block_words in words_by_block.values():
        stream: list[str] = []
        spans: list[tuple[int, int, str, pymupdf.Rect]] = []
        offset = 0
        for text, rect in block_words:
            start = offset
            offset += len(text)
            stream.append(text)
            spans.append((start, offset, text, rect))
        start = "".join(stream).find(needle)
        if start < 0:
            continue
        end = start + len(needle)
        matched = [item for item in spans if item[1] > start and item[0] < end]
        matched_numbers = [number for item in matched for number in re.findall(
            r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", item[2]
        )]
        if matched_numbers != query_numbers:
            continue
        return [item[3] for item in matched]
    return []


def _same_text_line_hits(page: pymupdf.Page, cells: list[str]) -> list[pymupdf.Rect]:
    """Return ordered cell hits only when all cells occur on one visual row."""
    text_flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    rows: list[list[pymupdf.Rect]] = []
    for block in page.get_text("dict", flags=text_flags)["blocks"]:
        for line in block.get("lines", []):
            line_rect = pymupdf.Rect(line["bbox"])
            row = next((item for item in rows if any(
                item_rect.y0 < line_rect.y1 and line_rect.y0 < item_rect.y1
                for item_rect in item
            )), None)
            if row is None:
                rows.append([line_rect])
            else:
                row.append(line_rect)
    words = page.get_text("words")
    row_hits: list[list[pymupdf.Rect]] = []
    for line_rects in rows:
        hits: list[pymupdf.Rect] = []
        previous_x = float("-inf")
        for cell in cells:
            word_matches = [pymupdf.Rect(word[:4]) for word in words
                            if word[4] == cell and any(
                                line_rect.intersects(pymupdf.Rect(word[:4]))
                                for line_rect in line_rects
                            ) and word[0] >= previous_x]
            numeric_cell = bool(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", cell))
            matches = word_matches or ([] if numeric_cell else [
                pymupdf.Rect(hit) for hit in page.search_for(cell)
                if any(line_rect.intersects(hit) for line_rect in line_rects)
                and hit.x0 >= previous_x
            ])
            if not matches:
                hits = []
                break
            hit = min(matches, key=lambda item: item.x0)
            hits.append(hit)
            previous_x = hit.x1
        if hits and all(_numeric_cell(cell) for cell in cells):
            row_words = [word for word in words if any(
                line_rect.intersects(pymupdf.Rect(word[:4])) for line_rect in line_rects
            )]
            observed = [str(word[4]) for word in sorted(
                row_words, key=lambda word: (word[0], word[1]),
            ) if _numeric_cell(str(word[4]))]
            if observed != cells:
                continue
        if hits:
            row_hits.append(hits)
    if len(row_hits) != 1:
        return []
    return row_hits[0]


def _query_cells(line: str) -> list[str]:
    """Split a raw layout line on source column separators, preserving exact cell text."""
    wide_spaces = re.sub(r"[\u2000-\u200b\u202f\u205f\u3000]", "\x1f", line)
    normalized = wide_spaces
    return [
        re.sub(r"\s+", " ", cell).strip(" \t，,：:。；;“”‘’\"'")
        for cell in re.split(r"(?:\x1f+| {2,}|\t+)", normalized.strip())
        if cell.strip()
    ]


def _numeric_cell(value: str) -> bool:
    """Return whether a normalized table cell is one complete numeric token."""
    return bool(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value))


def _header_phrase_hits(page: pymupdf.Page, phrase: str) -> list[pymupdf.Rect]:
    """Match a short table header across adjacent words split by line wrapping."""
    needle = re.sub(r"\s+", "", phrase)
    words = page.get_text("words")
    hits: list[pymupdf.Rect] = []
    for start, word in enumerate(words):
        first = re.sub(r"\s+", "", str(word[4]))
        if not first or not needle.startswith(first):
            continue
        if first == needle:
            hits.append(pymupdf.Rect(word[:4]))
            continue
        matched = [pymupdf.Rect(word[:4])]
        combined = first
        previous = matched[0]
        for following in words[start + 1:]:
            token = re.sub(r"\s+", "", str(following[4]))
            if not token:
                continue
            rect = pymupdf.Rect(following[:4])
            horizontal_overlap = max(0.0, min(previous.x1, rect.x1) - max(previous.x0, rect.x0))
            vertical_overlap = max(0.0, min(previous.y1, rect.y1) - max(previous.y0, rect.y0))
            font_height = max(previous.height, rect.height, 1.0)
            same_cell_flow = (
                horizontal_overlap >= min(previous.width, rect.width) * 0.15
                and abs(rect.y0 - previous.y1) <= font_height * 1.5
            ) or (
                vertical_overlap >= min(previous.height, rect.height) * 0.2
                and max(0.0, rect.x0 - previous.x1) <= font_height * 1.5
            )
            if not same_cell_flow:
                break
            combined += token
            if not needle.startswith(combined):
                break
            matched.append(rect)
            if combined == needle:
                union = pymupdf.Rect(matched[0])
                for part in matched[1:]:
                    union |= part
                hits.append(union)
                break
            previous = rect
    return hits


def _ruling_lines(page: pymupdf.Page, *, vertical: bool = False) -> list[tuple[float, float, float]]:
    rules = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            a, b = item[1:3]
            if vertical and abs(a.x - b.x) <= 1 and abs(a.y - b.y) >= 16:
                rules.append((a.x, min(a.y, b.y), max(a.y, b.y)))
            elif not vertical and abs(a.y - b.y) < 0.5:
                rules.append((min(a.x, b.x), max(a.x, b.x), a.y))
    return rules


def _same_table_column(page: pymupdf.Page, header: pymupdf.Rect,
                       row_first_cell: pymupdf.Rect) -> bool:
    """Require the quoted table header and row index to share a ruled column."""
    verticals = _ruling_lines(page, vertical=True)
    x, y = _center(header)
    row_x, row_y = _center(row_first_cell)
    shared = ((cx, top, bottom) for cx, top, bottom in verticals if top <= row_y <= bottom)
    bounds = _column_bounds(shared, x, y)
    return bool(bounds and bounds[0] < row_x < bounds[1])


def _center(bbox) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def _column_bounds(rules, x: float, y: float) -> tuple[float, float] | None:
    cuts = sorted({cx for cx, top, bottom in rules if top <= y <= bottom})
    return next(((left, right) for left, right in zip(cuts, cuts[1:]) if left < x < right), None)


def _composite_table_rows(
    page: pymupdf.Page, quote: str,
) -> tuple[bool, list[pymupdf.Rect]]:
    """Locate every full numeric row in quotes that repeat a table header label.

    The non-row header label must itself be present in a ruled cell above the
    first numeric cell, and each quoted numeric sequence must match one complete
    visual row. A partial numeric fragment never qualifies as a table row.
    """
    paired, paired_hits = _paired_column_quotes(page, quote)
    if paired:
        return True, paired_hits
    layout, layout_hits = _quoted_layout_cells(page, quote)
    if layout:
        return True, layout_hits
    numeric_group, numeric_hits = _composite_plain_numeric_rows(page, quote)
    if numeric_group:
        return True, numeric_hits

    labeled_rows = _quoted_labeled_rows(quote)
    if labeled_rows:
        labeled_hits = _labeled_row_hits(page, labeled_rows)
        if labeled_hits:
            return True, labeled_hits

    segments = re.split(r"(?<=[」』])\s*(?=[「『])", quote.strip())
    parsed: list[tuple[str, list[str]]] = []
    unparsed_segments = False
    for segment in segments:
        segment = segment.strip().strip("「『」』\"'")
        if not segment:
            continue
        cells = _query_cells(segment)
        if not cells:
            unparsed_segments = True
            continue
        first = re.fullmatch(r"(.+?)\s+([+-]?(?:\d+(?:\.\d*)?|\.\d+))", cells[0])
        if not first:
            unparsed_segments = True
            continue
        header = first.group(1).strip()
        row_cells = [first.group(2), *cells[1:]]
        if len(row_cells) < 2:
            unparsed_segments = True
            continue
        if not all(_numeric_cell(cell) for cell in row_cells):
            unparsed_segments = True
            continue
        parsed.append((header, row_cells))
    if not parsed:
        return False, []
    if unparsed_segments:
        return True, []

    row_rects: list[pymupdf.Rect] = []
    for header_text, row_cells in parsed:
        header_hits = _header_phrase_hits(page, header_text)
        cell_hits = _same_text_line_hits(page, row_cells)
        if not header_hits or not cell_hits:
            return True, []
        row = pymupdf.Rect(cell_hits[0])
        for hit in cell_hits[1:]:
            row |= hit
        row_index_rect = cell_hits[0]
        if not any(_same_table_column(page, header, row_index_rect)
                   for header in header_hits if header.y1 < row_index_rect.y0):
            return True, []
        row_rects.append(row)
    return True, row_rects


def _quoted_labeled_rows(quote: str) -> list[tuple[str, list[str]]]:
    """Recognize quoted row labels followed by a complete series of numeric cells."""
    rows = []
    for part in re.split(r"[」』]\s*[；;]?\s*[「『]", quote.strip("「『」』 ")):
        fields = part.split()
        start = len(fields)
        while start and _numeric_cell(fields[start - 1]):
            start -= 1
        if not start or len(fields) - start < 3 or not any(c.isalpha() for c in "".join(fields[:start])):
            return []
        rows.append(("".join(fields[:start]), fields[start:]))
    return rows


def _ruled_row(words, rules, word):
    x, y = _center(word)
    edges = sorted((height, left, right) for left, right, height in rules if left < x < right)
    above = next((edge for edge in reversed(edges) if edge[0] < y), None)
    below = next((edge for edge in edges if edge[0] > y), None)
    if not above or not below:
        return [], []
    band = [w for w in words if above[0] < _center(w)[1] < below[0]]
    row = [w for w in band if max(above[1], below[1]) < _center(w)[0] < min(above[2], below[2])]
    return band, row


def _words_by_text_line(words) -> dict[tuple[int, int], list]:
    lines = {}
    for word in words:
        lines.setdefault(word[5:7], []).append(word)
    return lines


def _word_bounds(words) -> pymupdf.Rect:
    area = pymupdf.Rect()
    for word in words:
        area |= pymupdf.Rect(word[:4])
    return area


def _paired_column_quotes(page, quote):
    """Bind separately quoted identifiers and results to distinct physical table rows."""
    parts = re.split(r"[；;]", quote.strip("。 \r\n"))
    if len(parts) < 2:
        return False, []
    pattern = re.compile(r"\s*[「『]?([A-Za-z0-9]+[-_][A-Za-z0-9_-]+)[」』][^「『」』\n]{1,24}"
                         r"[「『]([^「『」』\n]+)[」』]?\s*")
    pairs = [pattern.fullmatch(part) for part in parts]
    if not any(pairs):
        return False, []
    if not all(pairs):
        return True, []
    words, rules = page.get_text("words"), _ruling_lines(page)
    hits = []
    for pair in pairs:
        ident, result = pair.groups()
        anchors = [w for w in words if w[4] == ident]
        if len(anchors) != 1:
            return True, []
        _, row = _ruled_row(words, rules, anchors[0])
        cells = {}
        for w in row:
            for key in ((w[5],), (w[5], w[6])):
                cells[key] = cells.get(key, "") + w[4]
        if re.sub(r"\s+", "", result) not in cells.values():
            return True, []
        rect = _word_bounds(row)
        if rect in hits:
            return True, []
        hits.append(rect)
    return True, hits


def _quoted_layout_cells(page, quote):
    """Match quoted rows of separated text cells against whole printed lines."""
    groups = re.split(r"[」』]\s*[；;]?\s*[「『]", quote.strip("「『」』 \r\n"))
    if len(groups) < 2:
        return False, []
    rows = [re.split(r"\s{2,}|\u3000+", group.strip()) for group in groups]
    separate_captions = all(len(cells) == 1 and re.fullmatch(
            r"[^（(]+[（(][A-Za-z0-9]+[-_]\d+(?:[~～]\d+)?[）)]", cells[0]
    ) for cells in rows)
    if not separate_captions and any(len(cells) < 2 or not all(any(c.isalpha() for c in text)
                                     for text in cells) for cells in rows):
        return False, []
    by_text = {}
    for words in _words_by_text_line(page.get_text("words")).values():
        by_text.setdefault("".join(w[4] for w in words), []).append(_word_bounds(words))
    hits = []
    for cells in rows:
        found = [by_text.get(re.sub(r"\s+", "", text), []) for text in cells]
        if any(len(matches) != 1 for matches in found):
            return True, []
        row = [matches[0] for matches in found]
        if max(r.y0 for r in row) >= min(r.y1 for r in row) or any(a.x1 > b.x0 for a, b in zip(row, row[1:])):
            return True, []
        if hits and row[0].y0 < hits[-1].y1 and not (
            separate_captions and hits[-1].x1 <= row[0].x0 and hits[-1].y0 < row[0].y1
        ):
            return True, []
        hits.extend(row)
    return True, hits


def sample_measurement_row(page, pairs, clause):
    """Verify exact readings, their row label and aligned sample headers on a continued table."""
    words = page.get_text("words")
    cells = []
    for _, value in pairs:
        matches = [w for w in words if w[4] == value]
        if len(matches) != 1:
            return None
        cells.append(matches[0])
    _, row = _ruled_row(words, _ruling_lines(page), cells[0])
    first_numeric = min((w[0] for w in row if _numeric_cell(w[4])), default=0)
    if not all(cell in row for cell in cells) or not any(
        w[2] <= first_numeric and len(w[4]) >= 2 and w[4] in clause for w in row
    ):
        return None
    # A continued table can have its column headings on the preceding page.
    # Require all sample suffixes on one header line above the data, each
    # overlapping the horizontal position of its own measured value.
    for src in (page.number, page.number - 1):
        if src < 0:
            continue
        header_page = page.parent[src]
        header = words if src == page.number else header_page.get_text("words")
        aligned = []
        header_seen = False
        for (sample, _), cell in zip(pairs, cells):
            x, _ = _center(cell)
            suffix = re.split(r"[-_]", sample)[-1]
            above = [w for w in header if w[0] <= x <= w[2] and (src != page.number or w[3] < cell[1])]
            if src == page.number:
                header_seen |= any(re.search(rf"[-_]\d{{{len(suffix)}}}$", w[4]) for w in above)
            aligned.append([w for w in above if re.search(r"(?:^|[-_])" + re.escape(sample) + "$", w[4])])
        if not all(len(items) == 1 for items in aligned):
            if src == page.number and header_seen:
                return None
            continue
        headers = [items[0] for items in aligned]
        if max(h[1] for h in headers) >= min(h[3] for h in headers):
            return None
        if src != page.number:
            previous, current = (_ruling_lines(p, vertical=True) for p in (header_page, page))
            for h, c in zip(headers, cells):
                upper, lower = _column_bounds(previous, *_center(h)), _column_bounds(current, *_center(c))
                if not upper or not lower or any(abs(a-b) > 1 for a, b in zip(upper, lower)):
                    return None
        return _word_bounds(row)
    return None


def _labeled_row_hits(page: pymupdf.Page, rows: list[tuple[str, list[str]]], *,
                      cited_measurements: bool = False) -> list[pymupdf.Rect]:
    """Verify labels and every numeric column within horizontal PDF table rules."""
    words = page.get_text("words")
    rules = _ruling_lines(page)
    hits = []
    for label, values in rows:
        matches = []
        for first in (w for w in words if w[4] == values[0]):
            band, row = _ruled_row(words, rules, first)
            if not row:
                continue
            if cited_measurements:
                # Narrative comparisons cite individual observations rather than every column.
                columns = sorted((w for w in row if _numeric_cell(w[4])), key=lambda w: w[0])
                numbers = iter(w[4] for w in columns)
                if not all(value in numbers for value in values):
                    continue
            else:
                columns = sorted((w for w in band if w[0] >= first[0]), key=lambda w: w[0])
                if [w[4] for w in columns] != values or any(w not in row for w in columns):
                    continue
            # The label may occupy multiple lines or share its cell with a translation.
            labels = ["".join(w[4] for w in fields)
                      for fields in _words_by_text_line(w for w in row if w[2] <= columns[0][0]).values()]
            if cited_measurements:
                if not any(re.match(re.escape(label) + r"(?:$|[（(])", line) for line in labels):
                    continue
            elif (any(_numeric_cell(w[4]) for w in row if w[2] <= first[0])
                  or label not in [*labels, "".join(labels)]):
                continue
            rect = _word_bounds(row)
            if not cited_measurements or rect not in matches:
                matches.append(rect)
        if len(matches) != 1 or (hits and matches[0].y0 <= hits[-1].y0):
            return []
        hits.append(matches[0])
    return hits


def _composite_plain_numeric_rows(
    page: pymupdf.Page, quote: str,
) -> tuple[bool, list[pymupdf.Rect]]:
    """Require every delimited numeric-only segment to match one complete source row."""
    raw_segments = re.split(r"[;；\r\n]+|(?<=[」』])\s*(?=[「『])", quote.strip())
    segments = [segment.strip(" \t「『」』\"'") for segment in raw_segments if segment.strip()]
    if not segments:
        return False, []

    tokens_by_segment = [segment.split() for segment in segments]
    numeric_segments = [
        bool(tokens) and all(_numeric_cell(token) for token in tokens)
        for tokens in tokens_by_segment
    ]
    delimited = len(raw_segments) > 1
    recognized = (
        all(numeric_segments) and (delimited or len(tokens_by_segment[0]) >= 2)
        or delimited and any(is_numeric and len(tokens) >= 2
                             for is_numeric, tokens in zip(numeric_segments, tokens_by_segment))
    )
    if not recognized:
        return False, []

    if any(not is_numeric or len(tokens) < 2
           for is_numeric, tokens in zip(numeric_segments, tokens_by_segment)):
        return True, []

    row_rects: list[pymupdf.Rect] = []
    for tokens in tokens_by_segment:
        cell_hits = _same_text_line_hits(page, tokens)
        if not cell_hits:
            return True, []
        row = pymupdf.Rect(cell_hits[0])
        for hit in cell_hits[1:]:
            row |= hit
        if row in row_rects:
            return True, []
        row_rects.append(row)
    return True, row_rects


def search_complete(page: pymupdf.Page, query: str | None) -> bool | None:
    """Report whether the full quote, all source lines, or all exact table cells exist."""
    if not query:
        return None
    composite_table_quote, _table_hits = _composite_table_rows(page, query)
    if composite_table_quote:
        return bool(_table_hits)
    normalized = re.sub(r"\s+", " ", query).strip()
    has_grouped_cells = any(len(_query_cells(line)) > 1 for line in query.splitlines())
    normalized_hits = page.search_for(normalized) if normalized else []
    has_numbers = bool(re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", query))
    if (normalized and not has_numbers
            and (not has_grouped_cells and normalized_hits
                 or has_grouped_cells and len(normalized_hits) == 1)):
        return True
    if normalized and not has_grouped_cells and _normalized_word_hits(page, normalized):
        return True
    lines = [
        re.sub(r"\s+", " ", line).strip(" \t，,：:。；;“”‘’\"'")
        for line in query.splitlines()
    ]
    lines = [line for line in lines if line]
    if lines and not has_grouped_cells and all(page.search_for(line) for line in lines):
        return True
    grouped_cells = [_query_cells(line) for line in query.splitlines() if line.strip()]
    if not grouped_cells:
        return False
    if all(
        bool(_same_text_line_hits(page, cells)) if len(cells) > 1
        else bool(page.search_for(cells[0]))
        for cells in grouped_cells
    ):
        return True
    fragments = _quote_fragments(query)
    groups = fragments[1:] if len(fragments) > 1 else []
    return bool(groups and all(_normalized_word_hits(page, group) for group in groups))


def _matching_line_bounds(page: pymupdf.Page, hits: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """Return full text-line bounds containing any exact quote hit."""
    bounds: list[pymupdf.Rect] = []
    text_flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=text_flags)["blocks"]:
        for line in block.get("lines", []):
            line_rect = pymupdf.Rect(line["bbox"])
            if any(line_rect.intersects(hit) for hit in hits):
                bounds.append(line_rect)
    return bounds


def _save_optimized_evidence_png(image, output: Path, *, max_side: int = 1440) -> None:
    """Bound evidence pixel dimensions and palette-compress document/table crops without losing clarity."""
    from PIL import Image

    if max(image.width, image.height) > max_side:
        scale_ratio = max_side / float(max(image.width, image.height))
        new_size = (
            max(1, int(round(image.width * scale_ratio))),
            max(1, int(round(image.height * scale_ratio))),
        )
        image = image.resize(new_size, Image.Resampling.LANCZOS)
    if image.mode != "RGB":
        image = image.convert("RGB")
    if image.getcolors(maxcolors=4096) is not None:
        quantized = image.quantize(
            colors=256,
            method=Image.Quantize.FASTOCTREE,
            dither=Image.Dither.NONE,
        )
        quantized.save(output, format="PNG", optimize=True, compress_level=6)
    else:
        image.save(output, format="PNG", compress_level=6)


def capture_evidence_in_process(
    doc: pymupdf.Document,
    *,
    page_number: int,
    out_path: str | Path,
    search: str | None = None,
    rect: pymupdf.Rect | None = None,
    highlight_rect: pymupdf.Rect | None = None,
    full: bool = False,
    dpi: int = 160,
    margin: float = 28.0,
    above: float = 60.0,
    below: float = 32.0,
    border: bool = False,
) -> str:
    """Capture one evidence crop directly from an already-open PyMuPDF document."""
    if not 1 <= page_number <= doc.page_count:
        raise ValueError(f"Page {page_number} out of range 1..{doc.page_count}")
    page = doc[page_number - 1]
    source_hits = find_quote(page, search) if search else []
    hits = [pymupdf.Rect(hit) * page.rotation_matrix for hit in source_hits]
    if search and not hits:
        raise ValueError(f"Search text not found on page {page_number}: {search!r}")
    if highlight_rect is not None:
        _validate_highlight_rect(highlight_rect, page)

    if full:
        clip = page.rect
    elif rect is not None:
        clip = rect
        hits = [hit for hit in hits if clip.intersects(hit)]
        if search and not hits:
            raise ValueError(f"Search text not found inside rectangle on page {page_number}: {search!r}")
        if highlight_rect is not None and not clip.contains(highlight_rect):
            raise ValueError("highlight rectangle must be fully inside the explicit clip rectangle")
    elif highlight_rect is not None:
        region = pymupdf.Rect(highlight_rect)
        if hits:
            for hit in hits:
                region |= hit
        clip = pymupdf.Rect(
            max(page.rect.x0, region.x0 - margin),
            max(page.rect.y0, region.y0 - above),
            min(page.rect.x1, region.x1 + margin),
            min(page.rect.y1, region.y1 + below),
        )
    elif search:
        hit = pymupdf.Rect(hits[0])
        for fragment in hits[1:]:
            hit |= fragment
        line_bounds = [bound * page.rotation_matrix for bound in _matching_line_bounds(page, source_hits)]
        for line_bound in line_bounds:
            hit.x0 = min(hit.x0, line_bound.x0)
            hit.x1 = max(hit.x1, line_bound.x1)
        clip = pymupdf.Rect(
            max(page.rect.x0, hit.x0 - margin),
            max(page.rect.y0, hit.y0 - above),
            min(page.rect.x1, hit.x1 + margin),
            min(page.rect.y1, hit.y1 + below),
        )
    else:
        raise ValueError("Provide --search, --rect, or --full")

    pixmap = page.get_pixmap(clip=clip, dpi=dpi, alpha=False)
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    annotated_rects = list(hits)
    if highlight_rect is not None:
        annotated_rects.append(highlight_rect)
    from PIL import Image, ImageDraw

    image = Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
    if annotated_rects:
        draw = ImageDraw.Draw(image, "RGBA")
        scale = dpi / 72
        for match in annotated_rects:
            box = [round((match.x0 - clip.x0) * scale), round((match.y0 - clip.y0) * scale),
                   round((match.x1 - clip.x0) * scale), round((match.y1 - clip.y0) * scale)]
            draw.rectangle(box, fill=(220, 38, 38, 45), outline=(185, 28, 28, 235), width=3)
    if border:
        draw = ImageDraw.Draw(image)
        width, height = image.size
        draw.rectangle([2, 2, width - 3, height - 3], outline=(180, 35, 24), width=4)
    _save_optimized_evidence_png(image, output)

    if search and highlight_rect is not None:
        annotation_mode = "search+highlight_rect"
    elif search:
        annotation_mode = "search"
    elif highlight_rect is not None:
        annotation_mode = "highlight_rect"
    else:
        annotation_mode = "none"
    meta = {
        "page": page_number,
        "clip": [round(clip.x0, 2), round(clip.y0, 2), round(clip.x1, 2), round(clip.y1, 2)],
        "search": search,
        "search_complete": search_complete(page, search),
        "dpi": dpi,
        "annotation_mode": annotation_mode,
        "annotated_rects": [_rect_values(item) for item in annotated_rects],
    }
    output.with_suffix(output.suffix + ".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return f"[OK] {output} page={page_number} clip=({clip.x0:.0f},{clip.y0:.0f},{clip.x1:.0f},{clip.y1:.0f})"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Capture a PDF page region as evidence.")
    parser.add_argument("pdf", help="Source PDF")
    parser.add_argument("--page", type=int, required=True, help="1-based page number")
    parser.add_argument("--search", help="Text to locate and highlight on the page")
    parser.add_argument("--rect", type=parse_rect, help="Explicit clip rectangle in PDF points")
    parser.add_argument("--highlight-rect", type=parse_rect,
                        help="Mark a specific issue region in visible page PDF points")
    parser.add_argument("--full", action="store_true", help="Capture the full page")
    parser.add_argument("--above", type=float, default=60, help="Points above the search match")
    parser.add_argument("--below", type=float, default=32, help="Points below the search match")
    parser.add_argument("--margin", type=float, default=28, help="Points left/right of the match")
    parser.add_argument("--dpi", type=int, default=160, help="Render DPI")
    parser.add_argument("--border", action="store_true", help="Draw a red border (for blank/edge evidence)")
    parser.add_argument("--out", required=True, help="Output PNG path")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        raise SystemExit(f"File not found: {pdf_path}")
    with pymupdf.open(pdf_path) as doc:
        try:
            message = capture_evidence_in_process(
                doc,
                page_number=args.page,
                out_path=args.out,
                search=args.search,
                rect=args.rect,
                highlight_rect=args.highlight_rect,
                full=args.full,
                dpi=args.dpi,
                margin=args.margin,
                above=args.above,
                below=args.below,
                border=args.border,
            )
        except ValueError as error:
            detail = str(error)
            if detail.startswith("highlight rectangle"):
                parser.error(detail)
            raise SystemExit(detail) from None
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
