# -*- coding: utf-8 -*-
"""Apply the evidence-annotation gate to the publishable audit Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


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
            decisions[finding_id] = {
                "row": index, "decision": decision, "grade": cells[grade_col],
                "rule": cells[columns["rule"]] if "rule" in columns and columns["rule"] < len(cells) else "",
                "reason": cells[columns["reason"]] if "reason" in columns and columns["reason"] < len(cells) else "",
                "has_detail": finding_id in detail_ids,
            }
            decisions[finding_id]["duplicate"] = _is_duplicate_decision(
                decisions[finding_id]["decision"], decisions[finding_id]["grade"], decisions[finding_id]["reason"],
            )
    return decisions, detail_ids


def _set_cell(cells: list[str], index: int, value: str) -> None:
    cells[index] = value


def _replace_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _update_disposition_rows(
    lines: list[str], end: int, decisions: dict[str, dict[str, Any]], downgraded: dict[str, str],
    resource: dict[str, str],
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
                note = resource["disposition_reason_note"].format(reason=downgraded[finding_id])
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
        location = re.search(r"位置\*{0,2}\s*[：:]\s*([^\n]+)", block)
        title = re.sub(r"\s*[（(][A-Z]\d{2,}[）)]\s*$", "", match.group(4).strip())
        details[match.group(2)] = {
            "rule": rule.group(1) if rule else "", "page": page.group(1).strip() if page else "—",
            "location": location.group(1).strip() if location else "—", "title": title,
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


def _rule_status_cell(cells: list[str]) -> int | None:
    for index, cell in enumerate(cells[1:], 1):
        if re.match(r"^(?:不通过|通过|不适用|待复核|证据不足|成立)(?:$|[（(：:\s])", _comparison_text(cell)):
            return index
    return None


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
    for start, stop, _columns in _table_regions(lines[:end]):
        scope = _project_scope(lines, start)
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
        else:
            local_confirmed_rules = confirmed_rules
            local_confirmed_findings = {
                finding_id for finding_id, record in decisions.items()
                if record.get("evidence_verified") is True
            }
        for index in range(start + 2, stop):
            cells = _cells(lines[index])
            if not cells or not re.fullmatch(r"R\d{2,}", cells[0].strip("`*_ ")):
                continue
            status_col = _rule_status_cell(cells)
            rule = cells[0].strip("`*_ ")
            referenced_confirmed_finding = any(
                finding_id in local_confirmed_findings
                for finding_id in FINDING_ID_RE.findall(" | ".join(cells))
            )
            if (status_col is None or rule in local_confirmed_rules or referenced_confirmed_finding
                    or not _starts_with(cells[status_col], "不通过")):
                continue
            cells[status_col] = "待复核"
            reason_col = status_col + 1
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
    if heading_index is None:
        for index, line in enumerate(lines[:main_end]):
            if re.match(r"^\*\*总评(?:\*\*)?\s*[：:]", line):
                lines[index] = f"**总评：{verdict}**"
            elif line.startswith("**一句话结论**"):
                lines[index] = resource["one_sentence_summary"].format(
                    **{key: values[key] for key in ("total", "A", "B", "C", "review", "review_rules", "withdrawn")},
                    overall_sentence=summary_text,
                )
        return
    end = next((i for i in range(heading_index + 1, main_end)
                if re.match(r"^#{1,6}\s", lines[i])), main_end)
    content_start = heading_index + 1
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


def apply_evidence_publication_gate(
    markdown: str,
    delivery_findings: list[dict[str, Any]],
    resource_path: str | Path | None = None,
) -> str:
    """Downgrade unannotated or detail-less findings in the publication Markdown.

    Args:
        markdown: Canonical report Markdown before evidence publication.
        delivery_findings: Delivery records keyed by finding ID. A finding is verified only
            when ``evidence_verified`` is exactly ``True``.
        resource_path: Optional JSON resource containing publication wording templates.

    Returns:
        Publication Markdown with synchronized dispositions, coverage, grades, and summaries.
    """
    resource = _resource(resource_path)
    lines = markdown.splitlines()
    appendix_start = next((i for i, line in enumerate(lines)
                           if re.match(r"^#\s+附录：分项目审核原文\s*$", line)), len(lines))
    detail_data = _finding_details(markdown)
    decisions, detail_ids = _parse_dispositions(lines, appendix_start, len(lines))
    evidence = {
        str(item.get("id")): item for item in delivery_findings if isinstance(item, dict) and item.get("id")
    }
    downgraded: dict[str, str] = {}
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
    _update_disposition_rows(lines, len(lines), decisions, downgraded, resource)
    coverage_changed = _update_rule_tables(
        lines, len(lines), decisions, confirmed_rules, resource, review_details,
    )
    unsupported_overall_failure = original_overall_failure and not has_confirmed_finding
    if not downgraded and not coverage_changed and not unsupported_overall_failure:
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
    withdrawn_count = sum(1 for row in published_decisions.values() if _starts_with(row["decision"], "撤回"))
    grade_counts = {grade: sum(1 for row in confirmed.values()
                               if _comparison_text(row["grade"]).startswith(grade))
                    for grade in "ABC"}
    _update_grade_counts(lines, appendix_start, confirmed)

    main_coverage = re.search(r"(?m)^#{1,2}[^\n]*检查覆盖表[^\n]*\n", "\n".join(lines[:appendix_start]))
    main_review_rules: set[str] = set()
    main_fail = False
    if main_coverage:
        main_text = "\n".join(lines[:appendix_start])
        tail = main_text[main_coverage.end():]
        next_heading = re.search(r"(?m)^#{1,2}\s", tail)
        section = tail[:next_heading.start()] if next_heading else tail
        for row in section.splitlines():
            if not row.lstrip().startswith("|"):
                continue
            cells = _cells(row)
            if len(cells) < 2 or not re.fullmatch(r"R\d{2,}", cells[0].strip("`*_ ")):
                continue
            result_index = _rule_status_cell(cells)
            if result_index is None:
                continue
            main_fail |= _starts_with(cells[result_index], "不通过")
            if _starts_with(cells[result_index], "待复核") or _starts_with(cells[result_index], "证据不足"):
                main_review_rules.add(cells[0].strip("`*_ "))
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
            lines[index] = resource["final_summary"].format(
                total=len(confirmed), A=grade_counts["A"], B=grade_counts["B"], C=grade_counts["C"],
                review=review_count, review_rules=review_rule_count,
                withdrawn=withdrawn_count, verdict=verdict,
            )
    appendix_start = _remove_candidate_index(lines, appendix_start)
    result = "\n".join(lines)
    return _update_detail_headings(result, detail_statuses, resource, set(downgraded))
