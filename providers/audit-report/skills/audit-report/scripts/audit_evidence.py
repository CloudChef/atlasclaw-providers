# -*- coding: utf-8 -*-
"""Synchronous, in-memory retrieval over caller-authorized audit evidence."""
from __future__ import annotations

import hashlib
import re
from typing import Any


_PAGE_MARKER = re.compile(r"(?m)^#{2,3} Page (\d+)\s*$")
_EXCEL_POSITION = re.compile(r"^\[([^!]+)!([A-Z]+\d+):([A-Z]+\d+)\]")
_EXCEL_CELL_VALUE = re.compile(r"[A-Z]+\d+=([^|\r\n]+)")
_EXCEL_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[A-Za-z]{2,8}[-/][A-Za-z0-9][A-Za-z0-9./-]{1,28}"
    r"|(?:GB|ISO|IEC|ASTM|DIN|SAE|QC|JB|HG|QB|SY|GJB|EN|JIS|VW|GMW|Q/)[A-Za-z0-9./ -]{2,28})"
    r"(?![A-Za-z0-9])"
)
_PURE_DATE_TOKEN = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$")
_SHORT_EQUIPMENT_CELL = re.compile(r"^[A-Za-z]{1,2}[0-9]{2,3}$")
_PRINTED_STANDARD_CODE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:GB/T|GB/Z|GB|ISO/IEC|ISO|IEC|ASTM|DIN(?:\s+EN)?|SAE|QC/T|Q/[A-Za-z0-9]{2,8}|SMTC|VW|GMW|JASO|JIS)"
    r"\s*[A-Za-z]{0,2}[0-9][A-Za-z0-9./-]*"
    r"(?:\s+[0-9][A-Za-z0-9./-]*){0,3}",
    flags=re.IGNORECASE,
)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize(text: str) -> str:
    return re.sub(r"[\s\-‐‑‒–—]+", " ", text).casefold().strip()


class EvidenceStore:
    """Index supplied report and material text for exact, traceable retrieval.

    Args:
        materials: Already-authorized material records with `content` and optional metadata.
        report_text: Full report text supplied by the caller.
        page_count: Report page count, when known.
    """

    def __init__(self, materials: list[dict[str, Any]], report_text: str, page_count: int):
        self._records: dict[str, dict[str, Any]] = {}
        self._retrieved_lines: dict[str, set[int]] = {}
        self._excel_code_index: dict[str, dict[str, str]] = {}
        supplied_refs = [str(item.get("reference_id") or "") for item in materials]
        if "REPORT" in supplied_refs:
            raise ValueError("REPORT is reserved for report_text")
        if len([ref for ref in supplied_refs if ref]) != len(set(ref for ref in supplied_refs if ref)):
            raise ValueError("duplicate material reference_id values")
        reserved_refs = set(supplied_refs)
        next_id = 1
        for item in materials:
            ref = str(item.get("reference_id") or "")
            if not ref:
                while f"M{next_id:02d}" in reserved_refs or f"M{next_id:02d}" in self._records:
                    next_id += 1
                ref = f"M{next_id:02d}"
                next_id += 1
            if ref in self._records:
                raise ValueError(f"duplicate material reference_id: {ref}")
            self._add_record(ref, item)
        self._add_record("REPORT", {
            "filename": "report", "kind": "report", "source": "report_text",
            "content": str(report_text or ""), "sha256": _digest(str(report_text or "")),
            "page_count": page_count,
        })

    def _add_record(self, ref: str, item: dict[str, Any]) -> None:
        text = str(item.get("content") or "")
        lines = text.splitlines()
        if text and not lines:
            lines = [text]
        pages: dict[int, tuple[int, int]] = {}
        markers = list(_PAGE_MARKER.finditer(text))
        for index, marker in enumerate(markers):
            start = text.count("\n", 0, marker.start()) + 1
            end_offset = markers[index + 1].start() if index + 1 < len(markers) else len(text)
            end = (text.count("\n", 0, end_offset) if index + 1 < len(markers)
                   else len(lines))
            end = max(start, end)
            pages[int(marker.group(1))] = (start, min(end, len(lines)))
        positions = item.get("source_position") or []
        if not isinstance(positions, list):
            positions = []
        line_positions: dict[int, dict[str, Any]] = {}
        for line_no, line in enumerate(lines, 1):
            match = _EXCEL_POSITION.match(line)
            if match:
                row_match = re.search(r"\d+", match.group(2))
                line_positions[line_no] = {
                    "sheet": match.group(1), "cell_range": f"{match.group(2)}:{match.group(3)}",
                    "row": int(row_match.group()) if row_match else None,
                }
                continue
            page = next((number for number, (start, end) in pages.items() if start <= line_no <= end), None)
            if page is not None:
                line_positions[line_no] = {"page": page}
        excel_contexts: list[dict[str, Any]] = []
        excel_structure_sheets: set[str] = set()
        for position in positions:
            if not isinstance(position, dict):
                continue
            sheet = position.get("sheet")
            if isinstance(sheet, str) and position.get("excel_structure_present"):
                excel_structure_sheets.add(sheet)
            context = position.get("excel_context")
            if isinstance(context, dict) and isinstance(sheet, str):
                excel_structure_sheets.add(sheet)
                excel_contexts.append({"sheet": sheet, **context})
            line_start, line_end = position.get("line_start"), position.get("line_end")
            if (isinstance(sheet, str) and type(position.get("row")) is int
                    and type(line_start) is int and type(line_end) is int):
                row_position = {k: v for k, v in position.items()
                                if k not in {"line_start", "line_end", "excel_context",
                                             "excel_structure_present"}}
                canonical_position = {**line_positions.get(line_start, {}), **row_position}
                for line_no in range(line_start, line_end + 1):
                    line_positions[line_no] = canonical_position.copy()
            elif type(position.get("line")) is int:
                line_positions.setdefault(position["line"],
                                          {k: v for k, v in position.items() if k != "line"})
        excel_rows: dict[tuple[str, int], list[int]] = {}
        for line_no, position in line_positions.items():
            if isinstance(position.get("sheet"), str) and type(position.get("row")) is int:
                excel_rows.setdefault((position["sheet"], position["row"]), []).append(line_no)
        self._records[ref] = {
            "reference_id": ref, "filename": item.get("filename") or ref,
            "kind": item.get("kind") or "unknown", "source": item.get("source"),
            **{key: item[key] for key in (
                "standard_id", "source_document_id", "document_id",
            ) if item.get(key) is not None},
            "text": text,
            "sha256": item.get("sha256") or item.get("expected_sha256") or "",
            "content_sha256": _digest(text), "line_count": len(lines),
            "source_position": positions, "line_positions": line_positions,
            "excel_rows": excel_rows, "excel_contexts": excel_contexts,
            "excel_structure_sheets": excel_structure_sheets,
            "pages": pages, "page_count": item.get("page_count") or len(pages),
            "read_error": item.get("read_error"), "lines": lines,
        }
        self._retrieved_lines[ref] = set()

    def source_text(self, reference_id: str) -> str:
        """Return the original supplied text for a known source.

        Raises:
            KeyError: The reference is not in this authorized store.
        """
        record = self._records.get(reference_id)
        if record is None:
            raise KeyError(f"unknown evidence reference: {reference_id}")
        return record["text"]

    def source_ranges(self, reference_id: str, pages: list[int] | None = None) -> list[dict[str, Any]]:
        """Return valid physical source line spans, optionally for requested pages.

        Args:
            reference_id: Authorized source identifier.
            pages: Physical page numbers to map to line spans, or None for the full source.

        Returns:
            Span metadata containing physical line bounds, content hash and source positions.

        Raises:
            KeyError: The reference is unknown.
            ValueError: A requested page has no physical span.
        """
        record = self._records.get(reference_id)
        if record is None:
            raise KeyError(f"unknown evidence reference: {reference_id}")
        if pages is None:
            return [self.validate_range(reference_id, 1, record["line_count"])] if record["line_count"] else []
        result = []
        for page in pages:
            bounds = record["pages"].get(page)
            if bounds is None:
                raise ValueError(f"page {page} is unavailable for {reference_id}")
            result.append(self.validate_range(reference_id, *bounds) | {"page": page})
        return result

    def validate_range(self, reference_id: str, start: int, end: int) -> dict[str, Any]:
        """Validate and describe an inclusive physical line range without retrieving it.

        Raises:
            KeyError: The reference is unknown.
            ValueError: The range is invalid or outside the source.
        """
        record = self._records.get(reference_id)
        if record is None:
            raise KeyError(f"unknown evidence reference: {reference_id}")
        if type(start) is not int or type(end) is not int or start < 1 or end < start or end > record["line_count"]:
            raise ValueError(f"invalid line range {start}-{end} for {reference_id}")
        body = "\n".join(record["lines"][start - 1:end])
        return {
            "reference_id": reference_id,
            "line_start": start,
            "line_end": end,
            "content_sha256": record["content_sha256"],
            "range_sha256": _digest(body),
            "source_position": self._location(record, start, end).get("source_position", []),
        }

    def catalog(self) -> list[dict[str, Any]]:
        """Return source metadata without evidence bodies."""
        result = []
        for record in self._records.values():
            sheets: dict[str, dict[str, Any]] = {}
            for line_no, position in sorted(record["line_positions"].items()):
                sheet = position.get("sheet")
                if not sheet:
                    continue
                current = sheets.setdefault(sheet, {"row_start": position.get("row"),
                                                       "row_end": position.get("row"),
                                                       "first_row": None})
                row = position.get("row")
                if row is not None:
                    if row < current["row_start"]:
                        current["row_start"] = row
                        first_lines = record["excel_rows"].get((sheet, row), [line_no])
                        current["first_row"] = record["lines"][min(first_lines) - 1]
                    current["row_start"] = min(current["row_start"], row)
                    current["row_end"] = max(current["row_end"], row)
                    if row == current["row_start"] and current["first_row"] is None:
                        current["first_row"] = record["lines"][line_no - 1]
            page_numbers = sorted(record["pages"])
            anchors = [position for position in record["source_position"]
                       if isinstance(position, dict)
                       and not any(key in position for key in ("line", "page", "row", "sheet"))]
            source_summary: dict[str, Any] = {"line_start": 1 if record["line_count"] else None,
                                              "line_end": record["line_count"] or None}
            if sheets:
                source_summary["sheets"] = [dict(name=name, **details)
                                             for name, details in sheets.items()]
                for entry in source_summary["sheets"]:
                    entry["first_nonempty_row"] = entry.pop("row_start")
                    entry["last_nonempty_row"] = entry.pop("row_end")
                    entry["first_nonempty_row_text"] = entry.pop("first_row")
                    entry["first_nonempty_line"] = next(
                        line_no for line_no, pos in record["line_positions"].items()
                        if pos.get("sheet") == entry["name"]
                    )
                    contexts = [context for context in record["excel_contexts"]
                                if context["sheet"] == entry["name"]]
                    if contexts:
                        entry["contexts"] = [
                            {key: value for key, value in context.items() if key != "sheet"}
                            for context in contexts
                        ]
            if record["excel_structure_sheets"]:
                source_summary["excel_structure_sheets"] = sorted(record["excel_structure_sheets"])
            if page_numbers:
                source_summary["pages"] = {"page_start": page_numbers[0], "page_end": page_numbers[-1]}
            if anchors:
                source_summary["anchors"] = anchors
            result.append({key: record.get(key) for key in (
                "reference_id", "filename", "kind", "source", "sha256", "content_sha256",
                "standard_id", "source_document_id", "document_id",
                "line_count", "page_count", "read_error",
            )})
            result[-1]["source_position"] = source_summary
        return result

    def resolve(self, request: dict[str, Any], *, max_search_chars: int | None = None) -> dict[str, Any]:
        """Resolve one search or read. An over-budget search exposes no source lines."""
        ref = str(request.get("reference_id") or "")
        operation = str(request.get("operation") or "")
        base = {"reference_id": ref, "operation": operation, "content": "", "locations": [],
                "content_sha256": _digest(""), "status": "error"}
        record = self._records.get(ref)
        if record is None:
            base["error"] = "unknown_reference"
            return base
        base["content_sha256"] = record["content_sha256"]
        if record["read_error"]:
            base["error"] = str(record["read_error"])
            base["status"] = "unreadable"
            return base
        if operation == "search":
            terms = request.get("terms")
            if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
                base["error"] = "terms_must_be_string_list"
                return base
            needles = [_normalize(term) for term in terms if _normalize(term)]
            if not needles:
                base["error"] = "empty_query"
                return base
            matched = [i for i, line in enumerate(map(_normalize, record["lines"]), 1)
                       if any(needle in line for needle in needles)]
            selected_set = {j for i in matched
                            for j in range(max(1, i - 1), min(len(record["lines"]), i + 1) + 1)}
            first_sheet_rows: dict[str, tuple[int, int]] = {}
            for line_no, position in record["line_positions"].items():
                if position.get("sheet") and position.get("row") is not None:
                    sheet = position["sheet"]
                    current = first_sheet_rows.get(sheet)
                    if current is None or position["row"] < current[0]:
                        first_sheet_rows[sheet] = (position["row"], line_no)
            matched_excel_rows: set[tuple[str, int]] = set()
            for i in matched:
                position = record["line_positions"].get(i, {})
                if isinstance(position.get("sheet"), str) and type(position.get("row")) is int:
                    matched_excel_rows.add((position["sheet"], position["row"]))
                    selected_set.update(record["excel_rows"].get((position["sheet"], position["row"]), [i]))
            used_contexts: dict[tuple[str, int, int], dict[str, Any]] = {}
            unavailable_sheets: set[str] = set()
            for sheet, row in sorted(matched_excel_rows):
                contexts = self._contexts_for_row(record, sheet, row)
                if contexts:
                    for context in contexts:
                        start, end = context["line_start"], context["line_end"]
                        selected_set.update(range(start, end + 1))
                        key = (sheet, start, end)
                        current = used_contexts.setdefault(key, {
                            "sheet": sheet, "line_start": start, "line_end": end,
                            "row_start": context["row_start"], "row_end": context["row_end"],
                            "sources": [],
                        })
                        source = context["source"]
                        if source not in current["sources"]:
                            current["sources"].append(source)
                elif sheet in record["excel_structure_sheets"]:
                    unavailable_sheets.add(sheet)
                elif sheet in first_sheet_rows:
                    selected_set.add(first_sheet_rows[sheet][1])
            selected = sorted(selected_set)
            content = "\n".join(self._render_line(record, i) for i in selected)
            if max_search_chars is not None and len(content) > max_search_chars:
                base["error"] = "search_budget_exceeded"
                return base
            self._retrieved_lines[ref].update(selected)
            base["content"] = content
            base["locations"] = [self._location(record, group[0], group[-1])
                                  for group in self._line_groups(selected)]
            matched_locations = []
            seen_rows: set[tuple[str, int]] = set()
            for i in matched:
                position = record["line_positions"].get(i, {})
                if isinstance(position.get("sheet"), str) and type(position.get("row")) is int:
                    key = (position["sheet"], position["row"])
                    if key in seen_rows:
                        continue
                    seen_rows.add(key)
                    row_lines = record["excel_rows"].get(key, [i])
                    matched_locations.append(self._location(record, min(row_lines), max(row_lines)))
                else:
                    matched_locations.append(self._location(record, i, i))
            base["matched_locations"] = matched_locations
            if used_contexts:
                base["context_status"] = "partial" if unavailable_sheets else "provided"
                base["contexts"] = list(used_contexts.values())
                if unavailable_sheets:
                    base["context_unavailable_sheets"] = sorted(unavailable_sheets)
            elif unavailable_sheets:
                base["context_status"] = "unavailable"
                base["context_unavailable_sheets"] = sorted(unavailable_sheets)
            base["status"] = "ok" if matched else "no_match"
            if not matched:
                base["error"] = "no_matches"
            return base
        if operation == "read":
            start = request.get("line_start")
            end = request.get("line_end")
            page_start, page_end = request.get("page_start"), request.get("page_end")
            if page_start is not None or page_end is not None:
                if not record["pages"]:
                    base["error"] = "pages_unavailable"
                    return base
                if ((page_start is not None and type(page_start) is not int)
                        or (page_end is not None and type(page_end) is not int)):
                    base["error"] = "range_parameters_must_be_integers"
                    return base
                first = page_start if page_start is not None else min(record["pages"])
                last = page_end if page_end is not None else max(record["pages"])
                if first > last or any(page not in record["pages"] for page in range(first, last + 1)):
                    base["error"] = "page_range_unavailable"
                    return base
                bounds = [record["pages"][page] for page in range(first, last + 1)]
                start, end = min(pair[0] for pair in bounds), max(pair[1] for pair in bounds)
            else:
                if ((start is not None and type(start) is not int)
                        or (end is not None and type(end) is not int)):
                    base["error"] = "range_parameters_must_be_integers"
                    return base
                start = start if start is not None else 1
                end = end if end is not None else len(record["lines"])
            if start < 1 or end < start or end > len(record["lines"]):
                base["error"] = "line_range_unavailable"
                return base
            self._retrieved_lines[ref].update(range(start, end + 1))
            base["content"] = "\n".join(self._render_line(record, i) for i in range(start, end + 1))
            base["locations"] = [self._location(record, start, end)]
            base["status"] = "ok"
            return base
        base["error"] = "unsupported_operation"
        return base

    @staticmethod
    def _contexts_for_row(record: dict[str, Any], sheet: str, row: int) -> list[dict[str, Any]]:
        """Select structural Excel context for a matching source row."""
        sheet_contexts = [context for context in record["excel_contexts"]
                          if context["sheet"] == sheet]
        precise = [context for context in sheet_contexts
                   if context["source"] in {"table_header", "auto_filter"}
                   and context["region_row_start"] <= row <= context["region_row_end"]]
        if precise:
            selected = precise
        else:
            selected = [context for context in sheet_contexts
                        if context["source"] == "print_title_rows"
                        and context["region_row_start"] <= row <= context["region_row_end"]]
        return [context for context in selected
                if type(context.get("line_start")) is int and type(context.get("line_end")) is int]

    @staticmethod
    def _render_line(record: dict[str, Any], line_no: int) -> str:
        line = record["lines"][line_no - 1]
        position = record["line_positions"].get(line_no)
        if position and position.get("sheet") and not _EXCEL_POSITION.match(line):
            sheet = position["sheet"]
            return f"[{sheet}] [line {line_no}] {line}"
        if _EXCEL_POSITION.match(line):
            return f"[line {line_no}] {line}"
        return f"[line {line_no}] {line}"

    @staticmethod
    def _line_groups(lines: list[int]) -> list[list[int]]:
        groups: list[list[int]] = []
        for line in lines:
            if not groups or line != groups[-1][-1] + 1:
                groups.append([line])
            else:
                groups[-1].append(line)
        return groups

    @staticmethod
    def _location(record: dict[str, Any], start: int, end: int) -> dict[str, Any]:
        location: dict[str, Any] = {"line_start": start, "line_end": end}
        positions = []
        seen_excel_rows: set[tuple[str, int]] = set()
        for number in range(start, end + 1):
            position = record["line_positions"].get(number)
            if position is None:
                continue
            sheet, row = position.get("sheet"), position.get("row")
            if isinstance(sheet, str) and type(row) is int:
                key = (sheet, row)
                if key in seen_excel_rows:
                    continue
                seen_excel_rows.add(key)
            positions.append(position)
        source_anchors = [position for position in record["source_position"]
                          if isinstance(position, dict)
                          and not any(key in position for key in ("line", "page", "row", "sheet"))]
        if not positions and source_anchors:
            positions = source_anchors
        if positions:
            sheets = list(dict.fromkeys(p["sheet"] for p in positions if p.get("sheet")))
            pages = list(dict.fromkeys(p["page"] for p in positions if p.get("page")))
            location["source_position"] = positions
            if sheets:
                location["sheet"] = sheets[0] if len(sheets) == 1 else sheets
            if pages:
                location["pages"] = pages
        return location

    def _get_excel_code_index(self, ref: str) -> dict[str, str]:
        """Lazily index exact identifier codes from structured Excel cells for one material."""
        cached = self._excel_code_index.get(ref)
        if cached is not None:
            return cached
        record = self._records.get(ref)
        if not record or record.get("read_error") or not record.get("excel_rows"):
            self._excel_code_index[ref] = {}
            return {}
        code_map: dict[str, str] = {}
        row_hits: dict[str, int] = {}
        is_ledger = record.get("kind") == "ledger"
        for line in record["lines"]:
            if not _EXCEL_POSITION.match(line):
                continue
            seen_in_line: set[str] = set()
            for cell_match in _EXCEL_CELL_VALUE.finditer(line):
                cell_val = cell_match.group(1).strip()
                if not cell_val:
                    continue
                if _SHORT_EQUIPMENT_CELL.fullmatch(cell_val):
                    norm_short = _normalize(cell_val)
                    if 3 <= len(norm_short) < 5:
                        if norm_short not in code_map:
                            code_map[norm_short] = cell_val
                        seen_in_line.add(norm_short)
                    continue
                if len(cell_val) < 5:
                    continue
                for token_match in _EXCEL_IDENTIFIER.finditer(cell_val):
                    raw_token = token_match.group(0).strip(" .-/")
                    if len(raw_token) < 5 or _PURE_DATE_TOKEN.match(raw_token):
                        continue
                    if not (any(ch.isalpha() for ch in raw_token) and any(ch.isdigit() for ch in raw_token)):
                        continue
                    norm = _normalize(raw_token)
                    if len(norm) >= 5:
                        if norm not in code_map:
                            code_map[norm] = raw_token
                        seen_in_line.add(norm)
            if is_ledger:
                for norm in seen_in_line:
                    row_hits[norm] = row_hits.get(norm, 0) + 1
        if is_ledger and row_hits:
            # Exclude generic chamber/instrument model prefixes shared across >5 rows so prefetch
            # targets specific asset IDs without flooding prompts with unrelated equipment rows.
            code_map = {norm: raw for norm, raw in code_map.items() if row_hits.get(norm, 0) <= 5}
        self._excel_code_index[ref] = code_map
        return code_map

    def prefetch_excel_matches(
        self,
        text: str,
        reference_ids: list[str] | None = None,
        *,
        max_terms_per_source: int = 24,
        max_result_chars: int = 16000,
    ) -> list[dict[str, Any]]:
        """Deterministically resolve exact Excel standard/ledger codes appearing in `text`.

        Performs pure literal identifier matching against already-authorized Excel rows
        without making any audit judgment, so project review can avoid an initial
        search-only LLM roundtrip for codes explicitly printed on its pages.
        """
        raw_text = str(text or "")
        norm_text = _normalize(raw_text)
        if not norm_text or max_terms_per_source < 1 or max_result_chars < 1:
            return []
        compact_text = re.sub(r"\s+", "", norm_text)
        refs = (
            list(reference_ids)
            if reference_ids is not None
            else [
                ref for ref, rec in self._records.items()
                if ref != "REPORT" and rec.get("kind") in {"standard", "ledger"}
            ]
        )
        prefetched: list[dict[str, Any]] = []
        for ref in refs:
            code_map = self._get_excel_code_index(ref)
            if not code_map:
                continue
            # Match longer identifiers first and deduplicate substrings so specific
            # edition codes take priority over shorter prefixes. Also match
            # whitespace-insensitive standard/equipment codes (len >= 6) so minor
            # spacing typos like "Q/JLY J7110335D" still prefetch "Q/JLYJ7110335D",
            # and standalone short asset IDs (3-4 chars, e.g. "S41") on token boundaries.
            matched_terms: list[str] = []
            matched_norms: list[str] = []
            for norm_code, raw_code in sorted(code_map.items(), key=lambda pair: len(pair[0]), reverse=True):
                compact_code = re.sub(r"\s+", "", norm_code)
                if len(norm_code) < 5:
                    if not re.search(
                        rf"(?<![A-Za-z0-9_/-]){re.escape(raw_code)}(?![A-Za-z0-9_/-])",
                        raw_text,
                        flags=re.IGNORECASE,
                    ):
                        continue
                    if norm_code in matched_norms:
                        continue
                else:
                    if norm_code not in norm_text and not (len(compact_code) >= 6 and compact_code in compact_text):
                        continue
                    if any(
                        len(existing) >= 5 and (norm_code in existing or compact_code in re.sub(r"\s+", "", existing))
                        for existing in matched_norms
                    ):
                        continue
                matched_norms.append(norm_code)
                matched_terms.append(raw_code)
                if len(matched_terms) >= max_terms_per_source:
                    break

            unmatched_terms: list[str] = []
            if self._records.get(ref, {}).get("kind") == "standard":
                seen_unmatched: set[str] = set()
                for m in _PRINTED_STANDARD_CODE.finditer(raw_text):
                    cand = m.group(0).strip(" .-/")
                    cand_norm = _normalize(cand)
                    if len(cand_norm) < 6:
                        continue
                    cand_compact = re.sub(r"\s+", "", cand_norm)
                    if any(
                        len(ex) >= 5 and (
                            ex in cand_norm
                            or cand_norm in ex
                            or re.sub(r"\s+", "", ex) in cand_compact
                            or cand_compact in re.sub(r"\s+", "", ex)
                        )
                        for ex in matched_norms
                    ):
                        continue
                    base_cand = re.sub(r"[-\s](?:19|20)\d{2}[A-Za-z]?$", "", cand).strip(" .-/")
                    base_norm = _normalize(base_cand)
                    base_compact = re.sub(r"\s+", "", base_norm)
                    # Check whether a different edition of the same base standard exists in code_map
                    edition_hits = [
                        raw_c
                        for norm_c, raw_c in code_map.items()
                        if len(base_compact) >= 6 and (
                            base_norm in norm_c or base_compact in re.sub(r"\s+", "", norm_c)
                        )
                    ]
                    if edition_hits:
                        for hit in edition_hits:
                            hit_norm = _normalize(hit)
                            if hit_norm not in matched_norms and len(matched_terms) < max_terms_per_source:
                                matched_norms.append(hit_norm)
                                matched_terms.append(hit)
                        continue
                    for term_variant in (cand, base_cand if len(base_norm) >= 6 else ""):
                        tv_norm = _normalize(term_variant)
                        if term_variant and tv_norm not in seen_unmatched and len(unmatched_terms) < 8:
                            seen_unmatched.add(tv_norm)
                            unmatched_terms.append(term_variant)

            if matched_terms:
                req = {"reference_id": ref, "operation": "search", "terms": matched_terms}
                response = self.resolve(req, max_search_chars=max_result_chars)
                if response.get("error") == "search_budget_exceeded":
                    # Common model codes can fill the budget before individual asset IDs.
                    # Drop broad terms as a whole so every returned query still has complete results.
                    source = _normalize(self._records[ref]["text"])
                    broadest_first = sorted(matched_terms, key=lambda term: (-source.count(_normalize(term)), len(term)))
                    for term in broadest_first:
                        matched_terms.remove(term)
                        if not matched_terms:
                            break
                        response = self.resolve(req, max_search_chars=max_result_chars)
                        if response.get("error") != "search_budget_exceeded":
                            break
                if response.get("status") == "ok":
                    prefetched.append({**response, "request": req})

            if unmatched_terms:
                unmatched_req = {"reference_id": ref, "operation": "search", "terms": unmatched_terms}
                unmatched_resp = self.resolve(unmatched_req, max_search_chars=max_result_chars)
                if unmatched_resp.get("status") in {"no_match", "ok"}:
                    prefetched.append({**unmatched_resp, "request": unmatched_req})
        return prefetched

    def prefetch_supplement_matches(
        self,
        project_name: str,
        reference_ids: list[str] | None = None,
        *,
        max_result_chars: int = 8000,
    ) -> list[dict[str, Any]]:
        """Prefetch targeted project-title clauses from supplement PDFs/DOCXs (e.g. customer technical specs).

        Avoids a dedicated Round-0 LLM search roundtrip on customer technical specification supplements
        without flooding the prompt with unrelated chapters.
        """
        refs = (
            list(reference_ids)
            if reference_ids is not None
            else [
                ref for ref, rec in self._records.items()
                if ref != "REPORT" and rec.get("kind") == "supplement"
            ]
        )
        if not refs or max_result_chars < 1:
            return []

        cleaned_title = re.sub(r"^\s*\d+(?:\.\d+)*\s*[-.、:：)\s]*", "", str(project_name or "")).strip()
        cleaned_title = re.sub(r"[（(][^）)]*[）)]", " ", cleaned_title).strip()
        primary_terms: list[str] = []
        seen_norms: set[str] = set()
        for raw_part in re.split(r"[\/、，,&及和+]+", cleaned_title):
            part = raw_part.strip()
            pnorm = _normalize(part)
            if len(pnorm) >= 2 and pnorm not in seen_norms:
                seen_norms.add(pnorm)
                primary_terms.append(part)

        stem_terms: list[str] = []
        for term in primary_terms:
            candidates = [
                re.sub(r"^(?:耐|抗)", "", term).strip(),
                re.sub(r"(?:试验|测试|检测|性能|测定)$", "", term).strip(),
            ]
            stripped_both = re.sub(r"(?:试验|测试|检测|性能|测定)$", "", candidates[0]).strip()
            if stripped_both:
                candidates.append(stripped_both)
            if len(candidates[0]) >= 5 and re.match(r"^(?:短周期|长周期|高低温|交变)", candidates[0]):
                tail = re.sub(r"^(?:短周期|长周期|高低温|交变)", "", candidates[0]).strip()
                if len(tail) >= 2:
                    candidates.append(tail)
            for cand in candidates:
                cnorm = _normalize(cand)
                if len(cnorm) >= 2 and cnorm not in seen_norms:
                    seen_norms.add(cnorm)
                    stem_terms.append(cand)

        prefetched: list[dict[str, Any]] = []
        for ref in refs:
            rec = self._records.get(ref)
            if not rec or rec.get("read_error"):
                continue
            if rec["line_count"] <= 120 and len(rec["text"]) <= 4500:
                req = {"reference_id": ref, "operation": "read", "line_start": 1, "line_end": max(1, rec["line_count"])}
                resp = self.resolve(req)
                if resp.get("status") == "ok":
                    prefetched.append({**resp, "request": req})
                continue
            if not primary_terms:
                continue
            req = {"reference_id": ref, "operation": "search", "terms": primary_terms[:6]}
            resp = self.resolve(req, max_search_chars=max_result_chars)
            if resp.get("status") == "ok" and resp.get("content"):
                prefetched.append({**resp, "request": req})
                continue
            if stem_terms:
                stem_req = {"reference_id": ref, "operation": "search", "terms": stem_terms[:6]}
                stem_resp = self.resolve(stem_req, max_search_chars=max_result_chars)
                if stem_resp.get("status") in {"ok", "no_match"}:
                    prefetched.append({**stem_resp, "request": stem_req})
                    continue
            if resp.get("status") == "no_match":
                prefetched.append({**resp, "request": req})
        return prefetched

    def prefetch_attachment_part_rows(self, report_frontmatter: str) -> list[dict[str, Any]]:
        """Expose applicant rows containing an exact part number printed on the report cover."""
        parts = {_normalize(value) for value in re.findall(
            r"(?:零件(?:号|编号)|part\s*(?:no\.?|number))[\s|:：]*([A-Za-z0-9][A-Za-z0-9/_-]{5,31})",
            report_frontmatter, flags=re.IGNORECASE,
        ) if any(ch.isdigit() for ch in value)}
        if not parts:
            return []
        responses = []
        for ref, record in self._records.items():
            if record.get("source") != "report_attachment" or record["read_error"]:
                continue
            for lines in record["excel_rows"].values():
                if not any(_normalize(match.group(1).strip()) in parts
                           for line_no in lines for match in _EXCEL_CELL_VALUE.finditer(record["lines"][line_no - 1])):
                    continue
                req = {"reference_id": ref, "operation": "read", "line_start": min(lines), "line_end": max(lines)}
                response = self.resolve(req)
                if response.get("status") == "ok":
                    responses.append({**response, "request": req})
        return responses

    def snapshot(self) -> dict[str, Any]:
        """Describe retrieved and still-unretrieved lines/pages without implying review."""
        sources = []
        for ref, record in self._records.items():
            retrieved_lines = sorted(self._retrieved_lines[ref])
            unread_lines = sorted(set(range(1, record["line_count"] + 1)) - self._retrieved_lines[ref])
            retrieved_pages = sorted(page for page, (start, end) in record["pages"].items()
                                     if any(line in self._retrieved_lines[ref]
                                            for line in range(start, end + 1)))
            unread_pages = sorted(set(record["pages"]) - set(retrieved_pages))
            partial_pages = [page for page in retrieved_pages
                             if not all(line in self._retrieved_lines[ref]
                                        for line in range(record["pages"][page][0],
                                                          record["pages"][page][1] + 1))]
            sources.append({
                "reference_id": ref, "retrieved_lines": retrieved_lines,
                "unread_lines": unread_lines, "retrieved_pages": retrieved_pages,
                "unread_pages": unread_pages, "partially_retrieved_pages": partial_pages,
                "read_error": record["read_error"],
            })
        return {"sources": sources}
