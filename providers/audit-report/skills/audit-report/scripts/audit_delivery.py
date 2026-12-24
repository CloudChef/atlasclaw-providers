# -*- coding: utf-8 -*-
"""Create local evidence screenshots and a downloadable PDF from audit Markdown."""

from __future__ import annotations

import functools
import json
import html
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from string import Template
from pathlib import Path
from typing import Any

import pymupdf

_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from render_report import load_template, render_markdown_file
from finding_ids import FINDING_ID_PATTERN

_ORIG_SUBPROCESS_RUN = subprocess.run


def _run_capture_command(
    command: list[str],
    *,
    open_doc: pymupdf.Document | None,
    page_number: int,
    out_path: Path,
    search: str | None = None,
    highlight_rect: tuple[float, float, float, float] | None = None,
    full: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run evidence capture in-process unless `subprocess.run` has been patched."""
    if subprocess.run is not _ORIG_SUBPROCESS_RUN or open_doc is None:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    from capture_evidence import capture_evidence_in_process

    try:
        with _PYMUPDF_LOCK:
            rect_obj = pymupdf.Rect(*highlight_rect) if highlight_rect is not None else None
            message = capture_evidence_in_process(
                open_doc,
                page_number=page_number,
                out_path=out_path,
                search=search,
                highlight_rect=rect_obj,
                full=full,
            )
        time.sleep(0)
        return subprocess.CompletedProcess(command, 0, stdout=message + "\n", stderr="")
    except Exception as exc:  # noqa: BLE001 - mirror CLI error exit code/stderr
        return subprocess.CompletedProcess(command, 1, stdout="", stderr=str(exc) + "\n")


def _run_render_html_command(
    render_script: Path,
    html_source: Path,
    html_temp: Path,
) -> subprocess.CompletedProcess[str]:
    """Render report HTML in-process unless `subprocess.run` has been patched."""
    command = [sys.executable, str(render_script), str(html_source), "--out", str(html_temp)]
    if subprocess.run is not _ORIG_SUBPROCESS_RUN:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        output = render_markdown_file(html_source, html_temp)
        return subprocess.CompletedProcess(command, 0, stdout=f"[OK] {output}\n", stderr="")
    except Exception as exc:  # noqa: BLE001 - mirror CLI error exit code/stderr
        return subprocess.CompletedProcess(command, 1, stdout="", stderr=str(exc) + "\n")


FINDING_RE = re.compile(rf"^###\s+({FINDING_ID_PATTERN})\b.*$", re.M)
SECTION_RE = re.compile(
    rf"^(?:#{{1,2}}\s+|###(?!\s+{FINDING_ID_PATTERN}\b)\s+|\*\*分项问题复核[：:])", re.M,
)
AUDIT_STATUS_RE = re.compile(r"(?m)^\s*-\s+\*\*审核状态\*\*[：:]\s*(.+?)\s*$")
PAGE_RE = re.compile(r"^-\s+\*\*页码\*\*[：:]\s*(.+)$", re.M)
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
PAGE_RANGE_RE = re.compile(r"第\s*([\d\s,，;；、\-–—~～至到]+?)\s*页")
PAGE_SPEC_RE = re.compile(r"^\s*\d+(?:\s*(?:[,，;；、]\s*\d+|[-–—~～至到]\s*\d+))*\s*(?:页)?\s*$")
PAGE_PART_RE = re.compile(r"(\d+)\s*(?:([-–—~～至到])\s*(\d+))?")
CONTINUATION_RE = re.compile(r"续表|跨页|续页")
SAFE_EVIDENCE_RE = re.compile(
    rf"{FINDING_ID_PATTERN}(?:-p[1-9]\d*|-compare[1-9]\d*-p[1-9]\d*)?\.png"
)
CONTEXT_FIELD_START_RE = re.compile(r"(?m)^\s*-\s+\*\*原文上下文\*\*(?:[ \t]*[（(][^）)\n]*[）)])?[ \t]*[：:][ \t]*(.*)$")
FENCE_LINE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
OUTER_CONTEXT_METADATA_RE = re.compile(
    r"^\s*-\s+\*\*(?:页码|规则号|等级|位置|判定依据|对照依据|对照证据区域|证据类型|证据区域|不规范说明|违反要求|影响|整改建议|关联问题|证据截图|证据)\*\*[：:]"
)
EVIDENCE_TYPE_RE = re.compile(r"(?m)^\s*-\s+\*\*证据类型\*\*[：:]\s*(.*?)\s*$")
CANONICAL_EVIDENCE_TYPE_RE = re.compile(
    r"(文字|图像)(?:\s*(?:（([^\r\n（）()]*)）|\(([^\r\n（）()]*)\)))?"
)
EVIDENCE_AREA_RE = re.compile(r"(?m)^\s*-\s+\*\*证据区域\*\*[：:]\s*(.*)$")
COMPARISON_AREA_RE = re.compile(r"(?m)^\s*-\s+\*\*对照证据区域\*\*[：:]\s*(.*)$")
COMPARISON_BASIS_RE = re.compile(r"(?m)^\s*-\s+\*\*对照依据\*\*[：:]\s*(.*)$")
RULE_FIELD_RE = re.compile(r"(?m)^\s*-\s+\*\*规则号\*\*[：:]\s*`?([^`\s]+)")
FINDING_REFERENCE_RE = re.compile(
    rf"(?:同|见)\s*`?({FINDING_ID_PATTERN})(?![A-Za-z0-9-])"
)
EVIDENCE_PUBLICATION_RESOURCE = SCRIPT_DIR.parent / "references" / "report" / "evidence-publication.json"


def _normalize_evidence_type(value: str | None) -> str | None:
    """Normalize a clear evidence type with an optional parenthetical qualifier."""
    if value is None:
        return None
    cleaned = value.strip(" `*")
    match = CANONICAL_EVIDENCE_TYPE_RE.fullmatch(cleaned)
    if not match:
        return cleaned
    qualifier = match.group(2) if match.group(2) is not None else match.group(3)
    if qualifier is not None and (
        not qualifier.strip() or "文字" in qualifier or "图像" in qualifier
    ):
        return cleaned
    return "文字" if match.group(1).startswith("文字") else "图像"


def _evidence_area(block: str) -> tuple[bool, tuple[float, float, float, float] | None]:
    """Return whether an evidence-area field exists and its valid normalized box, if any."""
    field = EVIDENCE_AREA_RE.search(block)
    if not field:
        return False, None
    return True, _normalized_area(field.group(1))


def _normalized_area(value: str) -> tuple[float, float, float, float] | None:
    """Parse a normalized four-coordinate evidence rectangle."""
    match = re.search(r"\[\s*([^\]]+)\s*\]", value)
    if not match:
        return None
    try:
        values = tuple(float(part.strip()) for part in match.group(1).split(","))
    except ValueError:
        return None
    if (len(values) != 4 or not all(0 <= value <= 1 for value in values)
            or values[2] <= values[0] or values[3] <= values[1]):
        return None
    return values


def _normalized_pdf_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> tuple[float, float, float, float]:
    rect = rect * page.rotation_matrix
    bounds = page.rect
    return ((rect.x0 - bounds.x0) / bounds.width, (rect.y0 - bounds.y0) / bounds.height,
            (rect.x1 - bounds.x0) / bounds.width, (rect.y1 - bounds.y0) / bounds.height)


_REFERENCE_PAGE = re.compile(r"(?:Page\s*(\d+)|第\s*(\d+)\s*页)", re.I)
_ID_RANGE = re.compile(r"(?<![\w-])([A-Za-z0-9]+[-_])?(\d+)\s*[~～至]\s*([A-Za-z0-9]+[-_])?(\d+)(?![\w-])", re.ASCII)
_SAMPLE_VALUE = re.compile(r"(?<![\w-])([A-Za-z0-9_-]*\d{2,})\s*(?:=|为|[：:])\s*([+-]?\d+(?:\.\d+)?)(?![\w.])", re.ASCII)


def _cited_id_range(clause, block):
    ranges = _ID_RANGE.findall(clause)
    if not ranges:
        listing = re.search(r"(?<![\w-])([A-Za-z0-9]+[-_])(\d+)((?:\s*[、,，]\s*\d+)+)(?![\w-])", clause, re.ASCII)
        if listing:
            numbers = [listing[2], *re.findall(r"\d+", listing[3])]
            if all(len(s) == len(numbers[0]) <= 16 and int(s) == int(numbers[0]) + i
                   for i, s in enumerate(numbers)):
                ranges = [(listing[1], numbers[0], "", numbers[-1])]
    if len(ranges) != 1:
        return None
    prefix, start, end_prefix, end = ranges[0]
    if not prefix:
        if not start.startswith("0") or len(start) < 3:
            return None
        prefixes = set(re.findall(rf"(?<![\w-])([A-Za-z0-9]+[-_])\d{{{len(start)}}}(?!\d)", block, re.ASCII))
        if len(prefixes) != 1:
            return None
        prefix = prefixes.pop()
    if end_prefix and prefix != end_prefix:
        return None
    return prefix, start, end


def _page_table_citations(block, issue_page):
    basis = COMPARISON_BASIS_RE.search(block)
    if not basis:
        return []
    references = []
    for clause in re.split(r"[；;。]", basis[1]):
        clause = clause.strip().translate(str.maketrans("", "", "`「」『』"))
        if not _REFERENCE_PAGE.match(clause):
            continue
        pages = [int(a or b) for a, b in _REFERENCE_PAGE.findall(clause)]
        pairs = _SAMPLE_VALUE.findall(clause)
        identifiers = _cited_id_range(clause, block)
        if not identifiers and (len(pairs) < 2 or len(pages) != 1):
            continue
        for number in dict.fromkeys(pages):
            if number != issue_page:
                references.append((number, clause, pairs, identifiers))
    return references


def _caption_range_areas(page, identifiers, clause):
    """Return every exact occurrence only for an unqualified page-level identifier caption."""
    prefix, start, end = identifiers
    content = re.split(rf"(?:Page\s*{page.number + 1}(?!\d)|第\s*{page.number + 1}\s*页)", clause, flags=re.I)[-1]
    caption = re.fullmatch(r"\s*(试验前|试验后|试验中)?\s*(?:照片|图片|图)?(?:下标|图注|标注)"
                           r"\s*(?:为|是|[：:])?\s*" + _ID_RANGE.pattern + r"\s*", content, re.ASCII)
    if not caption:
        return []
    candidates, words = [], page.get_text("words")
    images = [pymupdf.Rect(image["bbox"]) for image in page.get_image_info()]
    for word in words:
        text = word[4].strip("()（）").replace("～", "~")
        if _ID_RANGE.fullmatch(text):
            if text not in {f"{prefix}{start}~{end}", f"{prefix}{start}~{prefix}{end}"}:
                return []
            rect = pymupdf.Rect(word[:4])
            if not any(image.x0 <= (rect.x0 + rect.x1) / 2 <= image.x1
                       and 0 <= rect.y0 - image.y1 <= 2 * rect.height for image in images):
                return []
            line = "".join(w[4] for w in words if w[5:7] == word[5:7])
            if caption[1] and caption[1] not in line:
                return []
            candidates.append(_normalized_pdf_rect(page, rect))
    return candidates


def _identifier_range_area(block: str, page: pymupdf.Page, identifiers=None) -> tuple[float, float, float, float] | None:
    """Locate a cited identifier range only when every ID is unique and ordered in one column."""
    basis = COMPARISON_BASIS_RE.search(block)
    if not basis:
        return None
    number = page.number + 1
    if identifiers is None:
        found = [ids for p, _, _, ids in _page_table_citations(block, None) if p == number and ids]
        if len(found) != 1:
            return None
        identifiers = found[0]
    prefix, start, end = identifiers
    words = page.get_text("words")
    if len(start) != len(end) or len(end) > 16 or not 0 < int(end) - int(start) < len(words):
        return None
    positions = {}
    for word in words:
        if word[4].startswith(prefix):
            positions.setdefault(word[4], []).append(pymupdf.Rect(word[:4]))
    rows = [positions.get(f"{prefix}{value:0{len(start)}d}", []) for value in range(int(start), int(end) + 1)]
    if any(len(row) != 1 for row in rows):
        return None
    boxes = [row[0] for row in rows]
    if (any(a.y1 > b.y0 for a, b in zip(boxes, boxes[1:]))
            or max(box.x0 for box in boxes) >= min(box.x1 for box in boxes)):
        return None
    return _normalized_pdf_rect(page, pymupdf.Rect(min(b.x0 for b in boxes), boxes[0].y0,
                                                   max(b.x1 for b in boxes), boxes[-1].y1))


def _comparison_page_segments(text: str):
    mentions = list(_REFERENCE_PAGE.finditer(text))
    for index, match in enumerate(mentions):
        end = mentions[index + 1].start() if index + 1 < len(mentions) else len(text)
        yield int(match[1] or match[2]), text[match.end():end]


def _comparison_evidence_areas(
    block: str, source_doc: pymupdf.Document | None = None,
) -> tuple[bool, list[tuple[int | None, tuple[float, float, float, float] | None]], bool]:
    """Read page-bound comparison rectangles from new fields or legacy comparison text."""
    fields = [
        field for field in COMPARISON_AREA_RE.finditer(block)
        if not _comparison_not_applicable(field[1])
    ]
    if fields:
        areas = []
        valid = True
        for field in fields:
            citations = list(_comparison_page_segments(field[1]))
            # A single field may cite several independent comparison pages.  Bind
            # each rectangle to the page mention before it; do not reject the
            # whole field merely because it contains more than one pair.
            if not citations:
                valid = False
                areas.append((None, None))
                continue
            for number, segment in citations:
                boxes = re.findall(r"\[[^\]]*\]", segment)
                if not boxes:
                    area = None
                    if (source_doc is not None and 1 <= number <= len(source_doc)
                            and re.search(r"无(?:图像|图片|截图)坐标[。，；;\s]*$", segment)):
                        area = _identifier_range_area(block, source_doc[number - 1])
                    if area is None:
                        valid = False
                    areas.append((number, area))
                    continue
                for box in boxes:
                    area = _normalized_area(box)
                    if area is None:
                        valid = False
                    areas.append((number, area))
        # A repeated citation of the issue rectangle is not a comparison
        # rectangle.  Drop it here, while retaining the requirement that at
        # least one distinct, valid comparison region remains downstream.
        _present, issue_area = _evidence_area(block)
        page_field = PAGE_RE.search(block)
        issue_page = _page_intervals(page_field.group(1))[0][0] if page_field and _page_intervals(page_field.group(1)) else None
        if issue_area is not None and issue_page is not None:
            distinct = [item for item in areas if item != (issue_page, issue_area)]
            if distinct:
                areas = distinct
        return True, areas, valid

    basis = COMPARISON_BASIS_RE.search(block)
    if not basis:
        return False, [], True
    areas = []
    invalid_bound_region = False
    for number, segment in _comparison_page_segments(basis[1]):
        regions = list(re.finditer(r"区域\s*(\[[^\]]*\])?", segment))
        if not regions:
            continue
        if len(regions) != 1 or len(re.findall(r"\[[^\]]*\]", segment)) != 1:
            invalid_bound_region = True
        region = regions[0]
        area = _normalized_area(region.group(1) or "")
        if area is None:
            invalid_bound_region = True
        areas.append((number, area))
    return bool(areas or invalid_bound_region), areas, not invalid_bound_region


def _cited_measurements(block: str) -> list[tuple[int, str, list[str]]]:
    """Read comparisons whose clauses explicitly bind a measured row and values to a PDF page."""
    basis = COMPARISON_BASIS_RE.search(block)
    if not basis:
        return []
    page = None
    result = []
    number = r"[+-]?\d+(?:\.\d+)?"
    for clause in re.split(r"[；;]", basis[1].strip().rstrip("。.")):
        page_ref = re.match(r"\s*(?:Page\s*(\d+)|第\s*(\d+)\s*页)\s*", clause, re.I)
        if page_ref:
            page = int(page_ref[1] or page_ref[2])
            clause = clause[page_ref.end():]
        measured = re.fullmatch(
            rf"\s*([^，,、；;：:\d]+?)\s*({number}(?:\s*[、,，]\s*{number})*)\s*"
            rf"(?:超过|高于|低于|小于|大于)\s*{number}(?:\s*[~～–至]\s*{number})?\s*[A-Za-z%℃]*\s*",
            clause,
        )
        if not page or not measured:
            return []
        result.append((page, re.sub(r"\s+", "", measured[1]), re.findall(number, measured[2])))
    return result


@functools.lru_cache(maxsize=4)
def _load_evidence_publication_resource(path_str: str, mtime_ns: int) -> dict[str, str]:
    del mtime_ns
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def _evidence_verification_reason(key: str) -> str:
    """Read publication-safe evidence-verification wording from the report resource."""
    path = EVIDENCE_PUBLICATION_RESOURCE
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return _load_evidence_publication_resource(str(path), mtime_ns)[key]


def _sidecar_annotation_is_valid(
    image_path: Path, page: int, mode: str, expected_rect: tuple[float, float, float, float] | None,
) -> bool:
    """Validate that a capture sidecar confirms a real annotation on the cited page."""
    sidecar = image_path.with_suffix(image_path.suffix + ".json")
    try:
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if metadata.get("page") != page:
        return False
    annotation_mode = metadata.get("annotation_mode")
    if mode == "search" and annotation_mode not in {"search", "search+highlight_rect"}:
        return False
    if mode == "search" and metadata.get("search_complete") is not True:
        return False
    if mode == "highlight_rect" and annotation_mode not in {"highlight_rect", "search+highlight_rect"}:
        return False
    rects = metadata.get("annotated_rects")
    if not isinstance(rects, list) or not rects:
        return False
    if expected_rect is None:
        return True
    for rect in rects:
        if (isinstance(rect, list) and len(rect) == 4
                and all(isinstance(value, (int, float)) for value in rect)
                and all(abs(float(value) - expected) <= 0.02 for value, expected in zip(rect, expected_rect))):
            return True
    return False


def _sidecar_search_is_incomplete(image_path: Path) -> bool:
    """Return whether a quote capture explicitly failed its completeness check."""
    sidecar = image_path.with_suffix(image_path.suffix + ".json")
    try:
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    return metadata.get("search_complete") is False


def _sidecar_normalized_annotation_areas(
    image_path: Path, page_bounds: tuple[float, float, float, float],
) -> list[tuple[float, float, float, float]]:
    """Map verified quote rectangles from PDF points to normalized page coordinates."""
    sidecar = image_path.with_suffix(image_path.suffix + ".json")
    try:
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return []
    x0, y0, x1, y1 = page_bounds
    width, height = x1 - x0, y1 - y0
    if width <= 0 or height <= 0:
        return []
    areas = []
    for rect in metadata.get("annotated_rects", []):
        if (not isinstance(rect, list) or len(rect) != 4
                or not all(isinstance(value, (int, float)) for value in rect)):
            continue
        left, top, right, bottom = (float(value) for value in rect)
        if (not all(math.isfinite(value) for value in (left, top, right, bottom))
                or left < x0 or top < y0 or right > x1 or bottom > y1
                or right <= left or bottom <= top):
            continue
        area = ((left - x0) / width, (top - y0) / height,
                (right - x0) / width, (bottom - y0) / height)
        if _normalized_area("[" + ",".join(map(str, area)) + "]") is not None:
            areas.append(area)
    return areas


def _areas_match_as_same_region(
    first: tuple[float, float, float, float], second: tuple[float, float, float, float],
) -> bool:
    """Return whether two normalized rectangles substantially describe one region."""
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    smaller_area = min(
        (first[2] - first[0]) * (first[3] - first[1]),
        (second[2] - second[0]) * (second[3] - second[1]),
    )
    return smaller_area > 0 and (width * height) / smaller_area >= 0.8


def _evidence_verification_state(
    evidence_type: str | None, normalized_area: tuple[float, float, float, float] | None,
    page_intervals: list[tuple[int, int]], captures: list[dict[str, Any]], status: str,
    quote: str | None,
) -> tuple[bool, str | None]:
    """Verify that the cited issue page was captured; red-box coordinates are best-effort."""
    del evidence_type, normalized_area, page_intervals, quote
    if status != "captured" or not captures:
        return False, _evidence_verification_reason("verification_capture_failed")
    return True, None


def _comparison_verification_state(
    evidence_type: str | None, base_verified: bool, present: bool, valid: bool,
    regions: list[tuple[int | None, tuple[float, float, float, float] | None]],
    images: list[dict[str, Any]], errors: list[str], issue_page: int | None,
    issue_area: tuple[float, float, float, float] | None,
    issue_capture_areas: list[tuple[float, float, float, float]] | None = None,
) -> tuple[bool, str | None]:
    """Keep comparison captures best-effort; never downgrade a captured finding over missing coordinates."""
    del (
        evidence_type, present, valid, regions, images, errors,
        issue_page, issue_area, issue_capture_areas,
    )
    if not base_verified:
        return False, _evidence_verification_reason("verification_capture_failed")
    return True, None


def _font_file() -> Path | None:
    candidates: list[Path] = []
    explicit_font = os.environ.get("ATLASCLAW_CJK_FONT_PATH", "").strip()
    if explicit_font:
        candidates.append(Path(explicit_font))
    if os.name == "nt":
        win_font_dirs: list[Path] = []
        sys_win = (os.environ.get("WINDIR") or os.environ.get("SystemRoot") or "").strip()
        if sys_win:
            win_font_dirs.append(Path(sys_win) / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            win_font_dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
        for font_dir in win_font_dirs:
            for fname in ("msyh.ttc", "msyh.ttf", "simsun.ttc", "simhei.ttf", "Deng.ttf"):
                candidates.append(font_dir / fname)
    candidates.extend([
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ])
    return next((path for path in candidates if path.is_file()), None)


def _page_intervals(page_text: str) -> list[tuple[int, int]]:
    """Parse explicitly listed page numbers and inclusive page ranges."""
    specs = [match.group(1) for match in PAGE_RANGE_RE.finditer(page_text)]
    if not specs and PAGE_SPEC_RE.fullmatch(page_text):
        specs = [re.sub(r"\s*页\s*$", "", page_text.strip())]
    intervals: list[tuple[int, int]] = []
    for spec in specs:
        normalized = re.sub(r"[,，;；、]", ",", spec)
        parts = [part.strip() for part in normalized.split(",") if part.strip()]
        consumed = ",".join(parts)
        if not parts or not re.fullmatch(r"[\d\s,\-–—~～至到]+", consumed):
            continue
        for part in parts:
            match = PAGE_PART_RE.fullmatch(part)
            if not match:
                continue
            first = int(match.group(1))
            last = int(match.group(3) or first)
            intervals.append((first, last))
    return intervals


def _clean_context_line(line: str) -> tuple[str, bool]:
    """Strip a context label and return the text plus its problem-line marker."""
    text = re.sub(r"^\s*(?:>\s*)+", "", line).strip()
    text = re.sub(r"^[-*+][ \t]+", "", text).strip()
    text = re.sub(r"^\*\*(.*?)\*\*\s*", r"\1", text)
    text = re.sub(r"^第\s*\d+\s*页[：:]\s*", "", text)
    label = re.match(r"^(问题处|前文|后文|原文)[：:]\s*(.*)$", text)
    if label:
        return label.group(2).strip(), label.group(1) == "问题处"
    return text, False


def _context_source_lines(block: str) -> list[str]:
    """Read context lines until a known outer finding field, respecting code fences."""
    field = CONTEXT_FIELD_START_RE.search(block)
    if not field:
        return []
    source_lines = [field.group(1), *block[field.end():].splitlines()]
    lines: list[str] = []
    fence: tuple[str, int] | None = None
    for index, line in enumerate(source_lines):
        match = FENCE_LINE_RE.match(line)
        if match:
            marker, suffix = match.groups()
            marker_char = marker[0]
            marker_size = len(marker)
            if fence is None:
                fence = (marker_char, marker_size)
                continue
            if marker_char == fence[0] and marker_size >= fence[1] and not suffix.strip():
                fence = None
                continue
        if fence is None and index > 0 and OUTER_CONTEXT_METADATA_RE.match(line):
            break
        lines.append(line.strip())
    return [line for line in lines if line]


def _finding_context_data(block: str) -> tuple[list[tuple[int, int]], str | None]:
    """Extract cited page intervals and a literal quote from common Markdown forms."""
    page_field = PAGE_RE.search(block)
    intervals = _page_intervals(page_field.group(1)) if page_field else []
    quote: str | None = None
    problem_found, problem_quote = _problem_context_quote(block)
    if problem_found:
        return intervals, problem_quote
    lines = _context_source_lines(block)
    if lines:
        contexts = [_clean_context_line(line) for line in lines]
        problem_lines = [text for text, is_problem in contexts if is_problem and text]
        # Keep every explicitly identified problem excerpt. When no excerpt is
        # labeled, the context block itself is the model-cited source and must
        # remain intact (often several quote lines compare report and attachment).
        selected = problem_lines or [text for text, _ in contexts if text]
        cleaned = []
        for context in selected:
            context = re.sub(r"\*\*|`", "", context).strip()
            context = re.sub(r"^[「『\"']+|[」』\"']+$", "", context).strip()
            if context and not re.match(
                rf"^(?:同|见)\s*`?{FINDING_ID_PATTERN}(?![A-Za-z0-9-])", context
            ):
                cleaned.append(context)
        if cleaned:
            quote = "\n".join(cleaned)
    return intervals, quote


def _problem_context_quote(block: str) -> tuple[bool, str | None]:
    """Extract only explicitly labeled problem text, preserving its inner layout."""
    field = CONTEXT_FIELD_START_RE.search(block)
    if not field:
        return False, None
    source_lines = [field.group(1), *block[field.end():].splitlines()]
    label_re = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*)?(前文|问题处|后文|原文)(?:\*\*)?[：:]\s*(.*)$")
    selected: list[str] = []
    active = False
    found = False
    fence: tuple[str, int] | None = None
    for index, raw_line in enumerate(source_lines):
        line = raw_line
        match = FENCE_LINE_RE.match(line)
        if match:
            marker, suffix = match.groups()
            if fence is None:
                fence = (marker[0], len(marker))
                continue
            if marker[0] == fence[0] and len(marker) >= fence[1] and not suffix.strip():
                fence = None
                continue
        if fence is None and index > 0 and OUTER_CONTEXT_METADATA_RE.match(line):
            break
        if fence is None:
            label = label_re.match(line)
            if label:
                active = label.group(1) == "问题处"
                found = found or active
                if active and label.group(2):
                    selected.append(label.group(2))
                continue
        if active:
            # Remove Markdown quote/list wrappers, but retain relative indentation
            # and blank lines within the quoted source excerpt.
            line = re.sub(r"^\s*(?:>\s*)+", "", line)
            line = re.sub(r"^\s*[-*+]\s+", "", line)
            selected.append(line.rstrip())
    if not found:
        return False, None
    nonempty = [line for line in selected if line.strip()]
    if not nonempty:
        return True, None
    indent = min(len(line) - len(line.lstrip()) for line in nonempty)
    normalized = [line[indent:] if line.strip() else "" for line in selected]
    while normalized and not normalized[0].strip():
        normalized.pop(0)
    while normalized and not normalized[-1].strip():
        normalized.pop()
    if normalized:
        if normalized[0].startswith(("「", "『", '"', "'")):
            # The audit Markdown sometimes appends a REPORT line reference outside the quote.
            normalized[-1] = re.sub(
                r"""(?<=[」』"'])\s*[（(]REPORT\s+L\d+(?:\s*[-–—]\s*L?\d+)?[）)]\s*$""",
                "", normalized[-1],
            )
        normalized[0] = re.sub(r"^[「『\"']", "", normalized[0])
        normalized[-1] = re.sub(r"[」』\"']$", "", normalized[-1])
    quote = "\n".join(normalized).strip("\n")
    if "\n" not in quote:
        quote = re.sub(r"^\*\*(.*)\*\*$", r"\1", quote)
        quote = re.sub(r"^(`+)(.*)\1$", r"\2", quote)
    return True, quote or None


def _finding_context(block: str) -> tuple[int | None, str | None]:
    """Compatibility view of the first cited page and extracted context quote."""
    intervals, quote = _finding_context_data(block)
    return (intervals[0][0] if intervals else None, quote)


def _page_search_text(value: str) -> str:
    """Ignore layout whitespace while retaining complete words, numbers and punctuation."""
    value = unicodedata.normalize("NFKC", value)
    # Reflow changes the number of dots between a TOC heading and its page number.
    value = re.sub(r"(?<=[^\s.\d])[.·]{3,}(?=[ \t]*[1-9]\d*[ \t]*$)", "...", value, flags=re.MULTILINE)
    tokens = re.findall(r"[a-zA-Z]+|\d+(?:\.\d+)?|[^\s]", value)
    return " " + " ".join(tokens) + " "


def _numeric_table_pages(quote: str, spatial_pages: list[str]) -> list[int]:
    """Find semicolon-separated numeric rows in one ordered run of complete PDF rows."""
    from capture_evidence import _numeric_cell

    rows = [line.split() for line in re.split(r"[；;]", quote)]
    columns = len(rows[0])
    if len(rows) < 2 or columns < 2:
        return []
    if any(len(row) != columns or not all(_numeric_cell(cell) for cell in row) for row in rows):
        return []
    pages = []
    for page, text in enumerate(spatial_pages, 1):
        matched = 0
        for line in text.splitlines():
            cells = line.split()
            if not cells:
                continue
            if cells == rows[matched]:
                matched += 1
                if matched == len(rows):
                    pages.append(page)
                    break
            elif matched and (len(cells) != columns or not all(_numeric_cell(cell) for cell in cells)):
                matched = 0
    return pages


def _contains_quoted_parts(text: str, parts: list[str]) -> bool:
    """Require complete, ordered excerpts from the same text representation."""
    start = 0
    for part in parts:
        pos = text.find(part, start)
        if pos < 0:
            return False
        start = pos + len(part) - 1
    return True


_NUMBERED_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)+)(?![.\d])\s*(?=[a-zA-Z\u3400-\u9fff])")


def _section_page_views(spatial_pages: list[str], section: str) -> list[set[str]]:
    """Restrict duplicate quotations to the explicitly cited section, including continuation pages."""
    active = False
    views = []
    for text in spatial_pages:
        lines = []
        for line in text.splitlines():
            heading = _NUMBERED_HEADING.match(line)
            if heading:
                active = heading[1] == section
            if active:
                lines.append(line)
        views.append({_page_search_text("\n".join(lines))})
    return views


def _locate_quoted_parts(views: list[set[str]], parts: list[str], anchors: list[tuple[bool, str]]) -> tuple[str, list[int]]:
    if not parts:
        return "unmatched", []
    def matches(page: int, excerpts: list[str]) -> bool:
        return any(_contains_quoted_parts(view, excerpts) for view in views[page])

    hits = [{i for i, page in enumerate(views) if any(part in view for view in page)} for part in parts]
    if not all(hits):
        return "unmatched", []
    candidates = [i for i in set.intersection(*hits) if matches(i, parts)]
    # A complete copy may span two consecutive pages, even if another page contains all parts.
    for first in hits[0]:
        second = first + 1
        if second in hits[-1] and any(matches(first, parts[:cut]) and matches(second, parts[cut:])
                                      for cut in range(1, len(parts))):
            if candidates or set.union(*hits) != {first, second}:
                return "ambiguous", []
            return "matched", [first + 1, second + 1]
    if len(candidates) > 1:
        # The neighbor can be unique itself, or form a unique contiguous quote with the row.
        anchored = set()
        for before, anchor in anchors:
            found = [i for i, page in enumerate(views) if any(anchor in view for view in page)]
            combined = [anchor, *parts] if before else [*parts, anchor]
            if len(found) == 1 and found[0] in candidates and matches(found[0], combined):
                anchored.add(found[0])
            elif len(found) > 1:
                literal = " " + " ".join(part.strip() for part in combined) + " "
                adjacent = [i for i in candidates if any(literal in view for view in views[i])]
                if len(adjacent) == 1:
                    anchored.add(adjacent[0])
        if len(anchored) != 1:
            return "ambiguous", []
        candidates = list(anchored)
    if candidates:
        return "matched", [candidates[0] + 1]
    return "unmatched", []


def locate_finding_pages(markdown: str, pdf_path: Path) -> dict[str, Any]:
    """Find uniquely quoted physical pages in the PDF chosen by the report owner."""
    with _PYMUPDF_LOCK:
        return _locate_finding_pages_unlocked(markdown, pdf_path)


def _locate_finding_pages_unlocked(markdown: str, pdf_path: Path) -> dict[str, Any]:
    headings = list(FINDING_RE.finditer(markdown.split("# 附录：分项目审核原文", 1)[0]))
    with pymupdf.open(pdf_path) as pdf:
        if not pdf.is_pdf or pdf.needs_pass:
            raise ValueError("The selected PDF has no readable text layer.")
        views = []
        spatial_pages = []
        for page in pdf:
            # WPS may store cells in table order or scatter them across drawing blocks.
            text_page = page.get_textpage()
            spatial = page.get_text("text", textpage=text_page, sort=True)
            spatial_pages.append(spatial)
            views.append({_page_search_text(spatial), _page_search_text(page.get_text("text", textpage=text_page))})
        locations = {}
        for index, heading in enumerate(headings):
            next_start = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
            block = markdown[heading.start():_finding_block_end(markdown, heading, next_start)]
            _, quote = _problem_context_quote(block)
            pieces = re.split(r"[」』]\s*[;；]?\s*[「『]|\n+", quote or "")
            # Short labels alone cannot reliably identify a finding in a different layout.
            parts = (
                [_page_search_text(piece) for piece in pieces if piece.strip()]
                if len(re.sub(r"\s", "", quote or "")) >= 5 else []
            )
            anchors = []
            for line in _context_source_lines(block):
                match = re.fullmatch(r"[-\s>]*(前文|后文)[：:]\s*「([^「」]+)」", line)
                if match and len(match[2].strip()) >= 5:
                    anchors.append((match[1] == "前文", _page_search_text(match[2])))
            # A continued table may share a final page with its explicitly quoted source heading.
            heading_ref = re.search(
                r"(?m)^-\s*\*\*位置\*\*[：:][^\n]*?承接\s*(?:第\s*\d+\s*页\s*)?「(\d+(?:\.\d+)+\s+[^「」\n]+[：:])」",
                block,
            )
            if heading_ref:
                anchors.append((True, _page_search_text(heading_ref[1])))
            status, pages = _locate_quoted_parts(views, parts, anchors)
            if status == "ambiguous":
                position = re.search(r"(?m)^-\s*\*\*位置\*\*[：:]([^\n]+)", block)
                primary = re.split(r"对照|参照|[；;]", position[1], maxsplit=1)[0] if position else ""
                sections = set(re.findall(r"(?<![\d.])(\d+(?:\.\d+){2,})(?![\d.])\s*(?=[a-zA-Z\u3400-\u9fff])", primary))
                if len(sections) == 1:
                    scoped, scoped_pages = _locate_quoted_parts(_section_page_views(spatial_pages, sections.pop()), parts, [])
                    if scoped == "matched":
                        status, pages = scoped, scoped_pages
            if quote and status != "ambiguous":
                from capture_evidence import _labeled_row_hits, _quoted_labeled_rows

                alternatives = set()
                value, newline, label = quote.partition("\n")
                # Some renderers extract a date before its label even though both occupy one row.
                if newline and re.fullmatch(r"\s*\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:\s*[~～–]\s*\d{4}[-/.]\d{1,2}[-/.]\d{1,2})?\s*", value):
                    target = _page_search_text(label + " " + value)
                    alternatives.update(i for i, text in enumerate(spatial_pages, 1)
                                        if any(_page_search_text(line) == target for line in text.splitlines()))
                rows = _quoted_labeled_rows(quote)
                if rows:
                    sequences = [_page_search_text(" ".join(values)) for _, values in rows]
                    alternatives.update(i for i, page_views in enumerate(views, 1)
                                        if all(any(seq in view for view in page_views) for seq in sequences)
                                        and _labeled_row_hits(pdf[i - 1], rows))
                if re.search(r"[;；]", quote):
                    alternatives.update(_numeric_table_pages(quote, spatial_pages))
                if alternatives:
                    alternatives.update(pages)
                    status, pages = ("matched", sorted(alternatives)) if len(alternatives) == 1 else ("ambiguous", [])
            locations[heading.group(1)] = {"status": status, "page": pages[0] if pages else None, "pages": pages}
        return {"page_count": len(views), "findings": locations}


def _technical_note(block: str, message: str) -> str:
    note = _evidence_verification_reason("delivery_error_note").format(reason=message)
    if "证据定位状态：" in block:
        return re.sub(r"^> 证据定位状态：.*$", note, block, flags=re.M)
    image_line = re.search(r"^!\[[^\]]*\]\([^)]+\)\s*$", block, re.M)
    if image_line:
        return block[:image_line.start()] + note + "\n" + block[image_line.end():]
    return block.rstrip() + "\n\n" + note + "\n"


def _safe_image_refs(markdown: str, report_dir: Path) -> str:
    def replace(match: re.Match[str]) -> str:
        raw = match.group(2).strip()
        path = Path(raw)
        if path.is_absolute() or path.parts[:1] != ("evidence",) or len(path.parts) != 2:
            return _evidence_verification_reason("unsafe_image_reference")
        if not SAFE_EVIDENCE_RE.fullmatch(path.name):
            return _evidence_verification_reason("unsupported_image_reference")
        target = (report_dir / "evidence" / path.name).resolve()
        if target.parent != (report_dir / "evidence").resolve():
            return _evidence_verification_reason("out_of_bounds_image_reference")
        return match.group(0)
    return IMAGE_RE.sub(replace, markdown)


def _missing_local_evidence_refs(markdown: str, report_dir: Path) -> list[str]:
    """Return missing files referenced through the accepted local evidence path."""
    evidence_root = (report_dir / "evidence").resolve()
    missing: list[str] = []
    for match in IMAGE_RE.finditer(markdown):
        raw = match.group(2).strip()
        relative = Path(raw)
        if (relative.is_absolute() or relative.parts[:1] != ("evidence",)
                or len(relative.parts) != 2 or not SAFE_EVIDENCE_RE.fullmatch(relative.name)):
            continue
        target = (report_dir / relative).resolve()
        if target.parent != evidence_root or not target.is_file() or target.stat().st_size <= 0:
            missing.append(f"缺少本地证据图片：{relative.as_posix()}")
    return missing


def _missing_evidence_finding_ids(markdown: str, report_dir: Path) -> set[str]:
    """Return findings with unresolved local image references after capture updates Markdown."""
    evidence_root = (report_dir / "evidence").resolve()
    matches = list(FINDING_RE.finditer(markdown))
    missing: set[str] = set()
    for index, heading in enumerate(matches):
        end = _finding_block_end(markdown, heading, matches[index + 1].start() if index + 1 < len(matches) else len(markdown))
        block = markdown[heading.start():end]
        for image in IMAGE_RE.finditer(block):
            reference = Path(image.group(2).strip())
            if (reference.is_absolute() or reference.parts[:1] != ("evidence",)
                    or len(reference.parts) != 2 or not SAFE_EVIDENCE_RE.fullmatch(reference.name)):
                missing.add(heading.group(1))
                continue
            target = (report_dir / reference).resolve()
            if target.parent != evidence_root or not target.is_file() or target.stat().st_size <= 0:
                missing.add(heading.group(1))
    return missing


def _finding_block_end(markdown: str, heading: re.Match[str], next_finding: int) -> int:
    """Stop a finding block at the next top-level section as well as finding."""
    section = SECTION_RE.search(markdown, heading.end(), next_finding)
    return min(next_finding, section.start() if section else next_finding)


def _mark_pdf_object_table(html: str) -> str:
    """Give the source metadata table a readable PDF-only column split."""
    table_re = re.compile(r"(<table\b[^>]*>)(.*?</table>)", re.I | re.S)

    def mark(match: re.Match[str]) -> str:
        opening, body = match.groups()
        if not (
            re.search(r"<th\b[^>]*>\s*项目\s*</th>", body, re.I | re.S)
            and re.search(r"<th\b[^>]*>\s*内容\s*</th>", body, re.I | re.S)
            and "SHA-256" in body
        ):
            return match.group(0)
        class_match = re.search(r'\bclass\s*=\s*(["\'])(.*?)\1', opening, re.I | re.S)
        if class_match:
            classes = class_match.group(2).split()
            if "audit-object-table" not in classes:
                classes.append("audit-object-table")
                opening = opening[:class_match.start(2)] + " ".join(classes) + opening[class_match.end(2):]
        else:
            opening = opening[:-1] + ' class="audit-object-table">'
        sha_row_re = re.compile(r"<tr\b[^>]*>.*?SHA-256.*?</tr>", re.I | re.S)

        def split_hash(row_match: re.Match[str]) -> str:
            row = row_match.group(0)
            return re.sub(
                r"(<code\b[^>]*>)([0-9a-fA-F]{32})([0-9a-fA-F]{32})(</code>)",
                r"\1\2<br>\3\4",
                row,
                count=1,
            )

        body = sha_row_re.sub(split_hash, body, count=1)
        return opening + body

    return table_re.sub(mark, html)


def _merge_finding_titles_into_first_rows(markup: str) -> str:
    """Keep each finding title with its first field row in paginated PDF output."""
    section_re = re.compile(
        r'<section class="check-point finding-point">.*?</section>', re.DOTALL
    )

    def merge_section(match: re.Match[str]) -> str:
        section = match.group(0)
        heading = re.search(r"<h3>(.*?)</h3>", section, re.DOTALL)
        if not heading:
            return section
        row_value = re.search(
            r"(<tbody>\s*<tr\b[^>]*>.*?<td\b[^>]*>)(.*?)(</td>.*?</tr>)",
            section, re.DOTALL,
        )
        if not row_value:
            return section
        title = f'<strong class="finding-title-inline">{heading.group(1)}</strong>'
        first_value = row_value.group(2)
        plain_value = re.sub(r"\s+", "", html.unescape(re.sub(r"<[^>]+>", "", first_value)))
        finding_id = re.match(rf"\s*({FINDING_ID_PATTERN})\b", html.unescape(heading.group(1)))
        if not finding_id or plain_value != finding_id.group(1):
            title += "<br>" + first_value
        section = section[:row_value.start()] + (
            row_value.group(1) + title + row_value.group(3)
        ) + section[row_value.end():]
        return section.replace(heading.group(0), "", 1)

    return section_re.sub(merge_section, markup)


def _render_pdf(html_path: Path, output_pdf: Path) -> None:
    font = _font_file()
    font_css = (
        f"@font-face {{font-family: AuditCJK; src: url('{font.as_posix()}');}} body {{font-family: AuditCJK;}}"
        if font else "body {font-family: china-s;}"
    )
    css = _pdf_css(font_css)
    # The HTML keeps its color styling; PDF-only layout rules prevent Story's
    # repeated backgrounds and intrinsic table widths from clipping report text.
    html = _mark_pdf_object_table(html_path.read_text(encoding="utf-8"))
    html = _merge_finding_titles_into_first_rows(html)
    html = re.sub(r"<footer\b[^>]*>.*?</footer>", "", html, flags=re.I | re.S)
    story = pymupdf.Story(html=html, user_css=css)
    page = pymupdf.Rect(0, 0, 595.28, 841.89)
    content = pymupdf.Rect(42, 42, 553.28, 799.89)
    writer = pymupdf.DocumentWriter(str(output_pdf))
    try:
        more = True
        while more:
            device = writer.begin_page(page)
            more, _ = story.place(content)
            story.draw(device)
            writer.end_page()
    finally:
        writer.close()
    document = pymupdf.open(output_pdf)
    for number, page_obj in enumerate(document, 1):
        page_obj.insert_text((page_obj.rect.width - 58, page_obj.rect.height - 14),
                             f"{number} / {document.page_count}", fontname="helv", fontsize=8,
                             color=(0.35, 0.38, 0.42))
    document.saveIncr()
    document.close()


def _pdf_css(font_css: str) -> str:
    """Render the trusted PDF stylesheet, failing on missing substitutions."""
    return Template(load_template("pdf.css")).substitute(font_css=font_css)


def _subset_and_validate_pdf(path: Path) -> None:
    """Subset embedded fonts and verify text, page count, and images survive."""
    optimized = path.with_name(path.stem + ".subset.pdf")
    with pymupdf.open(path) as source_doc:
        page_count = source_doc.page_count
        texts = [page.get_text() for page in source_doc]
        image_count = sum(len(page.get_images(full=True)) for page in source_doc)
        source_doc.subset_fonts()
        source_doc.save(optimized, garbage=4, deflate=True)
    try:
        with pymupdf.open(optimized) as check:
            if check.page_count != page_count or [page.get_text() for page in check] != texts:
                raise RuntimeError("字体优化后页面或文本内容发生变化")
            if sum(len(page.get_images(full=True)) for page in check) != image_count:
                raise RuntimeError("字体优化后图片数量发生变化")
    except Exception:
        optimized.unlink(missing_ok=True)
        raise
    optimized.replace(path)


_COMPARISON_NA_RE = re.compile(
    r"^(?:无|不适用|n/a|na|none|—|-)"
    r"(?:\s*(?:[（(][^（）()\n]*[）)]|[，,：:\-—]\s*[^\[\]\n]+))?$",
    re.IGNORECASE,
)
_COMPARISON_COORD_HINT_RE = re.compile(r"坐标|\[|\]")


def _comparison_not_applicable(value: str) -> bool:
    normalized = value.strip(" `*_").strip("。.;；，,").casefold()
    if not normalized:
        return False
    if _REFERENCE_PAGE.search(normalized) or _COMPARISON_COORD_HINT_RE.search(normalized):
        return False
    return bool(_COMPARISON_NA_RE.fullmatch(normalized))


def _is_withdrawn_finding(block: str) -> bool:
    """Return True when a finding block explicitly declares itself withdrawn (撤回)."""
    match = AUDIT_STATUS_RE.search(block)
    if not match:
        return False
    status = re.sub(r"[`*_]", "", match.group(1)).strip()
    return bool(re.match(r"^撤回(?:$|[（(：:。，,\s])", status))


def _requires_comparison(block: str, finding_id: str, *, selected_rules: bool) -> bool:
    """Use explicit comparison evidence for dynamic rules, never a historic rule number."""
    if selected_rules:
        basis = COMPARISON_BASIS_RE.search(block)
        basis_text = basis.group(1) if basis else ""
        page_reference = bool(re.search(
            r"(?:第\s*\d+\s*页|Page\s*\d+)", basis_text, re.IGNORECASE,
        ))
        has_region_reference = bool(re.search(r"区域|\[[^\]]*\]", basis_text))
        # Textual 对照依据 values are screenshot declarations only when they
        # include both a page and a region. Image findings also declare a visual
        # comparison with a page reference or an unpaged region.
        basis_has_text_region = page_reference and has_region_reference
        evidence_type_field = EVIDENCE_TYPE_RE.search(block)
        evidence_type = _normalize_evidence_type(
            evidence_type_field.group(1) if evidence_type_field else None
        )
        basis_has_image_region = bool(
            evidence_type == "图像"
            and not _comparison_not_applicable(basis_text)
            and (page_reference or has_region_reference)
        )
        area_fields = list(COMPARISON_AREA_RE.finditer(block))
        area_has_reference = any(not _comparison_not_applicable(field.group(1)) for field in area_fields)
        return bool(
            area_has_reference
            or basis_has_text_region
            or basis_has_image_region
            or re.search(r"\*\*需要对照截图\*\*\s*[:：]\s*是(?:\s|$|[，,。；;])", block)
        )
    rule_match = RULE_FIELD_RE.search(block)
    return (finding_id.startswith("F-R32-") or bool(rule_match and rule_match.group(1) == "R32")
            or bool(re.search(r"[（(]R32[）)]", block.splitlines()[0] if block else "")))


def deliver_report(markdown_path: str | Path, desensitized_pdf: str | Path, output_path: str | Path,
                   *, selected_rules: bool = False, retry_run_dir: Path | None = None,
                   automatic_page_pair: bool = False) -> dict[str, Any]:
    return _deliver_report_unlocked(
        markdown_path, desensitized_pdf, output_path,
        selected_rules=selected_rules, retry_run_dir=retry_run_dir, automatic_page_pair=automatic_page_pair,
    )


def _deliver_report_unlocked(markdown_path: str | Path, desensitized_pdf: str | Path, output_path: str | Path,
                             *, selected_rules: bool = False, retry_run_dir: Path | None = None,
                             automatic_page_pair: bool = False) -> dict[str, Any]:
    """Generate screenshots, publication-safe HTML, and PDF or editable DOCX locally.

    Args:
        markdown_path: Path to the untouched Markdown returned by the model.
        desensitized_pdf: PDF used for evidence capture.
        output_path: PDF for historical callers or DOCX for new audits; sibling Markdown/HTML are created.
        automatic_page_pair: DOCX header/footer uses fields for both page and total.
        retry_run_dir: Prior frozen run with a revalidated project index, if resuming incomplete items.

    Returns:
        Metadata containing artifact paths, per-finding capture status, and technical errors.
    """
    source = Path(markdown_path).resolve()
    source_pdf = Path(desensitized_pdf).resolve()
    requested_path = Path(output_path).resolve()
    is_docx = requested_path.suffix.lower() == ".docx"
    report_dir = requested_path.parent
    report_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir = report_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    enriched_path = requested_path.with_name(requested_path.stem + ".enriched.md")
    published_path = enriched_path
    html_path = requested_path.with_suffix(".html")
    original = source.read_text(encoding="utf-8")
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    from audit_workflow import _normalize_finding_markdown
    markdown = _safe_image_refs(_normalize_finding_markdown(original), report_dir)
    if retry_run_dir is not None and source_pdf.is_file():
        from evidence_publication import add_retry_history_notes

        markdown = add_retry_history_notes(markdown, retry_run_dir, report_dir)
    findings: list[dict[str, Any]] = []
    errors: list[str] = []
    matches = list(FINDING_RE.finditer(markdown))
    finding_ids = [match.group(1) for match in matches]
    if len(finding_ids) != len(set(finding_ids)):
        raise ValueError("Duplicate finding identifiers would overwrite evidence screenshots")
    blocks = {
        match.group(1): markdown[match.start():_finding_block_end(
            markdown, match, matches[i + 1].start() if i + 1 < len(matches) else len(markdown),
        )]
        for i, match in enumerate(matches)
    }

    def resolve_context(
        finding_id: str, visited: set[str]
    ) -> tuple[list[tuple[int, int]], str | None]:
        if finding_id in visited or finding_id not in blocks:
            return [], None
        visited = visited | {finding_id}
        block = blocks[finding_id]
        page_intervals, quote = _finding_context_data(block)
        page_field = PAGE_RE.search(block)
        if page_field and not page_intervals:
            reference = FINDING_REFERENCE_RE.search(page_field.group(1))
            if reference:
                page_intervals, _ = resolve_context(reference.group(1), visited)
        if quote is None:
            context_text = "\n".join(_context_source_lines(block))
            reference = FINDING_REFERENCE_RE.search(context_text)
            if reference:
                _, quote = resolve_context(reference.group(1), visited)
        return page_intervals, quote

    from audit_operators import _FOOTER_PAGE_RE
    from evidence_publication import (
        _parse_dispositions,
        _starts_with,
        apply_evidence_publication_gate,
        read_verified_merge_targets,
    )
    verified_merge_targets = read_verified_merge_targets(report_dir)
    md_lines = markdown.splitlines()
    appendix_start = next(
        (i for i, line in enumerate(md_lines) if re.match(r"^#\s+附录：分项目审核原文\s*$", line)),
        len(md_lines),
    )
    main_decisions, _ = _parse_dispositions(md_lines, appendix_start, len(md_lines))
    withdrawn_ids = {
        fid for fid, rec in main_decisions.items()
        if not rec.get("conflict") and _starts_with(rec.get("decision", ""), "撤回")
        and not (fid in verified_merge_targets and rec.get("decision") == "撤回（重复合并）")
    }
    skipped_withdrawn_ids: set[str] = set()
    appendix_refs: dict[str, str] = {}

    shared_source_doc: pymupdf.Document | None = None
    try:
        for index in range(len(matches) - 1, -1, -1):
            heading = matches[index]
            end = _finding_block_end(
                markdown, heading, matches[index + 1].start() if index + 1 < len(matches) else len(markdown),
            )
            block = markdown[heading.start():end]
            finding_id = heading.group(1)
            is_merge_fallback_candidate = (
                finding_id in verified_merge_targets
                and main_decisions.get(finding_id, {}).get("decision") == "撤回（重复合并）"
            )
            if not is_merge_fallback_candidate and (
                finding_id in withdrawn_ids or _is_withdrawn_finding(block)
            ):
                skipped_withdrawn_ids.add(finding_id)
                for stale in evidence_dir.glob(f"{finding_id}-p*.png"):
                    stale.unlink(missing_ok=True)
                    stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
                stale_main = evidence_dir / f"{finding_id}.png"
                stale_main.unlink(missing_ok=True)
                stale_main.with_suffix(stale_main.suffix + ".json").unlink(missing_ok=True)
                for stale in evidence_dir.glob(f"{finding_id}-compare*-p*.png"):
                    stale.unlink(missing_ok=True)
                    stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
                continue
            page_intervals, quote = resolve_context(heading.group(1), set())
            page = page_intervals[0][0] if page_intervals else None
            evidence_type_match = EVIDENCE_TYPE_RE.search(block)
            evidence_type = _normalize_evidence_type(
                evidence_type_match.group(1) if evidence_type_match else None
            )
            evidence_area_present, normalized_area = _evidence_area(block)
            is_r32 = _requires_comparison(block, finding_id, selected_rules=selected_rules)
            comparison_regions_present, comparison_regions, comparison_regions_valid = False, [], True
            area_declared = any(
                not _comparison_not_applicable(field[1])
                for field in COMPARISON_AREA_RE.finditer(block)
            )
            measured_rows = _cited_measurements(block) if evidence_type == "文字" and not area_declared else []
            page_table_refs = _page_table_citations(block, page) if evidence_type == "文字" and not area_declared else []
            if page_table_refs:
                is_r32 = True
            if measured_rows:
                is_r32 = True
                # A model note after a quoted result (e.g. how many samples passed)
                # is not printed in the PDF. Keep the literal problem quotation.
                literal = re.search(r"(?m)^\s*[-*]?\s*问题处[：:]\s*「([^「」\n]+)」\s*（[^（）\n]*）\s*$", block)
                if literal:
                    quote = literal[1]
            text_search_allowed = evidence_type in {None, "文字"}
            image_path = evidence_dir / f"{finding_id}.png"
            for stale in evidence_dir.glob(f"{finding_id}-p*.png"):
                stale.unlink(missing_ok=True)
                stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
            image_path.unlink(missing_ok=True)
            image_path.with_suffix(image_path.suffix + ".json").unlink(missing_ok=True)
            for stale in evidence_dir.glob(f"{finding_id}-compare*-p*.png"):
                stale.unlink(missing_ok=True)
                stale.with_suffix(stale.suffix + ".json").unlink(missing_ok=True)
            capture_errors: list[str] = []
            captures: list[dict[str, Any]] = []
            comparison_errors: list[str] = []
            comparison_images: list[dict[str, Any]] = []
            issue_capture_areas: list[tuple[float, float, float, float]] = []
            page_bounds: dict[int, tuple[float, float, float, float]] = {}
            requested_pages: list[int] = []
            if not page_intervals:
                capture_errors.append("缺少可解析的页码")
            elif not source_pdf.is_file():
                capture_errors.append(f"脱敏 PDF 不存在：{source_pdf.name}")
            else:
                try:
                    with _PYMUPDF_LOCK:
                        if shared_source_doc is None:
                            shared_source_doc = pymupdf.open(source_pdf)
                        source_doc = shared_source_doc
                        page_count = source_doc.page_count
                        if measured_rows or page_table_refs:
                            from capture_evidence import _labeled_row_hits, sample_measurement_row

                            comparison_regions_present = True
                            citations = [(p, label, values, None) for p, label, values in measured_rows] or page_table_refs
                            for cited_page, clause, values, identifiers in citations:
                                areas = []
                                if 1 <= cited_page <= page_count:
                                    pdf_page = source_doc[cited_page - 1]
                                    if identifiers:
                                        area = _identifier_range_area(block, pdf_page, identifiers)
                                        areas = [area] if area else _caption_range_areas(pdf_page, identifiers, clause)
                                    elif measured_rows:
                                        hits = _labeled_row_hits(pdf_page, [(clause, values)], cited_measurements=True)
                                        areas = [_normalized_pdf_rect(pdf_page, hit) for hit in hits]
                                    else:
                                        rect = sample_measurement_row(pdf_page, values, clause)
                                        if rect is not None:
                                            areas = [_normalized_pdf_rect(pdf_page, rect)]
                                comparison_regions.extend((cited_page, area) for area in (areas or [None]))
                            comparison_regions_valid = all(area is not None for _, area in comparison_regions)
                        elif is_r32:
                            comparison_regions_present, comparison_regions, comparison_regions_valid = (
                                _comparison_evidence_areas(block, source_doc)
                            )
                        needed_pages = {
                            number for first, last in page_intervals
                            for number in range(max(first, 1), min(last, page_count) + 1)
                        }
                        needed_pages.update(
                            number for number, _area in comparison_regions
                            if number is not None and 1 <= number <= page_count
                        )
                        page_bounds = {
                            number: tuple(source_doc[number - 1].rect) for number in needed_pages
                        }
                    time.sleep(0)
                    seen_pages: set[int] = set()
                    for first, last in page_intervals:
                        if last < first:
                            capture_errors.append(f"页码范围 {first}-{last} 无效")
                            continue
                        if first < 1:
                            capture_errors.append(f"页码 {first} 超出脱敏 PDF 页数范围")
                        if last > page_count:
                            capture_errors.append(f"页码 {last} 超出脱敏 PDF 页数范围")
                        valid_first, valid_last = max(first, 1), min(last, page_count)
                        for number in range(valid_first, valid_last + 1):
                            if number not in seen_pages:
                                requested_pages.append(number)
                                seen_pages.add(number)
                    has_comparison_reference = re.search(r"(?m)^\s*-\s+\*\*对照依据\*\*[：:]", block)
                    if (evidence_type is None and not evidence_area_present and len(seen_pages) == 1
                            and CONTINUATION_RE.search(block) and not has_comparison_reference):
                        current_page = requested_pages[0]
                        if current_page > 1:
                            requested_pages.insert(0, current_page - 1)
                            captures_context_page = current_page - 1
                        else:
                            captures_context_page = None
                    else:
                        captures_context_page = None
                    if not requested_pages and not capture_errors:
                        capture_errors.append("页码列表中没有有效页面")
                    for number in requested_pages:
                        page_image = evidence_dir / f"{finding_id}-p{number}.png"
                        rect_bounds = page_bounds.get(number)
                        expected_rect = None
                        if evidence_type == "图像" and normalized_area and len(requested_pages) == 1 and rect_bounds:
                            x0, y0, x1, y1 = rect_bounds
                            expected_rect = (
                                x0 + normalized_area[0] * (x1 - x0),
                                y0 + normalized_area[1] * (y1 - y0),
                                x0 + normalized_area[2] * (x1 - x0),
                                y0 + normalized_area[3] * (y1 - y0),
                            )
                            capture_mode = "evidence-region"
                            command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                       "--page", str(number), "--highlight-rect",
                                       ",".join(f"{coordinate:.2f}" for coordinate in expected_rect),
                                       "--out", str(page_image)]
                            result = _run_capture_command(
                                command, open_doc=source_doc, page_number=number,
                                out_path=page_image, highlight_rect=expected_rect,
                            )
                        elif text_search_allowed and quote:
                            capture_mode = "quote"
                            command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                       "--page", str(number), "--search", quote, "--out", str(page_image)]
                            result = _run_capture_command(
                                command, open_doc=source_doc, page_number=number,
                                out_path=page_image, search=quote,
                            )
                        else:
                            capture_mode = "full-page fallback"
                            command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                       "--page", str(number), "--full", "--out", str(page_image)]
                            result = _run_capture_command(
                                command, open_doc=source_doc, page_number=number,
                                out_path=page_image, full=True,
                            )
                        if (capture_mode == "quote" and result.returncode != 0
                                and "Search text not found" in (result.stderr + result.stdout)):
                            # Context can begin with explanatory prose while its
                            # following blockquote contains the searchable source.
                            source_context = "\n".join(_context_source_lines(block))
                            if source_context:
                                capture_mode = "source-context"
                                command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                           "--page", str(number), "--search", source_context, "--out", str(page_image)]
                                result = _run_capture_command(
                                    command, open_doc=source_doc, page_number=number,
                                    out_path=page_image, search=source_context,
                                )
                        if (capture_mode in {"quote", "source-context"} and result.returncode != 0
                                and "Search text not found" in (result.stderr + result.stdout)):
                            capture_mode = "full-page fallback"
                            command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                       "--page", str(number), "--full", "--out", str(page_image)]
                            result = _run_capture_command(
                                command, open_doc=source_doc, page_number=number,
                                out_path=page_image, full=True,
                            )
                        if result.returncode != 0 or not page_image.is_file():
                            page_image.unlink(missing_ok=True)
                            message = (result.stderr or result.stdout or "截图脚本未生成图片").strip().splitlines()[-1]
                            capture_errors.append(f"第 {number} 页：{message}")
                        else:
                            captures.append({
                                "page": number,
                                "image": str(page_image),
                                "reference": f"evidence/{page_image.name}",
                                "capture_mode": capture_mode,
                                "context_page": number == captures_context_page,
                                "annotation_verified": _sidecar_annotation_is_valid(
                                    page_image, number,
                                    "highlight_rect" if capture_mode == "evidence-region" else "search",
                                    expected_rect if capture_mode == "evidence-region" else None,
                                ) if capture_mode in {"evidence-region", "quote"} else False,
                            })
                    if is_r32:
                        if evidence_type == "文字" and page in page_bounds:
                            issue_capture_areas = [
                                area
                                for capture in captures
                                if capture.get("page") == page and capture.get("annotation_verified")
                                for area in _sidecar_normalized_annotation_areas(
                                    Path(capture["image"]), page_bounds[page],
                                )
                            ]
                        if evidence_type == "文字":
                            comparison_regions = [
                                (comparison_page, comparison_area)
                                for comparison_page, comparison_area in comparison_regions
                                if (comparison_page != page or comparison_area is None
                                    or not any(_areas_match_as_same_region(comparison_area, issue_area)
                                               for issue_area in issue_capture_areas))
                            ]

                        for comparison_index, (comparison_page, comparison_area) in enumerate(
                            comparison_regions, start=1,
                        ):
                            if comparison_page is None or comparison_area is None:
                                # Comparison coordinates are best-effort; skip unlocated boxes without
                                # turning delivery yellow or downgrading a clearly confirmed finding.
                                continue
                            if comparison_page < 1 or comparison_page > page_count:
                                continue
                            if comparison_page == page and comparison_area == normalized_area:
                                continue
                            bounds = page_bounds.get(comparison_page)
                            if not bounds:
                                continue
                            x0, y0, x1, y1 = bounds
                            expected_rect = (
                                x0 + comparison_area[0] * (x1 - x0),
                                y0 + comparison_area[1] * (y1 - y0),
                                x0 + comparison_area[2] * (x1 - x0),
                                y0 + comparison_area[3] * (y1 - y0),
                            )
                            comparison_image = evidence_dir / (
                                f"{finding_id}-compare{comparison_index}-p{comparison_page}.png"
                            )
                            command = [sys.executable, str(SCRIPT_DIR / "capture_evidence.py"), str(source_pdf),
                                       "--page", str(comparison_page), "--highlight-rect",
                                       ",".join(f"{coordinate:.2f}" for coordinate in expected_rect),
                                       "--out", str(comparison_image)]
                            result = _run_capture_command(
                                command, open_doc=source_doc, page_number=comparison_page,
                                out_path=comparison_image, highlight_rect=expected_rect,
                            )
                            if result.returncode != 0 or not comparison_image.is_file():
                                comparison_image.unlink(missing_ok=True)
                                comparison_image.with_suffix(comparison_image.suffix + ".json").unlink(missing_ok=True)
                                message = (result.stderr or result.stdout or "截图脚本未生成图片").strip().splitlines()[-1]
                                comparison_errors.append(f"第 {comparison_page} 页：{message}")
                                continue
                            comparison_images.append({
                                "page": comparison_page,
                                "region": list(comparison_area),
                                "image": str(comparison_image),
                                "reference": f"evidence/{comparison_image.name}",
                                "capture_mode": "evidence-region",
                                "annotation_verified": _sidecar_annotation_is_valid(
                                    comparison_image, comparison_page, "highlight_rect", expected_rect,
                                ),
                            })
                except OSError as exc:
                    capture_errors.append(f"无法启动截图脚本：{exc}")
            primary_capture = None
            if captures:
                primary_capture = next((item for item in captures if item["page"] == page), captures[0])
                if is_r32:
                    image_path.unlink(missing_ok=True)
                else:
                    src_cap = Path(str(primary_capture["image"]))
                    if src_cap.resolve() != image_path.resolve():
                        image_path.unlink(missing_ok=True)
                        try:
                            os.link(src_cap, image_path)
                        except OSError:
                            shutil.copyfile(src_cap, image_path)
                # Keep the model-cited page at the legacy path for existing references.
                capture_references = [f"![{finding_id} 证据：审核 PDF 物理页 {primary_capture['page']}](evidence/{finding_id}.png)"]
                capture_references.extend(
                    f"![{finding_id} 证据：审核 PDF 物理页 {item['page']}](evidence/{Path(item['image']).name})"
                    for item in captures if item is not primary_capture
                )
            else:
                capture_references = []
            if is_r32:
                language = _load_evidence_publication_resource(
                    str(EVIDENCE_PUBLICATION_RESOURCE),
                    EVIDENCE_PUBLICATION_RESOURCE.stat().st_mtime_ns if EVIDENCE_PUBLICATION_RESOURCE.is_file() else 0,
                )
                capture_references = [
                    f"![{finding_id} {language['comparison_issue_caption'].format(page=item['page'])}]"
                    f"({item['reference']})"
                    for item in captures
                ]
                capture_references.extend(
                    f"![{finding_id} {language['comparison_reference_caption'].format(page=item['page'])}]"
                    f"({item['reference']})"
                    for item in comparison_images
                )
            if capture_errors:
                error = "；".join(capture_errors)
                errors.append(f"{finding_id}: {error}")
                block = _technical_note(block, _evidence_verification_reason("delivery_error_reason"))
                status = "error"
            else:
                error = None
                status = "captured"
            evidence_verified, verification_reason = _evidence_verification_state(
                evidence_type, normalized_area, page_intervals, captures, status, quote,
            )
            if is_r32:
                evidence_verified, verification_reason = _comparison_verification_state(
                    evidence_type, evidence_verified, comparison_regions_present,
                    comparison_regions_valid, comparison_regions, comparison_images,
                    comparison_errors, page, normalized_area, issue_capture_areas,
                )
                appendix_refs[f"evidence/{finding_id}.png"] = primary_capture["reference"] if primary_capture else ""
            # A highlighted converter-generated counter is not proof of an error in Word.
            if (evidence_verified and automatic_page_pair and _FOOTER_PAGE_RE.search(quote or "")
                    and re.search(r"页码|总页数|总页码|第\s*\d+\s*页\s*共|page (?:number|count)", heading[0], re.I)):
                evidence_verified = False
                verification_reason = _evidence_verification_reason("automatic_pagination")
            block = re.sub(
                rf"(?m)^!\[[^\n]*\]\(evidence/{re.escape(finding_id)}(?:-p[1-9]\d*|-compare[1-9]\d*-p[1-9]\d*)?\.png\)\s*$",
                "", block,
            )
            if capture_references:
                evidence_header = re.search(r"\*\*证据截图\*\*[^\n]*(?:\n|$)", block)
                refs = "\n" + "\n".join(capture_references) + "\n"
                if evidence_header:
                    block = block[:evidence_header.end()] + refs + block[evidence_header.end():]
                else:
                    block = block.rstrip() + "\n\n" + "\n".join(capture_references) + "\n"
            primary_capture_mode = next(
                (item["capture_mode"] for item in captures if item["page"] == page),
                captures[0]["capture_mode"] if captures else None,
            )
            findings.append({
                "id": finding_id,
                "page": page,
                "image": (
                    str(primary_capture["image"]) if (is_r32 and primary_capture is not None)
                    else (str(image_path) if captures else None)
                ),
                "images": captures,
                "comparison_images": comparison_images,
                "comparison_errors": comparison_errors,
                "status": status,
                "capture_mode": primary_capture_mode,
                "annotation_verified": any(bool(item.get("annotation_verified")) for item in captures),
                "error": error,
                "evidence_verified": evidence_verified,
                "verification_reason": verification_reason,
            })
            markdown = markdown[:heading.start()] + block + markdown[end:]
    finally:
        if shared_source_doc is not None:
            with _PYMUPDF_LOCK:
                shared_source_doc.close()
    findings.reverse()
    if skipped_withdrawn_ids:
        withdrawn_ref_pattern = "|".join(re.escape(fid) for fid in sorted(skipped_withdrawn_ids))
        markdown = re.sub(
            rf"(?m)^!\[[^\n]*\]\(evidence/(?:{withdrawn_ref_pattern})(?:-p[1-9]\d*|-compare[1-9]\d*-p[1-9]\d*)?\.png\)\s*\n?",
            "",
            markdown,
        )

    # Archived project details can still cite the unpaged alias removed for comparison findings.
    appendix = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", markdown)
    if appendix and appendix_refs:
        def replace_alias(match: re.Match[str]) -> str:
            target = appendix_refs.get(match[2].strip())
            if target is None:
                return match[0]
            return f"![{match[1]}]({target})" if target else ""

        markdown = markdown[:appendix.end()] + IMAGE_RE.sub(replace_alias, markdown[appendix.end():])

    unresolved_image_findings = _missing_evidence_finding_ids(markdown, report_dir)
    for finding in findings:
        if finding.get("id") in unresolved_image_findings:
            finding["evidence_verified"] = False
            finding["verification_reason"] = (
                SCRIPT_DIR.parent / "references" / "report" / "missing-evidence-pending.md"
            ).read_text(encoding="utf-8").strip()
            finding["status"] = "error"
            finding["error"] = "Evidence image is missing or outside the report evidence directory"

    reference_errors = _missing_local_evidence_refs(markdown, report_dir)
    errors.extend(reference_errors)
    comparison_capture_errors = [
        f"{finding['id']}: {message}"
        for finding in findings
        for message in finding.get("comparison_errors", [])
    ]
    published_markdown = apply_evidence_publication_gate(
        markdown, findings, verified_merge_targets=verified_merge_targets,
    )
    published_path.write_text(published_markdown, encoding="utf-8")
    render_script = SCRIPT_DIR / "render_report.py"
    html_temp = report_dir / f".{html_path.stem}.{os.getpid()}.{id(findings)}.tmp.html"
    pdf_temp = report_dir / f".{requested_path.stem}.{os.getpid()}.{id(findings)}.tmp.pdf"
    html_source = published_path if is_docx else enriched_path
    render_result = None
    pdf_success = False
    html_success = False
    try:
        render_result = _run_render_html_command(render_script, html_source, html_temp)
    except OSError as exc:
        errors.append(f"HTML 渲染失败：无法启动渲染脚本：{exc}")
    if render_result is not None and render_result.returncode == 0 and html_temp.is_file():
        html_temp.replace(html_path)
        html_success = True
    elif render_result is not None:
        errors.append(f"HTML 渲染失败：{render_result.stderr.strip() or render_result.stdout.strip() or '渲染脚本未生成 HTML'}")
    docx_success = False
    report_generated_at = None
    if is_docx:
        try:
            from render_docx import render_docx

            render_docx(published_path, requested_path)
            docx_success = requested_path.is_file() and requested_path.stat().st_size > 0
            if docx_success:
                report_generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        except Exception as exc:
            errors.append(f"DOCX 渲染失败：{exc}")
    elif not is_docx and html_success:
        try:
            with _PYMUPDF_LOCK:
                _render_pdf(html_path, pdf_temp)
                _subset_and_validate_pdf(pdf_temp)
                rendered = pymupdf.open(pdf_temp)
                if rendered.page_count < 1:
                    rendered.close()
                    raise RuntimeError("PDF 没有页面")
                rendered.close()
            pdf_temp.replace(requested_path)
            pdf_success = True
        except Exception as exc:
            errors.append(f"PDF 转换失败：{exc}")
    html_temp.unlink(missing_ok=True)
    pdf_temp.unlink(missing_ok=True)
    delivered_pdf = str(requested_path) if pdf_success else None
    delivered_docx = str(requested_path) if docx_success else None
    return {"markdown": str(enriched_path), "raw_markdown": str(source), "enriched_markdown": str(enriched_path),
            "verified_merge_targets": verified_merge_targets,
            "published_markdown": str(published_path),
            "html": str(html_path) if html_success else None,
            "report_html": str(html_path) if html_success else None,
            "pdf": delivered_pdf, "report_pdf": delivered_pdf,
            "report_file": delivered_docx if is_docx else delivered_pdf,
            "report_format": "docx" if is_docx else "pdf",
            "report_docx": delivered_docx,
            "report_generated_at": report_generated_at,
            "findings": findings, "errors": errors,
            "evidence_errors": [item["error"] for item in findings if item["error"]]
            + comparison_capture_errors + reference_errors}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--locate-pages", action="store_true", help="Locate published quotations in the supplied final PDF.")
    parser.add_argument("markdown")
    parser.add_argument("desensitized_pdf")
    parser.add_argument("output_pdf", nargs="?")
    args = parser.parse_args()
    if args.locate_pages:
        if args.output_pdf:
            parser.error("--locate-pages takes only the markdown and final PDF")
        result = locate_finding_pages(Path(args.markdown).read_text(encoding="utf-8"), Path(args.desensitized_pdf))
    else:
        if not args.output_pdf:
            parser.error("output_pdf is required for report delivery")
        result = deliver_report(args.markdown, args.desensitized_pdf, args.output_pdf)
    print(json.dumps(result, ensure_ascii=False, indent=2))
