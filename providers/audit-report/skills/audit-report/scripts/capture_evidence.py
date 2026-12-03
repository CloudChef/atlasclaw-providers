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
        if hits:
            row_hits.append(hits)
    if len(row_hits) != 1:
        return []
    return row_hits[0]


def _query_cells(line: str) -> list[str]:
    """Split a raw layout line on source column separators, preserving exact cell text."""
    return [
        re.sub(r"\s+", " ", cell).strip(" \t，,：:。；;“”‘’\"'")
        for cell in re.split(r"(?: {2,}|\t+)", line.strip())
        if cell.strip()
    ]


def search_complete(page: pymupdf.Page, query: str | None) -> bool | None:
    """Report whether the full quote, all source lines, or all exact table cells exist."""
    if not query:
        return None
    normalized = re.sub(r"\s+", " ", query).strip()
    has_grouped_cells = any(len(_query_cells(line)) > 1 for line in query.splitlines())
    normalized_hits = page.search_for(normalized) if normalized else []
    has_numbers = bool(re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", query))
    if (normalized and not has_numbers
            and (not has_grouped_cells and normalized_hits
                 or has_grouped_cells and len(normalized_hits) == 1)):
        return True
    if normalized and has_numbers and not has_grouped_cells and _normalized_word_hits(page, normalized):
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
    doc = pymupdf.open(pdf_path)
    if not 1 <= args.page <= doc.page_count:
        raise SystemExit(f"Page {args.page} out of range 1..{doc.page_count}")
    page = doc[args.page - 1]
    source_hits = find_quote(page, args.search) if args.search else []
    hits = [pymupdf.Rect(hit) * page.rotation_matrix for hit in source_hits]
    if args.search and not hits:
        raise SystemExit(f"Search text not found on page {args.page}: {args.search!r}")
    if args.highlight_rect is not None:
        try:
            _validate_highlight_rect(args.highlight_rect, page)
        except ValueError as error:
            parser.error(str(error))

    if args.full:
        clip = page.rect
    elif args.rect is not None:
        clip = args.rect
        hits = [hit for hit in hits if clip.intersects(hit)]
        if args.search and not hits:
            raise SystemExit(f"Search text not found inside rectangle on page {args.page}: {args.search!r}")
        if args.highlight_rect is not None and not clip.contains(args.highlight_rect):
            parser.error("highlight rectangle must be fully inside the explicit clip rectangle")
    elif args.highlight_rect is not None:
        region = pymupdf.Rect(args.highlight_rect)
        if hits:
            for hit in hits:
                region |= hit
        clip = pymupdf.Rect(
            max(page.rect.x0, region.x0 - args.margin),
            max(page.rect.y0, region.y0 - args.above),
            min(page.rect.x1, region.x1 + args.margin),
            min(page.rect.y1, region.y1 + args.below),
        )
    elif args.search:
        # Keep separate wrapped-line boxes so a multi-line quote does not select
        # the empty space between its first and last line. Expand horizontally
        # to the complete source text lines so short model/ID matches retain
        # their surrounding field context in the rendered crop.
        hit = pymupdf.Rect(hits[0])
        for fragment in hits[1:]:
            hit |= fragment
        line_bounds = [bound * page.rotation_matrix for bound in _matching_line_bounds(page, source_hits)]
        for line_bound in line_bounds:
            hit.x0 = min(hit.x0, line_bound.x0)
            hit.x1 = max(hit.x1, line_bound.x1)
        clip = pymupdf.Rect(
            max(page.rect.x0, hit.x0 - args.margin),
            max(page.rect.y0, hit.y0 - args.above),
            min(page.rect.x1, hit.x1 + args.margin),
            min(page.rect.y1, hit.y1 + args.below),
        )
    else:
        raise SystemExit("Provide --search, --rect, or --full")

    pixmap = page.get_pixmap(clip=clip, dpi=args.dpi, alpha=False)
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(output))
    annotated_rects = list(hits)
    if args.highlight_rect is not None:
        annotated_rects.append(args.highlight_rect)
    if annotated_rects:
        from PIL import Image, ImageDraw

        image = Image.open(output).convert("RGB")
        draw = ImageDraw.Draw(image, "RGBA")
        scale = args.dpi / 72
        for match in annotated_rects:
            box = [round((match.x0 - clip.x0) * scale), round((match.y0 - clip.y0) * scale),
                   round((match.x1 - clip.x0) * scale), round((match.y1 - clip.y0) * scale)]
            draw.rectangle(box, fill=(220, 38, 38, 45), outline=(185, 28, 28, 235), width=3)
        image.save(output)

    if args.search and args.highlight_rect is not None:
        annotation_mode = "search+highlight_rect"
    elif args.search:
        annotation_mode = "search"
    elif args.highlight_rect is not None:
        annotation_mode = "highlight_rect"
    else:
        annotation_mode = "none"
    meta = {
        "page": args.page,
        "clip": [round(clip.x0, 2), round(clip.y0, 2), round(clip.x1, 2), round(clip.y1, 2)],
        "search": args.search,
        "search_complete": search_complete(page, args.search),
        "dpi": args.dpi,
        "annotation_mode": annotation_mode,
        "annotated_rects": [_rect_values(rect) for rect in annotated_rects],
    }
    output.with_suffix(output.suffix + ".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if args.border:
        from PIL import Image, ImageDraw

        image = Image.open(output).convert("RGB")
        draw = ImageDraw.Draw(image)
        width, height = image.size
        draw.rectangle([2, 2, width - 3, height - 3], outline=(180, 35, 24), width=4)
        image.save(output)

    print(f"[OK] {output} page={args.page} clip=({clip.x0:.0f},{clip.y0:.0f},{clip.x1:.0f},{clip.y1:.0f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
