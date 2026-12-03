"""Apply conservative, presentation-only language cleanup to audit Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path

from finding_ids import FINDING_ID_PATTERN

SCRIPT_DIR = Path(__file__).resolve().parent
LANGUAGE_PATH = SCRIPT_DIR.parent / "references" / "report" / "publication-language.json"
IMAGE_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)$")
SOURCE_SUFFIX_RE = re.compile(r"\s*[（(]来源：.*?[）)]\s*$")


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


def _finding_dispositions(markdown: str) -> dict[str, tuple[str, str]]:
    """Read authoritative result and reason cells from the main finding table."""
    lines = markdown.splitlines()
    for pos, item in list(enumerate(lines)):
        marker = re.search(r"(?<!\S)#\s*附录：分项目审核原文", item)
        if marker and marker.start() > 0:
            lines[pos:pos + 1] = [item[:marker.start()].rstrip(), item[marker.start():]]
    for index, line in enumerate(lines):
        header = _table_cells(line) if line.lstrip().startswith("|") else []
        if "问题编号" not in header or "复核结果" not in header:
            continue
        end = index + 1
        while end < len(lines) and lines[end].lstrip().startswith("|"):
            end += 1
        fid_index = header.index("问题编号")
        result_index = header.index("复核结果")
        reason_index = next((header.index(label) for label in ("理由/依据", "判定依据") if label in header), None)
        result: dict[str, tuple[str, str]] = {}
        for row_line in lines[index + 2:end]:
            row = _table_cells(row_line)
            if len(row) <= max(fid_index, result_index):
                continue
            fid = row[fid_index].strip("` ")
            if re.fullmatch(r"F-[A-Za-z0-9-]+", fid):
                reason = row[reason_index].strip() if reason_index is not None and len(row) > reason_index else ""
                result[fid] = (row[result_index].strip(), reason)
        return result
    return {}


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
    section = re.search(r"^##\s+[^\n]*检查覆盖表[^\n]*.*?(?=^##\s+|\Z)", main, re.MULTILINE | re.DOTALL)
    if not section:
        return []
    markdown = section.group(0)
    grouped: dict[str, list[str]] = {}
    for line in markdown.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = _table_cells(line)
        if len(cells) < 3 or cells[0] in {"规则号", "#", "---"}:
            continue
        rule = cells[0].strip("` ")
        if not re.fullmatch(r"R[A-Za-z0-9-]+", rule):
            continue
        result = next((cell for cell in cells if cell in {"待复核", "成立", "不通过", "通过", "不适用"}), "")
        if result != "待复核":
            continue
        reason = cells[-1].strip() or language["summary_generic_review_reason"]
        if reason in {"模型未提供此规则结论", "证据不足", "待人工复核"}:
            reason = language["summary_generic_review_reason"]
        grouped.setdefault(reason.rstrip("。"), []).append(rule)
    return [("待复核", f"{'、'.join(rules)}：{reason}。") for reason, rules in grouped.items()]


def _display_basis_item(value: str, language: dict) -> str:
    """Apply configured customer-language replacements to generated basis text."""
    for old, new in language["phrase_replacements"].items():
        value = value.replace(old, new)
    return value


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
    return stripped


def prepare_publication_markdown(markdown: str) -> str:
    """Prepare Markdown for display, preserving raw source content.

    Args:
        markdown: Original audit Markdown to filter for presentation.

    Returns:
        A display-only Markdown string; the input string is never modified.
    """
    language = _language()
    lines = markdown.splitlines()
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
    main_text = "\n".join(lines[:appendix_index]) if appendix_index is not None else markdown
    main_fids = set(re.findall(r"^###\s+(F-[A-Za-z0-9-]+)\b", main_text, re.MULTILINE))
    withdrawn_fids = _explicit_withdrawn_fids(main_text)
    appendix_fallback: list[str] = []
    fallback_fids: set[str] = set()
    if appendix_index is not None:
        appendix_lines = lines[appendix_index + 1:]
        for pos, item in enumerate(appendix_lines):
            match = re.match(r"^###\s+(F-[A-Za-z0-9-]+)\b", item)
            if (not match or match.group(1) in main_fids or match.group(1) in withdrawn_fids
                    or match.group(1) in fallback_fids):
                continue
            end = next((offset for offset in range(pos + 1, len(appendix_lines))
                        if re.match(r"^#{1,6}\s+", appendix_lines[offset])
                        or re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", appendix_lines[offset])), len(appendix_lines))
            appendix_fallback.extend(appendix_lines[pos:end])
            fallback_fids.add(match.group(1))
        for pos, item in enumerate(lines[appendix_index:], start=appendix_index):
            marker = re.match(r"^\*\*分项问题复核：\s*(F-[A-Za-z0-9-]+)", item)
            if (not marker or marker.group(1) in main_fids or marker.group(1) in withdrawn_fids
                    or marker.group(1) in fallback_fids):
                continue
            end = next((offset for offset in range(pos + 1, len(lines))
                        if re.match(r"^\*\*分项问题复核：\s*F-[A-Za-z0-9-]+", lines[offset])
                        or re.match(r"^#{1,6}\s+", lines[offset])), len(lines))
            appendix_fallback.extend(lines[pos:end])
            fallback_fids.add(marker.group(1))
    output: list[str] = []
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
    metadata = {**object_metadata, **inline_metadata}
    if language["metadata_order"][0] in object_metadata:
        metadata[language["metadata_order"][0]] = object_metadata[language["metadata_order"][0]]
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
            if detail_match and detail_match.group(1) in withdrawn_fids:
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
            if heading.group(1) == "##" and normalized_title in language["omitted_section_headings"]:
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
            if heading.group(1) == "##" and normalized_title.startswith("批量审核汇总") and single_batch:
                index += 1
                while index < len(lines) and not re.match(r"^#{1,2}\s+", lines[index]):
                    index += 1
                continue
            display_title = language["heading_replacements"].get(normalized_title, normalized_title)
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
            if "复核结果" in header_cells and any(label in header_cells for label in ("问题摘要", "问题标题")):
                result_index = header_cells.index("复核结果")
                filtered = [table_lines[0], table_lines[1]]
                for row in table_lines[2:]:
                    cells = _table_cells(row)
                    if len(cells) != len(header_cells):
                        raise ValueError("A report table has mismatched header and cell counts")
                    if re.match(r"^(?:成立|不通过)(?:$|[\s/／（(，,。；;：:])", cells[result_index].strip("* ")):
                        filtered.append(row)
                table_lines = filtered
            if {"#", "模块", "检查项", "等级", "结果", "证据位置/说明"}.issubset(header_cells):
                module_index = header_cells.index("模块")
                cleaned_tables = []
                for row_number, row in enumerate(table_lines):
                    cells = _table_cells(row)
                    if module_index < len(cells):
                        cells.pop(module_index)
                    if row_number == 0:
                        cleaned_tables.append(_table_row(cells))
                    elif row_number == 1:
                        cleaned_tables.append(_table_row(["---"] * len(cells)))
                    elif len(cells) >= 2:
                        cells[1] = SOURCE_SUFFIX_RE.sub("", cells[1]).strip()
                        cleaned_tables.append(_table_row(cells))
                    else:
                        cleaned_tables.append(row)
                table_lines = cleaned_tables
                output.extend(_display_basis_item(row, language) for row in table_lines)
                continue
            if in_audit_record:
                table_lines = [row for row in table_lines if not any(
                    re.match(rf"^\|\s*{re.escape(label)}\s*\|", row)
                    for label in language["record_rows_to_remove"]
                )]
            source_clean_indices = [
                index for index, cell in enumerate(header_cells)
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
    pending_basis = _finding_basis(markdown, language)
    known_rules = set(re.findall(r"（(R[A-Za-z0-9-]+)[，,]", "\n".join(item for _, item in pending_basis)))
    coverage_basis = _pending_coverage_basis(markdown, language, known_rules)
    finding_text = {text for _, text in pending_basis}
    for state, text in coverage_basis:
        prefix, _, reason = text.partition("：")
        remaining = [rule for rule in prefix.split("、") if not any(
            f"（{rule}，" in item and item.endswith(reason) for item in finding_text
        )]
        if remaining:
            pending_basis.append((state, f"{'、'.join(remaining)}：{reason}"))
    pending = [_display_basis_item(item, language) for state, item in pending_basis
               if state.startswith("待复核")]
    pending_template = language["summary_pending_section_heading"]
    pending_prefix, pending_suffix = pending_template.split("{number}", 1)
    pending_section_re = re.compile(
        rf"^{re.escape(pending_prefix)}\d+{re.escape(pending_suffix)}$"
    )
    pending_section_exists = any(pending_section_re.match(line) for line in output)
    pending_detail_blocks: list[str] = []
    pending_finding_ids = {
        match.group(1) for state, item in pending_basis if state.startswith("待复核")
        for match in [re.search(rf"\b({FINDING_ID_PATTERN})\b", item)] if match
    }
    if pending_finding_ids and not pending_section_exists:
        cleaned_output: list[str] = []
        index = 0
        while index < len(output):
            match = re.match(rf"^###\s+({FINDING_ID_PATTERN})(?![A-Za-z0-9-])", output[index])
            if match and match.group(1) in pending_finding_ids:
                block: list[str] = [output[index]]
                index += 1
                while index < len(output) and not re.match(r"^#{1,3}\s+", output[index]):
                    block.append(output[index])
                    index += 1
                if any("待复核" in line for line in block):
                    pending_detail_blocks.extend(["", *block])
                    continue
                cleaned_output.extend(block)
                continue
            cleaned_output.append(output[index])
            index += 1
        output = cleaned_output
    if pending and not pending_section_exists:
        insert_at = next((i for i, line in enumerate(output)
                          if re.match(r"^##\s+", line)
                          and any(marker in line for marker in ("不适用项", "检查覆盖表", "结构性缺失说明"))),
                         len(output))
        target_heading = re.match(r"^##\s+(\d+)\.\s+", output[insert_at]) if insert_at < len(output) else None
        next_number = int(target_heading.group(1)) if target_heading else 1 + max(
            (int(match.group(1)) for line in output if (match := re.match(r"^##\s+(\d+)\.\s+", line))), default=0
        )
        pending_heading = language["summary_pending_section_heading"].replace("{number}", str(next_number))
        pending_block = ["", pending_heading, ""]
        pending_block.extend(f"- {item}" for item in pending)
        pending_block.extend(pending_detail_blocks)
        output[insert_at:insert_at] = pending_block + [""]
        for pos in range(insert_at + len(pending_block) + 1, len(output)):
            match = re.match(r"^(##\s+)(\d+)\.\s+(.*)$", output[pos])
            if match and int(match.group(2)) >= next_number:
                output[pos] = f"{match.group(1)}{int(match.group(2)) + 1}. {match.group(3)}"
    return "\n".join(output).rstrip("\n")


def publication_footer(timestamp: str) -> str:
    """Format the publication footer from the language resource.

    Args:
        timestamp: Report generation time for the footer.

    Returns:
        The configured user-facing footer text.
    """
    return _language()["footer"].format(timestamp=timestamp)
