# -*- coding: utf-8 -*-
"""Apply the evidence-annotation gate to the publishable audit Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from rule_tables import clean_cell, find_rule_tables


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RESOURCE = SCRIPT_DIR.parent / "references" / "report" / "evidence-publication.json"
# Finding IDs may touch Chinese prose directly (e.g. ``F-R17-0001按R17``).
# Boundaries are therefore ASCII identifier boundaries, not ``\b`` (whose
# Unicode semantics reject a valid ID next to Chinese word characters).
FINDING_ID_RE = re.compile(r"(?<![A-Za-z0-9-])F-[A-Za-z0-9-]+(?![A-Za-z0-9-])")
DETAIL_HEADING_RE = re.compile(r"(?m)^(###\s+)(F-[A-Za-z0-9-]+)(?:\s+\[([ABC])\])?(\s+[^\n]*)$")


def _resource(path: str | Path | None) -> dict[str, str]:
    resource_path = Path(path) if path is not None else DEFAULT_RESOURCE
    data = json.loads(resource_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(key, str) and isinstance(value, str)
                                             for key, value in data.items()):
        raise ValueError("Evidence publication resource must be a string-to-string JSON object")
    return data


_STALE_SCREENSHOT_CLAIMS = (
    re.compile(r"本次(?:全局)?汇总未随附(?:可引用的)?截图(?:文件)?"),
    re.compile(r"未随本阶段提供图像截图"),
    re.compile(r"不能编造(?:图片)?路径(?:或坐标)?"),
    re.compile(r"(?:建议调用方(?:按(?:上述|此)位置)?|需按(?:上述|此)位置)补制红框截图"),
)
_INTERNAL_CANDIDATE_NOTE = re.compile(
    r"^\s*未新增全局问题，未改号或合并候选。项目候选编号原样保留。\s*$"
)


def _verified_capture_ids(delivery_findings: list[dict[str, Any]]) -> set[str]:
    """Return findings with a verified successful capture record and image locator."""
    return {
        str(item["id"])
        for item in delivery_findings
        if isinstance(item, dict) and isinstance(item.get("id"), str)
        and item.get("status") == "captured" and item.get("evidence_verified") is True
        and isinstance(item.get("images"), list) and any(
            isinstance(image, dict) and isinstance(image.get("reference"), str)
            and image["reference"].strip() for image in item["images"]
        )
    }


def _clean_superseded_capture_text(markdown: str, captured_ids: set[str]) -> str:
    """Remove stale capture claims only from a finding's explicit screenshot field."""
    if not captured_ids:
        return markdown
    lines = markdown.splitlines()
    result: list[str] = []
    current_finding: str | None = None
    current_field: str | None = None
    in_fence = False
    for line in lines:
        if re.match(r"^#{1,3}\s+", line):
            heading = DETAIL_HEADING_RE.match(line)
            current_finding = heading.group(2) if heading else None
            current_field = None
            result.append(line)
            continue
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            result.append(line)
            continue
        field = re.match(r"\s*[-*+]\s+\*\*([^*]+)\*\*[：:]", line)
        if field:
            current_field = field.group(1)
        if (current_finding not in captured_ids or current_field != "证据截图"
                or in_fence or line.lstrip().startswith(">")):
            result.append(line)
            continue
        original = line
        for pattern in _STALE_SCREENSHOT_CLAIMS:
            line = pattern.sub("", line)
        if line != original:
            line = re.sub(r"([，,；;])[ \t]*([，,；;])+", r"\1", line)
            line = re.sub(r"([：:])[ \t]*[，,；;]+[ \t]*", r"\1 ", line)
            line = re.sub(r"^([ \t]*[-*+]\s+)?([，,；;:：\s]+)", r"\1", line)
            line = re.sub(r"[，,；;:：\s]+([。！？!?])", r"\1", line)
        result.append(line)
    return "\n".join(result)


def _remove_internal_candidate_note(markdown: str) -> str:
    """Drop the machine-process sentence about candidate numbering and mapping."""
    return "\n".join(line for line in markdown.splitlines()
                     if not _INTERNAL_CANDIDATE_NOTE.fullmatch(line))


def _remove_resolved_screenshot_limitations(markdown: str, captured_ids: set[str]) -> str:
    """Remove stale screenshot availability text, preserving any remaining limitation."""
    if not captured_ids:
        return markdown
    lines = markdown.splitlines()
    result = []
    for line in lines:
        if line.lstrip().startswith("|"):
            raw_cells = line.split("|")
            cells = [cell.strip().strip("`* ") for cell in raw_cells[1:-1]]
            finding_ids = set(FINDING_ID_RE.findall(line))
            if (cells and cells[0] == "截图限制" and finding_ids
                    and finding_ids <= captured_ids):
                for index in range(2, len(raw_cells) - 1):
                    original = raw_cells[index]
                    for pattern in _STALE_SCREENSHOT_CLAIMS:
                        raw_cells[index] = pattern.sub("", raw_cells[index])
                    if raw_cells[index] != original:
                        raw_cells[index] = re.sub(r"([，,；;])[ \t]*([，,；;])+", r"\1", raw_cells[index])
                        raw_cells[index] = re.sub(r"([：:])[ \t]*[，,；;]+[ \t]*", r"\1 ", raw_cells[index])
                        raw_cells[index] = re.sub(r"^([ \t]*)[，,；;:：]+", r"\1", raw_cells[index])
                        raw_cells[index] = re.sub(r"[，,；;:：\s]+([。！？!?])", r"\1", raw_cells[index])
                remaining = " ".join(raw_cells[2:-1])
                residual = FINDING_ID_RE.sub("", remaining)
                if not re.sub(r"[\s，,；;:：。！？!?、—-]", "", residual):
                    continue
                line = "|".join(raw_cells)
        result.append(line)
    return "\n".join(result)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _comparison_text(value: str) -> str:
    return re.sub(r"[`*_]", "", value).strip()


def _starts_with(value: str, prefix: str) -> bool:
    return _comparison_text(value).startswith(prefix)


def _table_columns(header: list[str]) -> dict[str, int]:
    aliases = {
        "id": ("序号/FID", "FID", "候选编号", "问题编号", "问题ID"),
        "decision": ("复核结果",),
        "grade": ("最终等级", "等级"),
        "rule": ("最终规则号", "规则号"),
        "reason": ("理由/依据", "复核依据", "复核理由"),
        "page": ("页码", "PDF页码"),
    }
    return {
        name: next(index for index, cell in enumerate(header) if cell in labels)
        for name, labels in aliases.items()
        if any(cell in labels for cell in header)
    }


def _is_duplicate_decision(decision: str, grade: str, reason: str) -> bool:
    decision, grade, reason = map(_comparison_text, (decision, grade, reason))
    return bool(
        re.fullmatch(r"成立[（(](?:与\s*F-[A-Za-z0-9-]+\s*)?重复(?:，|,)?(?:不另计|不再计|不重复计)?[）)]", decision)
        or re.search(r"(?:本行|本条|该候选|该项)(?:不另计|不再计|不重复计|合并计)", reason)
    )


def _is_self_alias_mapping(identifier: str, finding_id: str, row_text: str, decision: str) -> bool:
    mapped_ids = FINDING_ID_RE.findall(identifier)
    same_fact = "同一" in row_text and "事实" in row_text
    return bool(
        re.search(r"(?:→|->|=>)", identifier)
        and len(mapped_ids) == 2
        and mapped_ids == [finding_id, finding_id]
        and re.fullmatch(r"撤回[（(]\s*重复合并\s*[）)]", _comparison_text(decision))
        and same_fact
    )


def _same_disposition(left: dict[str, Any], right: dict[str, Any]) -> bool:
    def status(value: str) -> str:
        value = _comparison_text(value)
        return next((item for item in ("成立", "待复核", "撤回") if value.startswith(item)), value)

    return (
        status(left["decision"]) == status(right["decision"])
        and _comparison_text(left["grade"]) == _comparison_text(right["grade"])
        and _comparison_text(left["rule"]) == _comparison_text(right["rule"])
    )


def _normalize_disposition_conflicts(
    decisions: dict[str, dict[str, Any]], resource: dict[str, str],
) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for finding_id, record in decisions.items():
        if record.get("conflict"):
            reason = resource["conflicting_disposition_reason"]
        elif record.get("self_alias"):
            reason = resource["alias_without_canonical_reason"]
        else:
            continue
        record["decision"] = "待复核"
        record["grade"] = "—"
        record["reason"] = reason
        record["duplicate"] = False
        record["evidence_verified"] = False
        reasons[finding_id] = reason
    return reasons


def _table_regions(lines: list[str]):
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        start = index
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            index += 1
        if start + 1 < index:
            yield start, index, _table_columns(_cells(lines[start]))


def _parse_dispositions(
    lines: list[str], end: int, detail_end: int | None = None,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    decisions: dict[str, dict[str, Any]] = {}
    detail_ids = {match.group(2) for match in DETAIL_HEADING_RE.finditer(
        "\n".join(lines[:detail_end if detail_end is not None else end])
    )}
    for start, stop, columns in _table_regions(lines[:end]):
        if not {"id", "decision", "grade"}.issubset(columns):
            continue
        id_col, decision_col, grade_col = columns["id"], columns["decision"], columns["grade"]
        for index in range(start + 2, stop):
            cells = _cells(lines[index])
            if max(id_col, decision_col, grade_col) >= len(cells):
                continue
            found = FINDING_ID_RE.search(cells[id_col])
            if not found:
                continue
            finding_id = found.group(0)
            decision = cells[decision_col]
            if not re.match(r"^(?:成立|待复核|撤回)(?:$|[（(：:\s])", _comparison_text(decision)):
                continue
            identifier = cells[id_col]
            mapped_ids = FINDING_ID_RE.findall(identifier)
            if re.search(r"(?:→|->|=>)", identifier) and (
                len(mapped_ids) != 2 or (mapped_ids[0] == mapped_ids[-1] and not _is_self_alias_mapping(
                    identifier, finding_id, " ".join(cells), decision,
                ))
            ):
                continue
            record = {
                "row": index, "decision": decision, "grade": cells[grade_col],
                "rule": cells[columns["rule"]] if "rule" in columns and columns["rule"] < len(cells) else "",
                "reason": cells[columns["reason"]] if "reason" in columns and columns["reason"] < len(cells) else "",
                "has_detail": finding_id in detail_ids,
            }
            record["duplicate"] = _is_duplicate_decision(
                record["decision"], record["grade"], record["reason"],
            )
            record["self_alias"] = _is_self_alias_mapping(
                identifier, finding_id, " ".join(cells), record["decision"],
            )
            previous = decisions.get(finding_id)
            if previous is None:
                decisions[finding_id] = record
            elif previous.get("conflict"):
                continue
            elif (_comparison_text(previous["rule"]) == _comparison_text(record["rule"])
                  and previous.get("self_alias") and not record["self_alias"]):
                decisions[finding_id] = record
            elif (_comparison_text(previous["rule"]) == _comparison_text(record["rule"])
                  and record["self_alias"]):
                # A same-rule self-map explicitly says this row aliases the existing canonical finding.
                continue
            elif _same_disposition(previous, record):
                continue
            else:
                previous["conflict"] = True
    return decisions, detail_ids


def _set_cell(cells: list[str], index: int, value: str) -> None:
    cells[index] = value


def _replace_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _update_disposition_rows(
    lines: list[str], end: int, decisions: dict[str, dict[str, Any]], downgraded: dict[str, str],
    resource: dict[str, str], conflict_ids: set[str] | None = None,
) -> None:
    for start, stop, columns in _table_regions(lines[:end]):
        if not {"id", "decision", "grade"}.issubset(columns):
            continue
        id_col, decision_col, grade_col = columns["id"], columns["decision"], columns["grade"]
        for index in range(start + 2, stop):
            cells = _cells(lines[index])
            if max(id_col, decision_col, grade_col) >= len(cells):
                continue
            found = FINDING_ID_RE.search(cells[id_col])
            if not found or found.group(0) not in downgraded:
                continue
            finding_id = found.group(0)
            current = decisions.get(finding_id, {})
            if _starts_with(current.get("decision", ""), "撤回"):
                continue
            _set_cell(cells, decision_col, "待复核")
            _set_cell(cells, grade_col, "—")
            if "reason" in columns and columns["reason"] < len(cells):
                reason_col = columns["reason"]
                record = decisions.get(finding_id, {})
                if finding_id in (conflict_ids or set()):
                    template_key = "conflicting_disposition_note"
                elif record.get("self_alias"):
                    template_key = "alias_without_canonical_note"
                else:
                    template_key = "disposition_reason_note"
                note = resource[template_key].format(reason=downgraded[finding_id])
                cells[reason_col] = note
            lines[index] = _replace_row(cells)


def _finding_details(markdown: str) -> dict[str, dict[str, str]]:
    matches = list(DETAIL_HEADING_RE.finditer(markdown))
    details: dict[str, dict[str, str]] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        block = markdown[match.end():end]
        rule = re.search(r"(?:规则号|规则)\*{0,2}\s*[：:]\s*[`*]*([A-Z]\d{2,})", block)
        page = re.search(r"(?:页码|页面)\*{0,2}\s*[：:]\s*([^\n]+)", block)
        details[match.group(2)] = {
            "rule": rule.group(1) if rule else "", "page": page.group(1).strip() if page else "—",
            "grade": match.group(3) or "",
        }
    return details


def _append_missing_dispositions(
    lines: list[str], main_end: int, missing: dict[str, str], details: dict[str, dict[str, str]],
    resource: dict[str, str],
) -> None:
    if not missing:
        return
    target = next((table for table in _table_regions(lines[:main_end])
                   if {"id", "decision", "grade"}.issubset(table[2])), None)
    if target:
        start, stop, columns = target
        header = _cells(lines[start])
        for finding_id, reason in missing.items():
            detail = details.get(finding_id, {})
            cells = ["—"] * len(header)
            values = {"id": finding_id, "rule": detail.get("rule") or "—", "decision": "待复核",
                      "grade": "—", "reason": reason, "page": detail.get("page") or "—"}
            for name, value in values.items():
                if name in columns and columns[name] < len(cells):
                    cells[columns[name]] = value
            lines.insert(stop, _replace_row(cells))
            stop += 1
        return

    rows = []
    for finding_id, reason in missing.items():
        detail = details.get(finding_id, {})
        rows.append("| " + " | ".join((finding_id, detail.get("rule") or "—", "待复核", "—",
                                         detail.get("page") or "—", reason)) + " |")
    insert_at = next((i for i, line in enumerate(lines[:main_end]) if DETAIL_HEADING_RE.match(line)), main_end)
    lines[insert_at:insert_at] = [resource["missing_disposition_table_heading"], "",
                                   resource["missing_disposition_table_header"],
                                   resource["missing_disposition_table_separator"], *rows, ""]


def _project_scope(lines: list[str], index: int) -> tuple[int, int] | None:
    headings = [i for i, line in enumerate(lines) if re.match(r"^##\s+项目\s+\d+(?:\.\d+)?\b", line)]
    for position, start in enumerate(headings):
        end = headings[position + 1] if position + 1 < len(headings) else len(lines)
        if start <= index < end:
            return start, end
    return None


def _update_rule_tables(
    lines: list[str], end: int, decisions: dict[str, dict[str, Any]],
    confirmed_rules: set[str], resource: dict[str, str],
    review_details: dict[str, list[str]] | None = None,
) -> bool:
    changed = False
    source = "\n".join(lines[:end])
    for table in find_rule_tables(source):
        columns = table.columns
        scope = _project_scope(lines, source.count("\n", 0, table.start))
        if scope:
            project_start, project_end = scope
            project_ids = {
                match.group(2) for match in DETAIL_HEADING_RE.finditer(
                    "\n".join(lines[project_start:project_end])
                )
            }
            local_confirmed_rules = {
                record["rule"].strip("`*_ ") for finding_id, record in decisions.items()
                if finding_id in project_ids and _starts_with(record["decision"], "成立")
                and record["has_detail"] and record.get("evidence_verified") is True
                and record["rule"].strip("`*_ ")
            }
            local_confirmed_findings = {
                finding_id for finding_id, record in decisions.items()
                if finding_id in project_ids and record.get("evidence_verified") is True
            }
            local_confirmed_by_rule: dict[str, list[str]] = {}
            for finding_id, record in decisions.items():
                if (finding_id in project_ids and _starts_with(record["decision"], "成立")
                        and not record.get("duplicate") and record["has_detail"]
                        and record.get("evidence_verified") is True):
                    rec_rule = record["rule"].strip("`*_ ")
                    if rec_rule:
                        local_confirmed_by_rule.setdefault(rec_rule, []).append(finding_id)
        else:
            local_confirmed_rules = confirmed_rules
            local_confirmed_findings = {
                finding_id for finding_id, record in decisions.items()
                if record.get("evidence_verified") is True
            }
            local_confirmed_by_rule = {}
            for finding_id, record in decisions.items():
                if (_starts_with(record["decision"], "成立") and not record.get("duplicate")
                        and record["has_detail"] and record.get("evidence_verified") is True):
                    rec_rule = record["rule"].strip("`*_ ")
                    if rec_rule:
                        local_confirmed_by_rule.setdefault(rec_rule, []).append(finding_id)
        related_col = columns.get("related_findings")
        for row in table.rows:
            index = source.count("\n", 0, row.start)
            cells = list(row.cells)
            id_col, status_col, basis_col = (columns[key] for key in ("rule_id", "result", "basis"))
            if max(id_col, status_col, basis_col) >= len(cells):
                continue
            rule = clean_cell(cells[id_col])
            referenced_confirmed_finding = any(
                finding_id in local_confirmed_findings
                for finding_id in FINDING_ID_RE.findall(" | ".join(cells))
            )
            row_modified = False
            if (status_col is not None and rule not in local_confirmed_rules
                    and not referenced_confirmed_finding
                    and _starts_with(cells[status_col], "不通过")):
                cells[status_col] = "待复核"
                reason_col = basis_col
                note = resource["coverage_review_note"]
                if reason_col < len(cells):
                    referenced_ids = FINDING_ID_RE.findall(" | ".join(cells))
                    details = []
                    for finding_id in referenced_ids:
                        details.extend((review_details or {}).get(finding_id, []))
                    details.extend((review_details or {}).get(rule, []))
                    note_parts = list(dict.fromkeys(details)) if details else [note]
                    existing = cells[reason_col].rstrip("。；; ")
                    for note_part in note_parts:
                        if note_part not in cells[reason_col]:
                            existing += "；" + note_part
                    cells[reason_col] = existing
                row_modified = True
            if related_col is not None and related_col < len(cells):
                verified_ids = local_confirmed_by_rule.get(rule, [])
                expected_related = "、".join(verified_ids) if (_starts_with(cells[status_col], "不通过") and verified_ids) else "无"
                if clean_cell(cells[related_col]) != expected_related:
                    cells[related_col] = expected_related
                    row_modified = True
            if row_modified:
                lines[index] = _replace_row(cells)
                changed = True
    return changed


def _update_grade_counts(lines: list[str], end: int, confirmed: dict[str, dict[str, Any]]) -> None:
    counts = {grade: sum(1 for row in confirmed.values()
                         if _comparison_text(row["grade"]).startswith(grade)) for grade in "ABC"}
    for start, stop, columns in _table_regions(lines[:end]):
        header = _cells(lines[start])
        if "等级" not in header or "数量" not in header:
            continue
        grade_col, count_col = header.index("等级"), header.index("数量")
        note_col = header.index("说明") if "说明" in header else None
        for index in range(start + 2, stop):
            cells = _cells(lines[index])
            if max(grade_col, count_col) >= len(cells):
                continue
            grade_match = re.match(r"([ABC])", _comparison_text(cells[grade_col]))
            if grade_match:
                grade = grade_match.group(1)
                cells[count_col] = str(counts[grade])
                if note_col is not None and note_col < len(cells):
                    ids = [finding_id for finding_id, record in confirmed.items()
                           if _comparison_text(record["grade"]).startswith(grade)]
                    cells[note_col] = "、".join(ids) if ids else "—"
                lines[index] = _replace_row(cells)
        return


def _update_detail_headings(
    markdown: str, statuses: dict[str, tuple[str, str]], resource: dict[str, str],
    downgraded_ids: set[str] | None = None,
    restored_grades: dict[str, str] | None = None,
) -> str:
    matches = list(DETAIL_HEADING_RE.finditer(markdown))
    if not matches:
        return markdown
    chunks = [markdown[:matches[0].start()]]
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        chunk = markdown[match.start():end]
        finding_id = match.group(2)
        if finding_id in statuses:
            title = f"{match.group(1)}{finding_id}{match.group(4)}"
            block = chunk[match.end() - match.start():]
            if finding_id in (downgraded_ids or set()):
                status_reason = resource["finding_review_reason"].format(
                    reason=statuses[finding_id][1].replace("\n", " ").strip(),
                )
                block = re.sub(
                    r"(?m)^((?:-\s*)?\*\*(?:判定依据|不规范说明)\*\*[：:]\s*).*$",
                    lambda field: field.group(1) + status_reason,
                    block,
                )
            block = re.sub(r"(?m)^-\s+\*\*等级\*\*[：:].*$", "- **等级**：`—`", block)
            if "**审核状态**" not in block:
                status, reason = statuses[finding_id]
                template = resource["withdrawn_status_line"] if status == "撤回" else resource["review_status_line"]
                insertion = template.format(reason=reason.replace("\n", " ").strip())
                block = "\n\n" + insertion + block
            else:
                status, reason = statuses[finding_id]
                template = resource["withdrawn_status_line"] if status == "撤回" else resource["review_status_line"]
                insertion = template.format(reason=reason.replace("\n", " ").strip())
                block = re.sub(r"(?m)^-\s+\*\*审核状态\*\*[：:].*$", insertion, block, count=1)
            chunk = title + block
        elif grade := (restored_grades or {}).get(finding_id):
            body = re.sub(r"(?m)^- \*\*审核状态\*\*[：:].*\n", "", chunk[match.end() - match.start():], count=1)
            body = re.sub(r"(?m)^- \*\*等级\*\*[：:].*$", f"- **等级**：`{grade}`", body, count=1)
            chunk = f"{match[1]}{finding_id} [{grade}]{match[4]}" + body
        chunks.append(chunk)
    return "".join(chunks)


def _replace_conclusion_section(
    lines: list[str], main_end: int, resource: dict[str, str], verdict: str,
    confirmed: dict[str, dict[str, Any]], review_count: int, review_rule_count: int,
    withdrawn_count: int, has_fail: bool,
) -> None:
    heading_index = next((i for i, line in enumerate(lines[:main_end])
                          if re.match(r"^##\s+(?:\d+\.\s*)?(?:审核结论|总评)\s*$", line)), None)
    by_grade = {
        grade: [finding_id for finding_id, record in confirmed.items()
                if _comparison_text(record["grade"]).startswith(grade)] for grade in "ABC"
    }
    counts = {grade: len(ids) for grade, ids in by_grade.items()}
    summary_text = resource["summary_fail"] if has_fail else resource["summary_review"] if verdict == "需补充材料" else resource["summary_unchanged"].format(verdict=verdict)
    values = dict(
        verdict=verdict, total=len(confirmed), A=counts["A"], B=counts["B"], C=counts["C"],
        A_ids="、".join(by_grade["A"]) or "—", B_ids="、".join(by_grade["B"]) or "—",
        C_ids="、".join(by_grade["C"]) or "—", review=review_count,
        review_rules=review_rule_count, withdrawn=withdrawn_count, summary_text=summary_text,
    )
    clean_mode = review_count == 0 and review_rule_count == 0
    if heading_index is None:
        for index, line in enumerate(lines[:main_end]):
            if re.match(r"^\*\*总评(?:\*\*)?\s*[：:]", line):
                lines[index] = f"**总评：{verdict}**"
            elif line.startswith("**一句话结论**"):
                if clean_mode and "one_sentence_summary_clean" in resource:
                    tpl_key = "one_sentence_summary_clean" if values["total"] else "one_sentence_summary_clean_pass"
                    lines[index] = resource[tpl_key].format(**values)
                else:
                    lines[index] = resource["one_sentence_summary"].format(
                        **{key: values[key] for key in ("total", "A", "B", "C", "review", "review_rules", "withdrawn")},
                        overall_sentence=summary_text,
                    )
        return
    end = next((i for i in range(heading_index + 1, main_end)
                if re.match(r"^#{1,6}\s", lines[i])), main_end)
    content_start = heading_index + 1
    if clean_mode and "conclusion_section_clean" in resource:
        tpl_key = "conclusion_section_clean" if values["total"] else "conclusion_section_clean_pass"
        rendered = resource[tpl_key].format(**values)
    else:
        rendered = resource["conclusion_section"].format(**values)
    lines[content_start:end] = ["", *rendered.strip().splitlines(), ""]


def _remove_candidate_index(lines: list[str], main_end: int) -> int:
    index = next((i for i, line in enumerate(lines[:main_end])
                  if re.match(r"^##\s+(?:\d+\.\s*)?项目候选复核索引\s*$", line)), None)
    if index is None:
        return main_end
    end = next((i for i in range(index + 1, main_end) if re.match(r"^##\s", lines[i])), main_end)
    del lines[index:end]
    return main_end - (end - index)


def read_verified_merge_targets(report_dir: Path) -> dict[str, str]:
    """Read only the candidate links saved by the accepted summary validator."""
    try:
        summary = json.loads((report_dir / "workflow.json").read_bytes())["summary"]
        links = summary.get("verified_merge_targets") if isinstance(summary, dict) and summary.get("status") == "complete" else None
        return links if isinstance(links, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _detail_blocks(markdown: str) -> dict[str, str]:
    return {match[1]: match[0] for match in re.finditer(
        r"(?ms)^###\s+(F-[A-Za-z0-9-]+)\s+[^\n]+\n.*?(?=^#{1,3}[ \t]|\Z)", markdown,
    )}


def _text_anchor(block: str) -> tuple[int, str] | None:
    from audit_delivery import EVIDENCE_TYPE_RE, _finding_context_data, _normalize_evidence_type

    evidence_type = EVIDENCE_TYPE_RE.search(block)
    if not evidence_type or _normalize_evidence_type(evidence_type[1]) != "文字":
        return None
    pages, quote = _finding_context_data(block)
    if len(pages) == 1 and pages[0][0] == pages[0][1] and quote:
        return pages[0][0], quote
    return None


def _publish_same_fact_links(
    markdown: str, evidence: dict[str, dict[str, Any]], links: dict[str, str],
) -> tuple[str, dict[str, tuple[str, str, str]]]:
    """Keep individual evidence until both dispositions are known and a representative survives."""
    if not (links or "并入" in markdown or "不重复计" in markdown):
        return markdown, {}
    main, appendix, tail = markdown.partition("# 附录：分项目审核原文")
    lines = main.splitlines(keepends=True)
    all_lines = markdown.splitlines()
    decisions, _ = _parse_dispositions(all_lines, len(lines), len(all_lines))
    links = dict(links)
    representatives = set(links.values())
    blocks = None
    for finding_id, record in decisions.items():
        item = evidence.get(finding_id, {})
        if finding_id in links or finding_id in representatives:
            continue
        # Older and flat reports may only have the declaration in the report itself.
        reason = _comparison_text(record["reason"])
        declared = re.fullmatch(r"成立[（(]并入\s*(F-[A-Za-z0-9-]+)[）)]", record["decision"])
        if not declared and "不重复计" in reason and ("同一事实" in reason or "同一页同一" in reason):
            declared = re.search(r"(?:合并至|合并到|并入)\s*(F-[A-Za-z0-9-]+)|与\s*(F-[A-Za-z0-9-]+)\s*为同一事实", reason)
        if declared and item.get("evidence_verified") is True:
            target = next(group for group in declared.groups() if group)
            if target in decisions and target != finding_id and target not in links:
                if blocks is None:
                    blocks = _detail_blocks(main)
                anchor = _text_anchor(blocks.get(finding_id, ""))
                if (anchor and item.get("page") == evidence.get(target, {}).get("page") == anchor[0]
                        and anchor == _text_anchor(blocks.get(target, ""))):
                    links[finding_id] = target
                    representatives.add(target)
    changes: dict[str, tuple[str, str, str]] = {}
    for source, target in links.items():
        if not isinstance(target, str) or source in links.values() or target in links:
            continue
        a, b = decisions.get(source), decisions.get(target)
        if not a or not b or a.get("conflict") or b.get("conflict") or not b["has_detail"] or not a["rule"] or a["rule"] != b["rule"]:
            continue
        if b["decision"] == "成立" and evidence.get(target, {}).get("evidence_verified") is not True:
            # A later artifact check can invalidate the target after the initial publication.
            if (a["decision"] == "撤回（重复合并）" and a["duplicate"] and a["has_detail"]
                    and b["grade"] in {"A", "B", "C"} and evidence.get(source, {}).get("evidence_verified") is True):
                changes[source] = ("成立", b["grade"], f"{target} 的证据未通过交付核验，本条保留已核验的独立证据。")
            continue
        if a["decision"] == "撤回" and b["decision"] in {"成立", "待复核"}:
            reason = _comparison_text(a["reason"])
            if ("同一事实" in reason and "重复计" in reason
                    and re.search(r"(?:合并至|合并到|并入)\s*" + re.escape(target) + r"(?![A-Za-z0-9-])", reason)):
                changes[source] = ("撤回（重复）", "—", f"与 {target} 为同一事实，本条不重复计。")
            continue
        declared_alias = re.fullmatch(r"成立[（(]并入\s*" + re.escape(target) + r"[）)]", a["decision"])
        if not (declared_alias and b["decision"] == "成立") and not (
            _same_disposition(a, b) and a["decision"] in {"成立", "待复核"} and a["has_detail"]
        ):
            continue
        page = evidence.get(source, {}).get("page")
        page_note = f"本条所在页为第 {page} 页。" if isinstance(page, int) else ""
        changes[source] = ("撤回（重复合并）", "—", f"与 {target} 为同一事实，本条不重复计。{page_note}")
    if not changes:
        return markdown, {}
    for start, stop, columns in _table_regions(lines):
        headers = _cells(lines[start])
        if {"id", "decision", "grade", "reason"}.issubset(columns):
            mapping = False
        elif all(cell in headers for cell in ("原候选编号", "处置", "说明")):
            columns = {name: headers.index(label) for name, label in (("id", "原候选编号"), ("decision", "处置"), ("reason", "说明"))}
            mapping = True
        else:
            continue
        for index in range(start + 2, stop):
            cells = _cells(lines[index])
            if len(cells) <= max(columns.values()) or cells[columns["id"]] not in changes:
                continue
            decision, grade, reason = changes[cells[columns["id"]]]
            cells[columns["decision"]] = decision
            cells[columns["reason"]] = reason
            if not mapping:
                cells[columns["grade"]] = grade
            lines[index] = _replace_row(cells) + "\n"
    return "".join(lines) + appendix + tail, changes


def add_retry_history_notes(markdown: str, previous: Path, current: Path) -> str:
    """Point to prior verified text findings for review when the input snapshot matches.

    Args:
        markdown: Publishable Markdown for the current attempt.
        previous: Previous frozen run with delivery evidence and material metadata.
        current: Current run with the frozen material metadata.

    Returns:
        Markdown with historical page references in the current rule coverage table.
    """
    snapshot = "library/audit-library-snapshot.json"
    try:
        old_inputs = json.loads((previous / snapshot).read_bytes())["materials"]
        if not isinstance(old_inputs, list) or old_inputs != json.loads((current / snapshot).read_bytes())["materials"]:
            return markdown
        old_text = (previous / "audit.md").read_text(encoding="utf-8").partition("# 附录：分项目审核原文")[0]
        old_findings = json.loads((previous / "verification.json").read_bytes())["findings"]
    except (OSError, ValueError, TypeError, KeyError):
        return markdown

    if not isinstance(old_findings, list):
        return markdown
    main, appendix, tail = markdown.partition("# 附录：分项目审核原文")
    lines = main.splitlines()
    decisions, _ = _parse_dispositions(lines, len(lines), len(lines))
    reported_rules = {item["rule"] for item in decisions.values()}
    old_blocks = _detail_blocks(old_text)
    old_details = _finding_details(old_text)
    existing_ids = set(FINDING_ID_RE.findall(markdown))
    history_pages: dict[str, set[int]] = {}
    for record in old_findings:
        finding_id = record.get("id") if isinstance(record, dict) else None
        if not isinstance(finding_id, str) or finding_id in existing_ids or finding_id not in old_blocks:
            continue
        detail = old_details.get(finding_id)
        if not detail:
            continue
        rule = detail["rule"]
        if rule in reported_rules or (rule, detail["grade"]) != (record.get("rule"), record.get("severity")):
            continue
        if anchor := _text_anchor(old_blocks[finding_id]):
            history_pages.setdefault(rule, set()).add(anchor[0])
    if not history_pages:
        return markdown

    for table in reversed(find_rule_tables(main, full_report=True)):
        for row in reversed(table.rows):
            if len(row.cells) != len(table.headers):
                continue
            rule = clean_cell(row.cells[table.columns["rule_id"]])
            pages = history_pages.get(rule)
            if not pages:
                continue
            locations = "、".join(map(str, sorted(pages)))
            note = f"同一批资料的上一轮曾确认问题（上一轮审核 PDF 第 {locations} 页），供人工复核。"
            basis = table.columns["basis"]
            if note in row.cells[basis]:
                continue
            cells = list(row.cells)
            cells[basis] = f"{cells[basis]} {note}".strip()
            main = main[:row.start] + _replace_row(cells) + main[row.end:]
    return main + appendix + tail


def apply_evidence_publication_gate(
    markdown: str,
    delivery_findings: list[dict[str, Any]],
    resource_path: str | Path | None = None,
    *, verified_merge_targets: dict[str, str] | None = None,
) -> str:
    """Downgrade unannotated or detail-less findings in the publication Markdown.

    Args:
        markdown: Canonical report Markdown before evidence publication.
        delivery_findings: Delivery records keyed by finding ID. A finding is verified only
            when ``evidence_verified`` is exactly ``True``.
        resource_path: Optional JSON resource containing publication wording templates.
        verified_merge_targets: Verified aliases from the upstream summary.

    Returns:
        Publication Markdown with synchronized dispositions, coverage, grades, and summaries.
    """
    resource = _resource(resource_path)
    captured_ids = _verified_capture_ids(delivery_findings)
    markdown = _clean_superseded_capture_text(markdown, captured_ids)
    markdown = _remove_resolved_screenshot_limitations(markdown, captured_ids)
    markdown = _remove_internal_candidate_note(markdown)
    evidence = {str(item.get("id")): item for item in delivery_findings if isinstance(item, dict) and item.get("id")}
    markdown, merged = _publish_same_fact_links(markdown, evidence, verified_merge_targets or {})
    lines = markdown.splitlines()
    appendix_start = next((i for i, line in enumerate(lines)
                           if re.match(r"^#\s+附录：分项目审核原文\s*$", line)), len(lines))
    detail_data = _finding_details(markdown)
    decisions, detail_ids = _parse_dispositions(lines, appendix_start, len(lines))
    conflict_reasons = _normalize_disposition_conflicts(decisions, resource)
    downgraded: dict[str, str] = dict(conflict_reasons)
    for finding_id, record in decisions.items():
        verified = (_starts_with(record["decision"], "成立") and not record["duplicate"] and record["has_detail"]
                    and evidence.get(finding_id, {}).get("evidence_verified") is True)
        record["evidence_verified"] = verified
        if _starts_with(record["decision"], "成立") and not record["duplicate"] and not verified:
            reason = str(evidence.get(finding_id, {}).get("verification_reason")
                         or resource["unverified_disposition_reason"])
            if not record["has_detail"]:
                reason = resource["missing_detail_reason"]
            downgraded[finding_id] = reason

    # A detailed model finding without a main disposition row is never confirmed, even if captured.
    missing_dispositions = {
        finding_id: resource["missing_disposition_reason"]
        for finding_id in sorted(detail_ids - set(decisions))
    }
    downgraded.update(missing_dispositions)
    _append_missing_dispositions(lines, appendix_start, missing_dispositions, detail_data, resource)
    appendix_start = next((i for i, line in enumerate(lines)
                           if re.match(r"^#\s+附录：分项目审核原文\s*$", line)), len(lines))
    decisions, _ = _parse_dispositions(lines, appendix_start, len(lines))
    conflict_reasons = _normalize_disposition_conflicts(decisions, resource)
    downgraded.update(conflict_reasons)
    detail_statuses: dict[str, tuple[str, str]] = {}
    for finding_id, record in decisions.items():
        record["evidence_verified"] = (
            _starts_with(record["decision"], "成立") and not record["duplicate"] and record["has_detail"]
            and evidence.get(finding_id, {}).get("evidence_verified") is True
        )
        if _starts_with(record["decision"], "待复核"):
            detail_statuses[finding_id] = (
                "待复核", record.get("reason") or resource["existing_pending_reason"],
            )
        elif _starts_with(record["decision"], "撤回"):
            detail_statuses[finding_id] = (
                "撤回", record.get("reason") or resource["existing_withdrawn_reason"],
            )
    detail_statuses.update({finding_id: ("待复核", reason) for finding_id, reason in downgraded.items()})

    confirmed_rules = {
        record["rule"].strip("`*_ ") for record in decisions.values()
        if record.get("evidence_verified") and record["rule"].strip("`*_ ")
    }
    review_details: dict[str, list[str]] = {}
    for finding_id, record in decisions.items():
        if finding_id not in downgraded:
            continue
        rule = record.get("rule", "").strip("`*_ ")
        if not rule:
            continue
        detail = resource["coverage_review_detail_note"].format(
            finding_id=finding_id, reason=downgraded[finding_id],
        )
        review_details.setdefault(finding_id, []).append(detail)
        review_details.setdefault(rule, []).append(detail)
    original_overall_failure = bool(re.search(
        r"(?m)^\*\*总评(?:\*\*)?\s*[：:]\s*不通过\b", "\n".join(lines[:appendix_start]),
    ))
    has_confirmed_finding = any(record.get("evidence_verified") for record in decisions.values())
    _update_disposition_rows(lines, len(lines), decisions, downgraded, resource, set(conflict_reasons))
    coverage_changed = _update_rule_tables(
        lines, len(lines), decisions, confirmed_rules, resource, review_details,
    )
    unsupported_overall_failure = original_overall_failure and not has_confirmed_finding
    if not merged and not downgraded and not coverage_changed and not unsupported_overall_failure:
        return _update_detail_headings(markdown, detail_statuses, resource)

    appendix_start = next((i for i, line in enumerate(lines)
                           if re.match(r"^#\s+附录：分项目审核原文\s*$", line)), len(lines))
    published_decisions, _ = _parse_dispositions(lines, appendix_start, len(lines))
    confirmed = {
        finding_id: record for finding_id, record in published_decisions.items()
        if _starts_with(record.get("decision", ""), "成立") and record.get("has_detail")
        and not record.get("duplicate")
        and evidence.get(finding_id, {}).get("evidence_verified") is True
    }
    review_count = sum(1 for row in published_decisions.values() if _starts_with(row["decision"], "待复核"))
    withdrawn_count = sum(1 for row in published_decisions.values() if _starts_with(row["decision"], "撤回") and not row["duplicate"])
    grade_counts = {grade: sum(1 for row in confirmed.values()
                               if _comparison_text(row["grade"]).startswith(grade))
                    for grade in "ABC"}
    _update_grade_counts(lines, appendix_start, confirmed)

    main_review_rules: set[str] = set()
    main_fail = False
    main_text = "\n".join(lines[:appendix_start])
    for table in find_rule_tables(main_text, full_report=True):
        id_col, result_col = table.columns["rule_id"], table.columns["result"]
        for row in table.rows:
            if max(id_col, result_col) >= len(row.cells):
                continue
            rule_id = clean_cell(row.cells[id_col])
            result = row.cells[result_col]
            main_fail |= _starts_with(result, "不通过")
            if _starts_with(result, "待复核") or _starts_with(result, "证据不足"):
                main_review_rules.add(rule_id)
    review_rule_count = len(main_review_rules)
    verdict = "不通过" if main_fail else "待复核" if review_count or review_rule_count else ""
    if unsupported_overall_failure:
        verdict = "待复核"
    if not verdict:
        original = re.search(r"(?m)^\*\*总评(?:\*\*)?\s*[：:]\s*([^*\n]+)\*\*?", "\n".join(lines[:appendix_start]))
        verdict = original.group(1).strip() if original else "待复核"

    _replace_conclusion_section(
        lines, appendix_start, resource, verdict, confirmed, review_count,
        review_rule_count, withdrawn_count, main_fail,
    )
    appendix_start = next((i for i, line in enumerate(lines)
                           if re.match(r"^#\s+附录：分项目审核原文\s*$", line)), len(lines))
    for index, line in enumerate(lines[:appendix_start]):
        if line.lstrip().startswith(">") and re.search(
            r"候选经本次复核均为成立|项目候选.*均成立|有效问题共\s*\d+", line,
        ):
            lines[index] = "> " + resource["publication_notice"]
        elif line.startswith("**最终处置**"):
            if review_count == 0 and review_rule_count == 0 and "final_summary_clean" in resource:
                tpl_key = "final_summary_clean" if confirmed else "final_summary_clean_pass"
                lines[index] = resource[tpl_key].format(
                    total=len(confirmed), A=grade_counts["A"], B=grade_counts["B"], C=grade_counts["C"],
                    verdict=verdict,
                )
            else:
                lines[index] = resource["final_summary"].format(
                    total=len(confirmed), A=grade_counts["A"], B=grade_counts["B"], C=grade_counts["C"],
                    review=review_count, review_rules=review_rule_count,
                    withdrawn=withdrawn_count, verdict=verdict,
                )
    appendix_start = _remove_candidate_index(lines, appendix_start)
    result = "\n".join(lines)
    restored = {fid: grade for fid, (decision, grade, _) in merged.items() if decision == "成立"}
    return _update_detail_headings(result, detail_statuses, resource, set(downgraded), restored)
