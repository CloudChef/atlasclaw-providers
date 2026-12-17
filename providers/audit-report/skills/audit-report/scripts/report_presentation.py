"""Apply conservative, presentation-only language cleanup to audit Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path

from finding_ids import FINDING_ID_PATTERN
from rule_tables import clean_cell, find_rule_tables

SCRIPT_DIR = Path(__file__).resolve().parent
LANGUAGE_PATH = SCRIPT_DIR.parent / "references" / "report" / "publication-language.json"
IMAGE_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)$")
SOURCE_SUFFIX_RE = re.compile(r"\s*[（(]来源：.*?[）)]\s*$")
INTERNAL_EVIDENCE_ID_RE = re.compile(
    r"\s*(?:证据|Evidence)[：:]\s*EV-[A-Za-z0-9_-]+(?:\s*[,，、]\s*EV-[A-Za-z0-9_-]+)*[。.;；]?"
)


def _table_cells(line: str) -> list[str]:
    """Split a Markdown table row without treating escaped pipes as separators."""
    return [cell.replace(r"\|", "|").strip()
            for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _table_row(cells: list[str]) -> str:
    return "| " + " | ".join(cell.replace("|", r"\|") for cell in cells) + " |"


def _explicit_withdrawn_fids(text: str) -> set[str]:
    """Return only FIDs explicitly withdrawn by an authoritative status field/table."""
    lines = text.splitlines()
    decisions: dict[str, set[str]] = {}
    index = 0
    while index < len(lines):
        if lines[index].lstrip().startswith("|"):
            block = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                block.append(_table_cells(lines[index]))
                index += 1
            if block and {"最终问题编号", "处置"}.issubset(block[0]):
                fid_index = block[0].index("最终问题编号")
                decision_index = block[0].index("处置")
            elif block and {"问题编号", "复核结果"}.issubset(block[0]):
                fid_index = block[0].index("问题编号")
                decision_index = block[0].index("复核结果")
            else:
                fid_index = decision_index = -1
            if fid_index >= 0:
                for row in block[2:]:
                    if len(row) > max(fid_index, decision_index):
                        fid = row[fid_index].strip("` ")
                        decision = row[decision_index].strip()
                        if re.fullmatch(r"F-[A-Za-z0-9-]+", fid):
                            decisions.setdefault(fid, set()).add("撤回" if decision.startswith("撤回") else "其他")
            continue
        index += 1
    withdrawn = {fid for fid, values in decisions.items() if values == {"撤回"}}
    for match in re.finditer(r"^###\s+(F-[A-Za-z0-9-]+)\b(?P<body>.*?)(?=^###\s+|^##\s+|\Z)",
                             text, re.MULTILINE | re.DOTALL):
        if (match.group(1) not in decisions and
                re.search(r"^[-*]\s*\*\*审核状态\*\*[：:]\s*撤回(?:[。；：]|\s*$)",
                     match.group("body"), re.MULTILINE)):
            withdrawn.add(match.group(1))
    return withdrawn


def _language() -> dict:
    return json.loads(LANGUAGE_PATH.read_text(encoding="utf-8"))


def _is_confirmed_decision(decision: str, reason: str = "") -> bool:
    """Return whether a finding disposition cell represents a confirmed finding."""
    normalized = re.sub(r"[`*_]", "", decision).strip()
    if not re.match(r"^(?:成立|不通过)(?:$|[\s/／（(，,。；;：:])", normalized):
        return False
    if re.fullmatch(
        r"成立[（(](?:与\s*F-[A-Za-z0-9-]+\s*)?(?:重复|并入[^）)]*)(?:，|,)?(?:不另计|不再计|不重复计)?[）)]",
        normalized,
    ):
        return False
    if reason and re.search(r"(?:本行|本条|该候选|该项)(?:不另计|不再计|不重复计|合并计)", reason):
        return False
    return True


def _display_rule_result(raw: str) -> str:
    """Map canonical or display rule results to customer-facing wording idempotently."""
    cleaned = clean_cell(raw)
    if cleaned in {"发现问题", "未发现问题", "证据不足", "未执行审核"}:
        return cleaned
    if cleaned.startswith("不通过"):
        return "发现问题"
    if cleaned.startswith("通过"):
        return "未发现问题"
    if cleaned.startswith(("待复核", "证据不足")):
        return "证据不足"
    if cleaned.startswith("不适用") or cleaned.upper() == "NA":
        return "未执行审核"
    return cleaned


def _finding_disposition_records(markdown: str) -> dict[str, dict[str, str]]:
    """Read authoritative disposition records from the main finding table."""
    lines = markdown.splitlines()
    for pos, item in list(enumerate(lines)):
        marker = re.search(r"(?<!\S)#\s*附录：分项目审核原文", item)
        if marker and marker.start() > 0:
            lines[pos:pos + 1] = [item[:marker.start()].rstrip(), item[marker.start():]]
    appendix_pos = next((pos for pos, item in enumerate(lines)
                         if re.match(r"^#\s+附录：分项目审核原文\s*$", item)), len(lines))
    scan = lines[:appendix_pos]
    for index, line in enumerate(scan):
        header = _table_cells(line) if line.lstrip().startswith("|") else []
        id_header = next((label for label in ("问题编号", "序号/FID", "FID", "问题ID") if label in header), None)
        if not id_header or "复核结果" not in header:
            continue
        end = index + 1
        while end < len(scan) and scan[end].lstrip().startswith("|"):
            end += 1
        fid_index = header.index(id_header)
        result_index = header.index("复核结果")
        rule_index = next((header.index(label) for label in ("最终规则号", "规则号") if label in header), None)
        page_index = next((header.index(label) for label in ("页码", "PDF页码") if label in header), None)
        reason_index = next((header.index(label) for label in ("理由/依据", "判定依据", "复核依据", "复核理由")
                             if label in header), None)
        records: dict[str, dict[str, str]] = {}
        for row_line in scan[index + 2:end]:
            row = _table_cells(row_line)
            if len(row) <= max(fid_index, result_index):
                continue
            fid = row[fid_index].strip("` ")
            if re.fullmatch(r"F-[A-Za-z0-9-]+", fid):
                records[fid] = {
                    "decision": row[result_index].strip(),
                    "rule": clean_cell(row[rule_index]) if rule_index is not None and len(row) > rule_index else "",
                    "page": row[page_index].strip() if page_index is not None and len(row) > page_index else "",
                    "reason": row[reason_index].strip() if reason_index is not None and len(row) > reason_index else "",
                }
        if records:
            return records
    return {}


def _finding_dispositions(markdown: str) -> dict[str, tuple[str, str]]:
    """Read authoritative result and reason cells from the main finding table."""
    return {
        fid: (rec["decision"], rec["reason"])
        for fid, rec in _finding_disposition_records(markdown).items()
    }


def _collect_finding_metadata(
    markdown: str,
    language: dict,
    withdrawn_fids: set[str],
) -> tuple[
    dict[str, list[str]],
    set[str],
    set[str],
    dict[str, list[tuple[str, str, str]]],
    list[str],
    dict[str, str],
]:
    """Classify findings into confirmed, pending, and excluded with per-rule details."""
    appendix = re.search(
        r"^#\s+" + re.escape(language["original_appendix_heading"]) + r"\s*$",
        markdown,
        re.MULTILINE,
    )
    source = markdown[:appendix.start()] if appendix else markdown
    disp_records = _finding_disposition_records(source)
    confirmed_by_rule: dict[str, list[str]] = {}
    pending_finding_ids: set[str] = set()
    excluded_finding_ids: set[str] = set(withdrawn_fids)
    pending_reasons_by_rule: dict[str, list[tuple[str, str, str]]] = {}
    unscoped_pending_reasons: list[str] = []
    fid_to_rule: dict[str, str] = {}
    seen_fids: set[str] = set()
    empty_values = {"", "无", "—", "-", "未提供", "待复核"}

    def _add_confirmed(rule: str, fid: str) -> None:
        if rule:
            bucket = confirmed_by_rule.setdefault(rule, [])
            if fid not in bucket:
                bucket.append(fid)

    def _add_pending(fid: str, rule: str, page: str, raw_reason: str) -> None:
        pending_finding_ids.add(fid)
        cleaned_reason = raw_reason.strip()
        if cleaned_reason in empty_values:
            cleaned_reason = language["summary_generic_review_reason"]
        page_clean = page.strip()
        location = f"，{page_clean}" if page_clean and page_clean not in {"—", "-", "无"} else ""
        rule_label = rule or language["summary_unknown_rule"]
        note = f"{fid}（{rule_label}{location}）：{cleaned_reason.rstrip('。')}。"
        if rule:
            pending_reasons_by_rule.setdefault(rule, []).append(
                (fid, note, cleaned_reason.rstrip("。；; "))
            )
        else:
            unscoped_pending_reasons.append(note)

    pattern = re.compile(r"^###\s+(F-[A-Za-z0-9-]+)([^\n]*)(.*?)(?=^###\s+|^##\s+|\Z)", re.MULTILINE | re.DOTALL)
    for match in pattern.finditer(source):
        fid = match.group(1)
        heading_rest = match.group(2) or ""
        body = match.group(3) or ""
        seen_fids.add(fid)
        disp = disp_records.get(fid, {})
        status_match = re.search(r"^[-*]\s*\*\*(?:审核状态|复核状态)\*\*[：:]\s*([^\n]+)$", body, re.MULTILINE)
        state = status_match.group(1).strip() if status_match else disp.get("decision", "")
        rule_match = re.search(r"^[-*]\s*\*\*规则号\*\*[：:]\s*`?([^`\s]+)", body, re.MULTILINE)
        heading_rule = re.search(r"[（(]\s*`?([A-Za-z][A-Za-z0-9_-]*)`?\s*[）)]\s*$", heading_rest.strip())
        rule = (
            clean_cell(rule_match.group(1))
            if rule_match
            else disp.get("rule", "")
            or (heading_rule.group(1) if heading_rule else "")
        )
        if rule in {"—", "-"}:
            rule = ""
        if rule:
            fid_to_rule[fid] = rule
        page_match = re.search(r"^[-*]\s*\*\*页码\*\*[：:]\s*(.+)$", body, re.MULTILINE)
        page = page_match.group(1).strip() if page_match else disp.get("page", "")
        reason_match = re.search(r"^[-*]\s*\*\*判定依据\*\*[：:]\s*(.+)$", body, re.MULTILINE)
        raw_reason = reason_match.group(1).strip() if reason_match else disp.get("reason", "")

        if fid in withdrawn_fids or state.startswith("撤回"):
            excluded_finding_ids.add(fid)
        elif state.startswith("待复核"):
            _add_pending(fid, rule, page, raw_reason)
        elif state:
            if _is_confirmed_decision(state, disp.get("reason", "")):
                _add_confirmed(rule, fid)
            else:
                excluded_finding_ids.add(fid)
        else:
            _add_confirmed(rule, fid)

    for fid, disp in disp_records.items():
        if fid in seen_fids:
            continue
        rule = disp.get("rule", "")
        if rule in {"—", "-"}:
            rule = ""
        if rule:
            fid_to_rule[fid] = rule
        decision = disp.get("decision", "")
        if fid in withdrawn_fids or decision.startswith("撤回"):
            excluded_finding_ids.add(fid)
        elif decision.startswith("待复核"):
            _add_pending(fid, rule, disp.get("page", ""), disp.get("reason", ""))
        elif _is_confirmed_decision(decision, disp.get("reason", "")):
            _add_confirmed(rule, fid)
        else:
            excluded_finding_ids.add(fid)

    return (
        confirmed_by_rule,
        pending_finding_ids,
        excluded_finding_ids,
        pending_reasons_by_rule,
        unscoped_pending_reasons,
        fid_to_rule,
    )


def _merge_pending_reasons(
    raw_basis: str,
    extra_items: list[tuple[str, str, str]],
    language: dict,
    *,
    is_pending_row: bool,
    append_suggestion: bool = False,
) -> str:
    """Combine a rule's basis text with deduplicated pending/evidence-insufficient reasons."""
    base = _display_basis_item(raw_basis, language).strip()
    placeholders = {"", "无", "—", "-", "待复核", "证据不足", "模型未提供此规则结论", "待人工复核"}
    generic = language["summary_generic_review_reason"]
    generic_key = generic.rstrip("。；; ")
    parts: list[str] = [] if (is_pending_row and base in placeholders) else ([base] if base else [])

    for fid, display_note, raw_reason in extra_items:
        clean_note = _display_basis_item(display_note, language).strip()
        clean_raw = _display_basis_item(raw_reason, language).strip().rstrip("。；; ")
        if not clean_note:
            continue
        joined = "；".join(parts)
        note_key = clean_note.rstrip("。；; ")
        if note_key and note_key in joined:
            continue
        if clean_raw and clean_raw in joined and (not fid or fid in joined):
            continue
        if fid and fid in joined and any(
            p and p not in placeholders and p.rstrip("。；; ") != generic_key for p in parts
        ):
            continue
        if clean_raw == generic_key and any(
            p and p not in placeholders and p.rstrip("。；; ") != generic_key for p in parts
        ):
            continue
        parts.append(clean_note)

    if is_pending_row and not parts:
        result = generic
    elif not parts:
        result = base
    elif len(parts) == 1:
        result = parts[0]
    else:
        result = "；".join([*(p.rstrip("。；; ") for p in parts[:-1]), parts[-1]])

    if append_suggestion:
        suggestion = str(language.get("insufficient_evidence_suggestion") or "").strip()
        suggestion_key = suggestion.rstrip("。；; ")
        if suggestion_key and suggestion_key not in result:
            if result and not result.endswith(("。", "；", ";", "！", "!", "？", "?")):
                result = f"{result}。{suggestion}"
            elif result:
                result = f"{result}{suggestion}"
            else:
                result = suggestion
    return result


def _finding_basis(markdown: str, language: dict) -> list[tuple[str, str]]:
    """Collect traceable reasons for confirmed and pending findings."""
    basis: list[tuple[str, str]] = []
    appendix = re.search(r"^#\s+" + re.escape(language["original_appendix_heading"]) + r"\s*$", markdown, re.MULTILINE)
    source = markdown[:appendix.start()] if appendix else markdown
    pattern = re.compile(r"^###\s+(F-[A-Za-z0-9-]+)\b.*?(?=^###\s+|^##\s+|\Z)", re.MULTILINE | re.DOTALL)
    dispositions = _finding_dispositions(source)
    for match in pattern.finditer(source):
        body = match.group(0)
        fid = match.group(1)
        status = re.search(r"^[-*]\s*\*\*(?:审核状态|复核状态)\*\*[：:]\s*([^\n]+)$", body, re.MULTILINE)
        disposition, table_reason = dispositions.get(fid, ("", ""))
        state = status.group(1).strip() if status else disposition
        if not state or not state.startswith(("待复核", "成立", "不通过")):
            continue
        rule_match = re.search(r"^[-*]\s*\*\*规则号\*\*[：:]\s*`?([^`\s]+)", body, re.MULTILINE)
        page_match = re.search(r"^[-*]\s*\*\*页码\*\*[：:]\s*(.+)$", body, re.MULTILINE)
        reason_match = re.search(r"^[-*]\s*\*\*判定依据\*\*[：:]\s*(.+)$", body, re.MULTILINE)
        comparison_match = re.search(r"^[-*]\s*\*\*对照依据\*\*[：:]\s*(.+)$", body, re.MULTILINE)
        reason = reason_match.group(1).strip() if reason_match else table_reason or state
        pending = state.startswith("待复核")
        if not reason or reason in {"无", "—", "未提供", "待复核"}:
            comparison_reason = comparison_match.group(1).strip() if comparison_match else ""
            if pending:
                reason = language["summary_generic_review_reason"]
            else:
                reason = (
                    comparison_reason
                    if comparison_reason and comparison_reason not in {"无", "—", "未提供"}
                    else language["summary_generic_review_reason"]
                )
        location = f"，{page_match.group(1).strip()}" if page_match else ""
        rule = rule_match.group(1) if rule_match else language["summary_unknown_rule"]
        basis.append((state, f"{fid}（{rule}{location}）：{reason.rstrip('。')}。"))
    return basis


def _pending_coverage_basis(markdown: str, language: dict, known_rules: set[str]) -> list[tuple[str, str]]:
    """Collect pending rule reasons not already represented by a Finding."""
    appendix = re.search(r"^#\s+" + re.escape(language["original_appendix_heading"]) + r"\s*$", markdown, re.MULTILINE)
    main = markdown[:appendix.start()] if appendix else markdown
    grouped: dict[str, list[str]] = {}
    for table in _publication_rule_tables(main):
        id_col, result_col, basis_col = (table.columns[key] for key in ("rule_id", "result", "basis"))
        for row in table.rows:
            if max(id_col, result_col, basis_col) >= len(row.cells):
                continue
            rule = clean_cell(row.cells[id_col])
            if known_rules and rule not in known_rules:
                continue
            if clean_cell(row.cells[result_col]) != "待复核":
                continue
            reason = clean_cell(row.cells[basis_col]) or language["summary_generic_review_reason"]
            if reason in {"模型未提供此规则结论", "证据不足", "待人工复核"}:
                reason = language["summary_generic_review_reason"]
            grouped.setdefault(reason.rstrip("。"), []).append(rule)
    return [("待复核", f"{'、'.join(rules)}：{reason}。") for reason, rules in grouped.items()]


def _pending_finding_details(markdown: str, finding_ids: set[str], language: dict) -> list[str]:
    """Return presentation-safe canonical detail blocks for pending findings."""
    if not finding_ids:
        return []
    pattern = re.compile(rf"^###\s+({FINDING_ID_PATTERN})(?![A-Za-z0-9-]).*?(?=^###\s+|^##\s+|\Z)",
                         re.MULTILINE | re.DOTALL)
    result: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(markdown):
        finding_id = match.group(1)
        if finding_id not in finding_ids or finding_id in seen:
            continue
        seen.add(finding_id)
        block = []
        for line in match.group(0).rstrip().splitlines():
            if any(re.match(rf"^\s*[-*]\s+\*\*{re.escape(label)}\*\*[：:]", line)
                   for label in language["internal_field_labels"]):
                continue
            block.append(_display_basis_item(line, language))
        result.extend(["", *block])
    return result


def _existing_pending_reasons(markdown: str, language: dict) -> list[str]:
    """Preserve pending explanations before the canonical finding detail blocks."""
    appendix = re.search(r"^#\s+" + re.escape(language["original_appendix_heading"]) + r"\s*$",
                         markdown, re.MULTILINE)
    main = markdown[:appendix.start()] if appendix else markdown
    for match in re.finditer(r"^##\s+([^\n]+)(.*?)(?=^##\s+|\Z)", main, re.MULTILINE | re.DOTALL):
        title = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", match.group(1).strip())
        if title != language["summary_pending_section_title"]:
            continue
        reasons = []
        current: list[str] = []
        def flush() -> None:
            if current:
                reasons.append(_display_basis_item(" ".join(current), language))
                current.clear()

        for line in match.group(2).splitlines():
            if re.match(r"^###\s+", line):
                break
            if not line.strip():
                flush()
                continue
            bullet = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$", line)
            if bullet:
                flush()
            reason = bullet.group(1).strip() if bullet else line.strip()
            if (any(re.match(rf"{re.escape(label)}[：:]", reason)
                        for label in language["pending_detail_line_labels"]) or
                    reason == language["summary_no_pending_text"] or
                    any(re.match(rf"\*\*{re.escape(label)}\**[：:]", reason)
                        for label in language["internal_field_labels"])):
                continue
            if reason and reason not in language["pending_empty_aliases"]:
                current.append(reason)
        flush()
        return list(dict.fromkeys(reasons))
    return []


def _has_usable_coverage_table(lines: list[str], language: dict) -> bool:
    titles = [re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", match.group(1).strip())
              for line in lines if (match := re.match(r"^##\s+(.*)$", line))]
    if not any(title in {"审核结论", "总评"} for title in titles):
        return False
    if not any(title in {"问题清单", "已确认问题"} for title in titles):
        return False
    statuses = {
        "通过", "不通过", "待复核", "证据不足", "不适用", "不适用（NA）", "NA",
        "发现问题", "未发现问题", "证据不足（待复核）", "未执行审核",
    }
    for table in _publication_rule_tables("\n".join(lines)):
        id_col, result_col = table.columns["rule_id"], table.columns["result"]
        for row in table.rows:
            if max(id_col, result_col) >= len(row.cells):
                continue
            result = clean_cell(row.cells[result_col])
            if result in statuses or any(result.startswith(status + "（") for status in statuses):
                return True
    return False


def _publication_rule_tables(markdown: str):
    """Exclude finding-disposition tables from structurally discovered rule matrices."""
    return sorted(find_rule_tables(markdown), key=lambda table: not table.full_report)


def _coverage_section_index(lines: list[str]) -> int:
    """Locate the heading that owns the first structurally recognized rule table."""
    markdown = "\n".join(lines)
    table = next(iter(_publication_rule_tables(markdown)), None)
    if table is None:
        return len(lines)
    table_line = markdown.count("\n", 0, table.start)
    return next((pos for pos in range(table_line, -1, -1)
                 if re.match(r"^##\s+", lines[pos])), table_line)


def _consolidate_redundant_sections(markdown: str, language: dict) -> str:
    """Merge supported structural reasons into coverage and remove redundant sections."""
    lines = markdown.splitlines()
    appendix_start = next((pos for pos, line in enumerate(lines)
                           if line.strip() == f"# {language['original_appendix_heading']}"
                           or re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", line)), len(lines))
    sections: list[tuple[int, int, str, list[str]]] = []
    for index, line in enumerate(lines[:appendix_start]):
        match = re.match(r"^##\s+(.*)$", line)
        if not match:
            continue
        title = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", match.group(1).strip())
        if title not in set(language["structural_section_headings"] + language["record_headings"]
                            + language["not_applicable_headings"]):
            continue
        end = next((pos for pos in range(index + 1, appendix_start)
                    if re.match(r"^#{1,2}\s+", lines[pos])), appendix_start)
        sections.append((index, end, title, lines[index + 1:end]))

    main_markdown = "\n".join(lines[:appendix_start])
    coverage_table = next(iter(_publication_rule_tables(main_markdown)), None)
    coverage = None
    if coverage_table:
        table_line = main_markdown.count("\n", 0, coverage_table.start)
        start = next((pos for pos in range(table_line, -1, -1)
                      if re.match(r"^##\s+", lines[pos])), None)
        if start is not None:
            end = next((pos for pos in range(start + 1, appendix_start)
                        if re.match(r"^##\s+", lines[pos])), appendix_start)
            coverage = (start, end)
    has_catchall = any(line.strip() == language["legacy_catchall_heading"] for line in lines[:appendix_start])
    if not sections and not has_catchall:
        return markdown
    if coverage is None:
        return markdown

    coverage_start, coverage_end = coverage
    coverage_lines = lines[coverage_start:coverage_end]
    rule_index = coverage_table.columns["rule_id"]
    evidence_index = coverage_table.columns["basis"]
    rule_rows: dict[str, tuple[int, list[str]]] = {}
    for row in coverage_table.rows:
        row_pos = main_markdown.count("\n", 0, row.start) - coverage_start
        cells = list(row.cells)
        if len(cells) > max(rule_index, evidence_index):
            rule_rows[clean_cell(cells[rule_index])] = (row_pos, cells)

    def find_rule_ids(text: str) -> list[str]:
        return [rule for rule in rule_rows if re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(rule)}(?![A-Za-z0-9_-])", text
        )]

    additions: dict[str, list[str]] = {}
    def add_detail(text: str, rules: list[str]) -> None:
        if not text.strip():
            return
        valid_rules = list(dict.fromkeys(rule for rule in rules if rule in rule_rows))
        if valid_rules:
            for rule in valid_rules:
                additions.setdefault(rule, []).append(text.strip())
    for _, _, title, body in sections:
        rows: list[list[str]] = []
        index = 0
        prose: list[str] = []
        while index < len(body):
            if not body[index].lstrip().startswith("|"):
                if body[index].strip():
                    prose.append(body[index].strip())
                index += 1
                continue
            table: list[str] = []
            while index < len(body) and body[index].lstrip().startswith("|"):
                table.append(body[index])
                index += 1
            if len(table) < 2:
                continue
            headers = _table_cells(table[0])
            for row in table[2:]:
                cells = _table_cells(row)
                if len(cells) == len(headers):
                    rows.append([f"{headers[col]}：{value}" for col, value in enumerate(cells)])
        if title in set(language["structural_section_headings"]):
            for row in rows:
                cells = dict(item.split("：", 1) for item in row if "：" in item)
                content = cells.get("缺失内容", "").strip()
                if (content in language["structural_empty_values"] or any(
                        re.match(pattern, content) for pattern in language["structural_empty_patterns"])):
                    continue
                location = cells.get("位置/表现", "").strip()
                impact = cells.get("说明", "").strip()
                detail = f"缺失内容“{content}”"
                if location:
                    detail += f"；位置/表现：{location}"
                if impact:
                    detail += f"；影响/限制：{impact}"
                for rule in find_rule_ids(cells.get("影响的规则", "")):
                    add_detail(detail, [rule])
            for note in prose:
                for rule in find_rule_ids(note):
                    add_detail(note, [rule])
            continue

        if title in set(language["not_applicable_headings"]):
            for row in rows:
                cells = dict(item.split("：", 1) for item in row if "：" in item)
                rule = cells.get("规则号", cells.get("规则", "")).strip()
                if not rule:
                    rule = next((value.strip() for value in cells.values()
                                 if value.strip() in rule_rows), "")
                reason = cells.get("不适用理由", cells.get("不适用原因", "")).strip()
                row_data = rule_rows.get(rule)
                if not row_data or not reason:
                    continue
                _, coverage_cells = row_data
                existing = coverage_cells[evidence_index].strip()
                if not existing or existing in language["coverage_empty_values"]:
                    additions.setdefault(rule, []).append(reason)

    for rule, details in additions.items():
        row_pos, cells = rule_rows[rule]
        existing = cells[evidence_index]
        for detail in dict.fromkeys(details):
            if rule in {item for existing_detail in details for item in find_rule_ids(existing_detail)} and detail in existing:
                continue
            if detail not in existing:
                existing = f"{existing}；{detail}" if existing else detail
        cells[evidence_index] = existing
        coverage_lines[row_pos] = _table_row(cells)
    # Remove catch-all notes emitted by an earlier presentation version.
    catchall_start = next((pos for pos, line in enumerate(coverage_lines)
                           if line.strip() == language["legacy_catchall_heading"]), None)
    if catchall_start is not None:
        catchall_end = catchall_start + 1
        while catchall_end < len(coverage_lines) and (coverage_lines[catchall_end].startswith("- ")
                                                       or not coverage_lines[catchall_end].strip()):
            catchall_end += 1
        del coverage_lines[catchall_start:catchall_end]

    rewritten = lines[:coverage_start] + coverage_lines + lines[coverage_end:]
    remove = [(start, end) for start, end, _, _ in sections]
    for start, end in reversed(remove):
        if start < coverage_start:
            del rewritten[start:end]
        elif start >= coverage_end:
            start += len(coverage_lines) - (coverage_end - coverage_start)
            end += len(coverage_lines) - (coverage_end - coverage_start)
            del rewritten[start:end]
    return "\n".join(rewritten)


def _display_basis_item(value: str, language: dict) -> str:
    """Apply configured customer-language replacements to generated basis text."""
    for old, new in language["phrase_replacements"].items():
        value = value.replace(old, new)
    return INTERNAL_EVIDENCE_ID_RE.sub("", value)


_FILENAME_DATE_PREFIX_RE = re.compile(r"^[\s【\[（(]*\d{6,8}[\]】）)\s\-_]*")
_FILENAME_REPORT_NO_PATTERNS = (
    re.compile(r"^([A-Z]{2,8}\d{5,14}[A-Z0-9]{0,6})(?=$|[\s\-_#（(【\[]|[\u4e00-\u9fff])"),
    re.compile(r"\b(GDTS[A-Z]\d{5,14}[A-Z0-9]{0,6})\b"),
    re.compile(r"\b(RPT-\d{4}-\d{3,6}[A-Za-z]?)\b"),
    re.compile(r"\b(JC-\d{4}-\d{5,9}[A-Za-z]?)\b"),
    re.compile(r"\b([A-Z]{2,5}-\d{4}-\d{4,8}[A-Za-z]?)\b"),
)


def _infer_report_no_from_filename(file_name: str) -> str:
    raw = str(file_name or "").strip().strip("`")
    if not raw or raw == "report":
        return ""
    base = raw.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    cleaned = _FILENAME_DATE_PREFIX_RE.sub("", stem).strip()
    if not cleaned:
        return ""
    for pattern in _FILENAME_REPORT_NO_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            cand = match.group(1).strip(" -_/")
            if cand and not cand.upper().startswith(("GDTS-RD-", "GDTS-TR-")):
                return cand
    return ""


def _identity_values(text: str, language: dict) -> dict[str, str]:
    """Extract the file name and report number shown inline near the report title."""
    labels = list(language["metadata_labels"])
    values = {}
    for label in labels:
        following = "|".join(re.escape(item) for item in labels if item != label)
        end = rf"(?=\s+(?:\*\*)?(?:{following})(?:\*\*)?[：:]|$)" if following else "$"
        match = re.search(rf"(?:\*\*)?{re.escape(label)}(?:\*\*)?[：:]\s*(.+?){end}", text)
        if match:
            value = match.group(1).strip(" \t　")
            wrapped = re.fullmatch(r"`([^`]+)`", value)
            values[label] = wrapped.group(1) if wrapped else value
    return values


def _identity_only(text: str, language: dict) -> bool:
    """Return whether a paragraph contains only the configured identity fields."""
    values = _identity_values(text, language)
    return all(label in values for label in language["metadata_order"])


def _clean_narrative(text: str, language: dict) -> str | None:
    """Clean prose and return None only for explicitly identified orchestration text."""
    stripped = text.strip()
    if stripped.strip("*") in language.get("presentation_only_headings", []):
        return None
    if stripped.startswith(language["appendix_note_prefix"]):
        return language["appendix_note_replacement"]
    if any(stripped.startswith(prefix) for prefix in language["orchestration_prefixes"]):
        return None
    sentences = re.split(r"(?<=[。；])", stripped)
    sentences = [sentence for sentence in sentences if not any(
        re.search(pattern, sentence.strip().rstrip("。；"))
        for pattern in language["orchestration_quote_sentences"]
    )]
    stripped = "".join(sentences).strip()
    if not stripped:
        return None
    if any(re.search(pattern, stripped) for pattern in language["orchestration_patterns"]):
        return None
    for old, new in language["label_replacements"].items():
        stripped = re.sub(rf"^(\*\*){re.escape(old)}(\*\*\s*[:：])", rf"\g<1>{new}\g<2>", stripped)
    for old, new in language["phrase_replacements"].items():
        stripped = stripped.replace(old, new)
    if stripped.startswith(("**总评：", "**审核结论**", "**审核结论：")):
        for old, new in language["verdict_replacements"].items():
            stripped = stripped.replace(old, new)
    if stripped.startswith("**最终处置**"):
        for old, new in language["final_disposition_replacements"].items():
            stripped = stripped.replace(old, new)
    # Remove redundant internal pending/withdrawn counts from customer conclusion prose
    clean_conclusion_match = re.fullmatch(
        r"经核实成立的问题\s*(\d+)\s*项[；;，,]\s*待复核问题\s*\d+\s*项(?:[、,，]\s*待复核规则\s*\d+\s*条)?(?:[；;，,]\s*撤回\s*\d+\s*项)?[。.]?\s*(?:仍有已确认的问题[，,]\s*总评为(不通过)|总评[：:]?\s*(不通过|通过))[。.]?",
        stripped,
    )
    if clean_conclusion_match:
        total_n = int(clean_conclusion_match.group(1))
        final_v = clean_conclusion_match.group(2) or clean_conclusion_match.group(3) or ("不通过" if total_n else "通过")
        if total_n > 0:
            return f"共发现问题 {total_n} 项，请结合问题详情按严重/主要（重点）与次要（一般）等级逐项人工核实。总评：{final_v}。"
        return f"未发现明确问题。总评：{final_v}。"
    stripped = re.sub(r"[；;，,]\s*待复核问题\s*\d+\s*项(?:[、,，]\s*待复核规则\s*\d+\s*条)?", "", stripped)
    stripped = re.sub(r"[；;，,]\s*待复核规则\s*\d+\s*条", "", stripped)
    stripped = re.sub(r"[；;，,]\s*撤回\s*\d+\s*项", "", stripped)
    return stripped


def prepare_publication_markdown(markdown: str) -> str:
    """Prepare Markdown for display, preserving raw source content.

    Args:
        markdown: Original audit Markdown to filter for presentation.

    Returns:
        A display-only Markdown string; the input string is never modified.
    """
    language = _language()
    publication_source = _consolidate_redundant_sections(markdown, language)
    lines = publication_source.splitlines()
    complete_report = False
    batch_heading = next((pos for pos, item in enumerate(lines)
                          if re.match(r"^##\s+.*批量审核汇总", item)), None)
    single_batch = False
    if batch_heading is not None:
        batch_end = next((pos for pos in range(batch_heading + 1, len(lines))
                          if re.match(r"^#{1,2}\s+", lines[pos])), len(lines))
        batch_rows = [item for item in lines[batch_heading:batch_end]
                      if item.lstrip().startswith("|") and "---" not in item]
        single_batch = len(batch_rows) == 2
    appendix_index = next((pos for pos, item in enumerate(lines)
                           if item.strip() == f"# {language['original_appendix_heading']}"), None)
    if appendix_index is None:
        appendix_index = next((pos for pos, item in enumerate(lines)
                               if re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", item)), None)
    main_lines = lines[:appendix_index] if appendix_index is not None else lines
    complete_report = _has_usable_coverage_table(main_lines, language)
    main_text = "\n".join(lines[:appendix_index]) if appendix_index is not None else publication_source
    main_fids = set(re.findall(r"^###\s+(F-[A-Za-z0-9-]+)\b", main_text, re.MULTILINE))
    withdrawn_fids = _explicit_withdrawn_fids(main_text)
    (
        confirmed_by_rule,
        pending_finding_ids,
        excluded_finding_ids,
        pending_reasons_by_rule,
        unscoped_pending_reasons,
        fid_to_rule,
    ) = _collect_finding_metadata(main_text, language, withdrawn_fids)
    hidden_fids = withdrawn_fids | excluded_finding_ids | (pending_finding_ids if complete_report else set())

    known_table_rules: set[str] = set()
    for rule_table in _publication_rule_tables(main_text):
        id_col = rule_table.columns["rule_id"]
        for row in rule_table.rows:
            if id_col < len(row.cells):
                known_table_rules.add(clean_cell(row.cells[id_col]))

    unattached_pending: list[str] = []
    for existing_item in _existing_pending_reasons(markdown, language):
        cleaned_item = _display_basis_item(existing_item, language).strip()
        if (not cleaned_item
                or cleaned_item == language["summary_no_pending_text"]
                or cleaned_item in language["pending_empty_aliases"]
                or cleaned_item.startswith("以下规则因证据不足")):
            continue
        fid_prefix = re.match(
            rf"^({FINDING_ID_PATTERN})（([^，,）]+)(?:[，,][^）]*)?）[：:]\s*(.+)$",
            cleaned_item,
        )
        if fid_prefix and fid_prefix.group(2).strip() in known_table_rules:
            rule_key = fid_prefix.group(2).strip()
            pending_reasons_by_rule.setdefault(rule_key, []).append(
                (fid_prefix.group(1), cleaned_item, fid_prefix.group(3).strip().rstrip("。；; "))
            )
            continue
        bold_rule_prefix = re.match(
            r"^(?:\d+\.\s*)?\*\*([A-Za-z][A-Za-z0-9_-]*(?:、[A-Za-z][A-Za-z0-9_-]*)*)[^*]*\*\*[：:]\s*(.+)$",
            cleaned_item,
        )
        rule_prefix = bold_rule_prefix or re.match(
            r"^(?:\d+\.\s*)?([A-Za-z][A-Za-z0-9_-]*(?:、[A-Za-z][A-Za-z0-9_-]*)*)"
            r"(?:\s+[^：:（(]+(?:[（(][^）)]*[）)])?)?[：:]\s*(.+)$",
            cleaned_item,
        )
        if rule_prefix:
            matched_rules = [token.strip() for token in rule_prefix.group(1).split("、") if token.strip()]
            if matched_rules and all(token in known_table_rules for token in matched_rules):
                body_text = rule_prefix.group(2).strip()
                for rule_key in matched_rules:
                    pending_reasons_by_rule.setdefault(rule_key, []).append(
                        ("", body_text, body_text.rstrip("。；; "))
                    )
                continue
        mentioned_fids = re.findall(rf"(?<![A-Za-z0-9-])({FINDING_ID_PATTERN})(?![A-Za-z0-9-])", cleaned_item)
        matched_fid_rules = [fid_to_rule[fid] for fid in mentioned_fids if fid_to_rule.get(fid) in known_table_rules]
        if matched_fid_rules:
            for rule_key in dict.fromkeys(matched_fid_rules):
                pending_reasons_by_rule.setdefault(rule_key, []).append(
                    (mentioned_fids[0], cleaned_item, cleaned_item.rstrip("。；; "))
                )
            continue
        unattached_pending.append(cleaned_item)

    appendix_fallback: list[str] = []
    fallback_fids: set[str] = set()
    if appendix_index is not None:
        appendix_lines = lines[appendix_index + 1:]
        for pos, item in enumerate(appendix_lines):
            match = re.match(r"^###\s+(F-[A-Za-z0-9-]+)\b", item)
            if (not match or match.group(1) in main_fids or match.group(1) in hidden_fids
                    or match.group(1) in fallback_fids):
                continue
            end = next((offset for offset in range(pos + 1, len(appendix_lines))
                        if re.match(r"^#{1,6}\s+", appendix_lines[offset])
                        or re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", appendix_lines[offset])), len(appendix_lines))
            appendix_fallback.extend(appendix_lines[pos:end])
            fallback_fids.add(match.group(1))
        for pos, item in enumerate(lines[appendix_index:], start=appendix_index):
            marker = re.match(r"^\*\*分项问题复核：\s*(F-[A-Za-z0-9-]+)", item)
            if (not marker or marker.group(1) in main_fids or marker.group(1) in hidden_fids
                    or marker.group(1) in fallback_fids):
                continue
            end = next((offset for offset in range(pos + 1, len(lines))
                        if re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", lines[offset])
                        or re.match(r"^#{1,6}\s+", lines[offset])), len(lines))
            appendix_fallback.extend(lines[pos:end])
            fallback_fids.add(marker.group(1))
    output: list[str] = []
    consumed_pending_rules: set[str] = set()
    index = 0
    in_original_appendix = False
    in_audit_record = False
    inline_metadata: dict[str, str] = {}
    object_metadata: dict[str, str] = {}
    main_section_number = 0
    section_number_map: dict[str, str] = {}
    after_title = False
    identity_displayed = any(
        re.match(rf"^\*\*{re.escape(label)}\*\*[：:]", item.strip())
        for item in lines[:30]
        for label in language["metadata_order"]
    )
    in_identity_section = False
    scan_lines = lines[:appendix_index] if appendix_index is not None else lines
    for source_line in scan_lines:
        heading_match = re.match(r"^(#{1,6})\s+(.*)$", source_line)
        if heading_match and len(heading_match.group(1)) == 1:
            after_title = True
            continue
        if not after_title:
            continue
        if heading_match and len(heading_match.group(1)) == 2:
            heading_title = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", heading_match.group(2).strip())
            if heading_title == language["audit_object_heading"]:
                in_identity_section = True
            elif in_identity_section:
                break
        inline_metadata.update(_identity_values(source_line, language))
        if in_identity_section and source_line.lstrip().startswith("|"):
            cells = [cell.strip() for cell in source_line.strip().strip("|").split("|")]
            key = cells[0].strip("` ") if cells else ""
            if len(cells) > 1 and key in language["metadata_labels"]:
                value = cells[1]
                if key == language["metadata_order"][0]:
                    filename = re.match(r"\s*`([^`]+)`", value)
                    value = filename.group(1) if filename else value
                object_metadata[key] = value
    metadata = {**inline_metadata, **object_metadata}
    if language["metadata_order"][0] in object_metadata:
        metadata[language["metadata_order"][0]] = object_metadata[language["metadata_order"][0]]
    report_no_key = language["metadata_order"][1] if len(language["metadata_order"]) > 1 else "报告编号"
    raw_report_no = str(metadata.get(report_no_key) or "").strip()
    if raw_report_no in {"", "—", "-", "未提供", "无", "N/A"}:
        inferred_no = _infer_report_no_from_filename(str(metadata.get(language["metadata_order"][0]) or ""))
        if inferred_no:
            metadata[report_no_key] = inferred_no
            raw_report_no = inferred_no
    valid_report_no = raw_report_no if raw_report_no not in {"", "—", "-", "未提供", "无", "N/A"} else ""
    while index < len(lines):
        line = lines[index]
        if appendix_index is not None and index == appendix_index:
            if appendix_fallback:
                output.extend(["", *appendix_fallback])
            break
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            title = heading.group(2)
            detail_match = re.match(r"^(F-[A-Za-z0-9-]+)\b", title.strip())
            if detail_match and detail_match.group(1) in hidden_fids:
                index += 1
                while index < len(lines) and not re.match(r"^#{1,3}\s+", lines[index]):
                    index += 1
                continue
            if (heading.group(1) == "#"
                    and title.strip() == language["original_appendix_heading"]):
                # Project/model appendices remain in raw artifacts, not in the customer document.
                if appendix_fallback:
                    output.extend(["", *appendix_fallback])
                break
            if in_original_appendix:
                output.append(line)
                index += 1
                continue
            normalized_title = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", title.strip())
            if heading.group(1) == "##" and normalized_title == language["audit_object_heading"]:
                index += 1
                while index < len(lines) and not re.match(r"^#{1,2}\s+", lines[index]):
                    index += 1
                continue
            omitted_headings = (language["omitted_section_headings"] if complete_report
                                else language.get("partial_omitted_section_headings", []))
            omitted_title = (normalized_title in omitted_headings
                             or (complete_report and any(normalized_title.startswith(prefix)
                                                         for prefix in ("补充观察", "批量审核汇总"))))
            if heading.group(1) == "##" and omitted_title:
                index += 1
                while index < len(lines) and not re.match(r"^#{1,2}\s+", lines[index]):
                    if normalized_title == "流程状态" and lines[index].strip().startswith(("**总评：", "**审核结论")):
                        break
                    index += 1
                continue
            if (heading.group(1) == "##"
                    and normalized_title == language["summary_pending_section_title"]):
                index += 1
                while index < len(lines) and not re.match(r"^#{1,2}\s+", lines[index]):
                    index += 1
                continue
            if heading.group(1) == "###" and normalized_title == "问题总表":
                index += 1
                continue
            if heading.group(1) == "###" and normalized_title in set(language.get("presentation_only_headings", [])):
                index += 1
                while index < len(lines) and not re.match(r"^#{1,3}\s+", lines[index]):
                    index += 1
                continue
            if (not complete_report and heading.group(1) == "##"
                    and normalized_title.startswith("批量审核汇总") and single_batch):
                index += 1
                while index < len(lines) and not re.match(r"^#{1,2}\s+", lines[index]):
                    index += 1
                continue
            display_title = language["heading_replacements"].get(normalized_title, normalized_title)
            if not complete_report and normalized_title == "问题清单":
                display_title = normalized_title
            number_prefix = re.match(r"^(\d+)\.\s*", title)
            nested_prefix = re.match(r"^(\d+)\.(\d+)\s+", title)
            if heading.group(1) == "##" and number_prefix:
                main_section_number += 1
                section_number_map[number_prefix.group(1)] = str(main_section_number)
                title = f"{main_section_number}. {display_title}"
            elif nested_prefix and nested_prefix.group(1) in section_number_map and not in_original_appendix:
                title = f"{section_number_map[nested_prefix.group(1)]}.{nested_prefix.group(2)} {display_title}"
            else:
                title = display_title
                if heading.group(1) == "#" and valid_report_no and display_title == "检测报告审核报告":
                    title = f"{valid_report_no}审核报告"
            in_audit_record = heading.group(1) == "##" and language["record_heading"] in normalized_title
            output.append(f"{heading.group(1)} {title}")
            if heading.group(1) == "#" and not identity_displayed:
                for key in language["metadata_order"]:
                    if key in metadata:
                        output.extend(["", f"**{language['metadata_labels'][key]}**：{metadata[key]}", ""])
                identity_displayed = True
            if heading.group(1) == "#" and heading.group(2).strip() == language["original_appendix_heading"]:
                in_original_appendix = True
            index += 1
            continue
        fence_match = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence_match:
            fence = fence_match.group(1)
            output.append(line)
            index += 1
            while index < len(lines):
                output.append(lines[index])
                closing = bool(re.match(rf"^\s*{re.escape(fence[0])}{{{len(fence)},}}\s*$", lines[index]))
                index += 1
                if closing:
                    break
            continue
        if line.lstrip().startswith("|"):
            table_lines = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                table_lines.append(lines[index])
                index += 1
            if in_original_appendix:
                output.extend(table_lines)
                continue
            header_cells = _table_cells(table_lines[0])
            if "规则来源" in header_cells:
                source_index = header_cells.index("规则来源")
                table_lines = [
                    _table_row([cell for pos, cell in enumerate(_table_cells(row)) if pos != source_index])
                    for row in table_lines
                ]
                header_cells = _table_cells(table_lines[0])
            if {"原候选编号", "最终问题编号"}.issubset(header_cells):
                # Candidate disposition is internal history; canonical details follow below.
                continue
            is_disposition_table = "复核结果" in header_cells and (
                any(label in header_cells for label in ("问题摘要", "问题标题"))
                or (complete_report and any(
                    label in header_cells for label in ("问题编号", "序号/FID", "FID", "问题ID")
                ))
            )
            if is_disposition_table:
                result_index = header_cells.index("复核结果")
                reason_index = next(
                    (header_cells.index(label) for label in ("理由/依据", "判定依据", "复核依据", "复核理由")
                     if label in header_cells),
                    None,
                )
                filtered = [table_lines[0], table_lines[1]]
                for row in table_lines[2:]:
                    cells = _table_cells(row)
                    if len(cells) != len(header_cells):
                        raise ValueError("A report table has mismatched header and cell counts")
                    reason_text = cells[reason_index] if reason_index is not None and reason_index < len(cells) else ""
                    if _is_confirmed_decision(cells[result_index], reason_text):
                        filtered.append(row)
                if len(filtered) <= 2:
                    continue
                table_lines = filtered
            parsed_rule_table = next(iter(find_rule_tables("\n".join(table_lines))), None)
            if parsed_rule_table is not None:
                cols = parsed_rule_table.columns
                if {"rule_id", "item", "severity", "result", "basis"}.issubset(cols):
                    projected = [
                        "| 规则号 | 检查项 | 等级 | 检查结果 | 关联问题 | 检查说明 |",
                        "| --- | --- | --- | --- | --- | --- |",
                    ]
                    related_col = cols.get("related_findings")
                    for row in table_lines[2:]:
                        cells = _table_cells(row)
                        if len(cells) <= max(cols["rule_id"], cols["item"], cols["severity"], cols["result"], cols["basis"]):
                            projected.append(_display_basis_item(row, language))
                            continue
                        rule_id = clean_cell(cells[cols["rule_id"]])
                        item_text = _display_basis_item(
                            SOURCE_SUFFIX_RE.sub("", cells[cols["item"]]).strip(),
                            language,
                        )
                        severity = cells[cols["severity"]].strip()
                        display_result = _display_rule_result(cells[cols["result"]])
                        is_pending_row = display_result == "证据不足"
                        related_ids = list(confirmed_by_rule.get(rule_id, []))
                        if display_result == "发现问题":
                            if not related_ids and related_col is not None and related_col < len(cells):
                                related_ids = [
                                    fid for fid in re.findall(
                                        rf"(?<![A-Za-z0-9-])({FINDING_ID_PATTERN})(?![A-Za-z0-9-])",
                                        cells[related_col],
                                    )
                                    if fid not in hidden_fids
                                ]
                            related_cell = "、".join(dict.fromkeys(related_ids)) if related_ids else "无"
                        else:
                            related_cell = "无"
                        extra_pending = pending_reasons_by_rule.get(rule_id, [])
                        if is_pending_row or extra_pending:
                            basis_cell = _merge_pending_reasons(
                                cells[cols["basis"]], extra_pending, language,
                                is_pending_row=is_pending_row, append_suggestion=is_pending_row,
                            )
                            consumed_pending_rules.add(rule_id)
                        else:
                            basis_cell = _display_basis_item(cells[cols["basis"]], language).strip()
                        projected.append(
                            _table_row([rule_id, item_text, severity, display_result, related_cell, basis_cell])
                        )
                    output.extend(projected)
                    continue
                # Minimal rule table (e.g. 3-column legacy/test fixture): fold pending reasons into basis.
                id_col, result_col, basis_col = cols["rule_id"], cols["result"], cols["basis"]
                minimal_placeholders = {"", "无", "—", "-", "待复核", "证据不足", "模型未提供此规则结论", "待人工复核"}
                for row_number, row in enumerate(table_lines):
                    if row_number == 0:
                        for old, new in language["table_header_replacements"].items():
                            row = re.sub(rf"(?<=\|)([ \t]*){re.escape(old)}([ \t]*)(?=\|)", rf"\g<1>{new}\g<2>", row)
                        output.append(_display_basis_item(row, language))
                        continue
                    if row_number == 1:
                        output.append(row)
                        continue
                    cells = _table_cells(row)
                    if len(cells) > max(id_col, result_col, basis_col):
                        rule_id = clean_cell(cells[id_col])
                        is_pending_row = clean_cell(cells[result_col]).startswith(("待复核", "证据不足"))
                        extra_pending = pending_reasons_by_rule.get(rule_id, [])
                        if extra_pending or (is_pending_row and clean_cell(cells[basis_col]) in minimal_placeholders):
                            cells[basis_col] = _merge_pending_reasons(
                                cells[basis_col], extra_pending, language, is_pending_row=is_pending_row,
                            )
                            consumed_pending_rules.add(rule_id)
                            row = _table_row(cells)
                    output.append(_display_basis_item(row, language))
                continue
            if in_audit_record:
                table_lines = [row for row in table_lines if not any(
                    re.match(rf"^\|\s*{re.escape(label)}\s*\|", row)
                    for label in language["record_rows_to_remove"]
                )]
            source_clean_indices = [
                col_pos for col_pos, cell in enumerate(header_cells)
                if cell in {"规则名称", "检查项"}
            ]
            for row_number, row in enumerate(table_lines):
                if row_number == 0:
                    for old, new in language["table_header_replacements"].items():
                        row = re.sub(rf"(?<=\|)([ \t]*){re.escape(old)}([ \t]*)(?=\|)", rf"\g<1>{new}\g<2>", row)
                if row_number > 1 and source_clean_indices:
                    cells = _table_cells(row)
                    for source_index in source_clean_indices:
                        if source_index < len(cells):
                            cells[source_index] = SOURCE_SUFFIX_RE.sub("", cells[source_index]).strip()
                    row = _table_row(cells)
                output.append(_display_basis_item(row, language))
            continue
        if line.lstrip().startswith(">"):
            quote_lines = []
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quote_lines.append(lines[index])
                index += 1
            quote_groups: list[list[str]] = []
            group: list[str] = []
            for quote_line in quote_lines:
                if quote_line.lstrip()[1:].strip():
                    group.append(quote_line)
                else:
                    if group:
                        quote_groups.append(group)
                        group = []
                    quote_groups.append([quote_line])
            if group:
                quote_groups.append(group)
            for quote_group in quote_groups:
                if len(quote_group) == 1 and not quote_group[0].lstrip()[1:].strip():
                    output.extend(quote_group)
                    continue
                quote_text = " ".join(quote_line.lstrip()[1:].lstrip() for quote_line in quote_group)
                clean = quote_text
                if not in_original_appendix:
                    sentences = re.split(r"(?<=[。；])", clean)
                    sentences = [sentence for sentence in sentences if not any(
                        re.search(pattern, sentence.strip().rstrip("。；"))
                        for pattern in language["orchestration_quote_sentences"]
                    )]
                    clean = "".join(sentences).strip()
                    if any(re.search(pattern, clean) for pattern in language["orchestration_patterns"]):
                        clean = ""
                if clean == quote_text:
                    output.extend(quote_group)
                elif clean:
                    output.append(f"> {clean}")
            continue
        if any(re.match(rf"^\s*-\s+\*\*{re.escape(label)}\*\*[：:]", line)
               for label in language["internal_field_labels"]):
            index += 1
            continue
        if re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", line) or IMAGE_RE.match(line.strip()) or line.startswith(("  ", "\t")):
            output.append(_display_basis_item(line, language))
            index += 1
            continue
        if not line.strip():
            output.append(line)
            index += 1
            continue
        paragraph = [line.strip()]
        index += 1
        while index < len(lines) and lines[index].strip() and not re.match(r"^(#{1,6})\s+", lines[index]) and not lines[index].lstrip().startswith(("|", ">", "```", "~~~")) and not re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", lines[index]) and not lines[index].startswith(("  ", "\t")) and not IMAGE_RE.match(lines[index].strip()):
            paragraph.append(lines[index].strip())
            index += 1
        paragraph_text = " ".join(paragraph)
        if metadata.get(language["metadata_order"][0]) and "文件名：未提供" in paragraph_text:
            paragraph_text = re.sub(r"文件名：未提供[^　 ]*", "", paragraph_text).strip()
        if _identity_only(paragraph_text, language) or paragraph_text.strip("*").strip() in {"问题总表", "问题总览"}:
            continue
        if in_original_appendix:
            clean = None if any(paragraph_text.startswith(prefix) for prefix in language["appendix_internal_prefixes"]) else paragraph_text
        else:
            clean = _clean_narrative(paragraph_text, language)
        if clean:
            output.append(clean)

    # Clean up Section 2 ("已确认问题" / "问题清单") when no confirmed findings remain.
    sec2_start = next(
        (pos for pos, item in enumerate(output)
         if (m := re.match(r"^##\s+(?:\d+\.\s*)?(.+)$", item))
         and m.group(1).strip() in {"已确认问题", "问题清单"}),
        None,
    )
    if sec2_start is not None:
        sec2_end = next(
            (pos for pos in range(sec2_start + 1, len(output)) if re.match(r"^#{1,2}\s+", output[pos])),
            len(output),
        )
        sec2_body = output[sec2_start + 1:sec2_end]
        has_confirmed_content = any(
            re.match(rf"^###\s+{FINDING_ID_PATTERN}\b", item) or item.lstrip().startswith("|")
            for item in sec2_body
        )
        if not has_confirmed_content:
            filtered_body = [
                item for item in sec2_body
                if item.strip().strip("#* ").strip() not in {"问题详情", "问题总表", "问题总览", "问题复核处置"}
            ]
            if not any(item.strip() for item in filtered_body):
                filtered_body = ["", language["no_confirmed_findings_text"], ""]
            output[sec2_start + 1:sec2_end] = filtered_body

    # Fold any unattached/unconsumed pending explanations into Section 3 ("检查详情")
    # without introducing a separate top-level pending section.
    remaining_pending: list[str] = []
    seen_pending_keys: set[str] = set()
    output_text = "\n".join(output)

    def _add_remaining(note: str) -> None:
        clean_note = _display_basis_item(note, language).strip()
        key = clean_note.lstrip("-* ").rstrip("。；; ")
        if not key or key in seen_pending_keys or key in output_text:
            return
        seen_pending_keys.add(key)
        remaining_pending.append(clean_note)

    for rule_id, items in pending_reasons_by_rule.items():
        if rule_id in consumed_pending_rules:
            continue
        for _, display_note, _ in items:
            _add_remaining(display_note)
    for note in unscoped_pending_reasons:
        _add_remaining(note)
    for note in unattached_pending:
        _add_remaining(note)

    if remaining_pending:
        details_start = _coverage_section_index(output)
        if details_start >= len(output):
            details_title = language["summary_details_section_title"]
            details_start = next(
                (pos for pos, item in enumerate(output)
                 if (m := re.match(r"^##\s+(?:\d+\.\s*)?(.+)$", item))
                 and m.group(1).strip() in set(language["coverage_headings"]) | {details_title}),
                len(output),
            )
        if details_start < len(output):
            details_end = next(
                (pos for pos in range(details_start + 1, len(output)) if re.match(r"^#{1,2}\s+", output[pos])),
                len(output),
            )
            while details_end > details_start + 1 and not output[details_end - 1].strip():
                del output[details_end - 1]
                details_end -= 1
            supplement_heading = language["pending_supplement_heading"]
            has_supplement_heading = any(
                item.strip() == supplement_heading for item in output[details_start:details_end]
            )
            block = (
                [*(f"- {item}" for item in remaining_pending), ""]
                if has_supplement_heading
                else ["", supplement_heading, "", *(f"- {item}" for item in remaining_pending), ""]
            )
            output[details_end:details_end] = block
        else:
            numbered_h2 = [
                int(m.group(1)) for item in output if (m := re.match(r"^##\s+(\d+)\.\s+", item))
            ]
            details_title = language["summary_details_section_title"]
            heading_line = (
                f"## {max(numbered_h2) + 1}. {details_title}" if numbered_h2 else f"## {details_title}"
            )
            while output and not output[-1].strip():
                output.pop()
            output.extend([
                "",
                heading_line,
                "",
                language["pending_supplement_heading"],
                "",
                *(f"- {item}" for item in remaining_pending),
            ])
    return "\n".join(output).rstrip("\n")


def publication_footer(timestamp: str) -> str:
    """Format the publication footer from the language resource.

    Args:
        timestamp: Report generation time for the footer.

    Returns:
        The configured user-facing footer text.
    """
    return _language()["footer"].format(timestamp=timestamp)
