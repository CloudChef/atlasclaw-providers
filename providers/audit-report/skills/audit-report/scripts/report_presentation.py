"""Apply conservative, presentation-only language cleanup to audit Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
LANGUAGE_PATH = SCRIPT_DIR.parent / "references" / "report" / "publication-language.json"
IMAGE_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)$")


def _language() -> dict:
    return json.loads(LANGUAGE_PATH.read_text(encoding="utf-8"))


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
    output: list[str] = []
    index = 0
    in_original_appendix = False
    in_audit_record = False
    inline_metadata: dict[str, str] = {}
    object_metadata: dict[str, str] = {}
    main_section_number = 0
    section_number_map: dict[str, str] = {}
    after_title = False
    identity_displayed = False
    in_identity_section = False
    for source_line in lines:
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
            else:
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
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            title = heading.group(2)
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
            if in_audit_record:
                table_lines = [row for row in table_lines if not any(
                    re.match(rf"^\|\s*{re.escape(label)}\s*\|", row)
                    for label in language["record_rows_to_remove"]
                )]
            for row_number, row in enumerate(table_lines):
                if row_number == 0:
                    for old, new in language["table_header_replacements"].items():
                        row = re.sub(rf"(?<=\|)([ \t]*){re.escape(old)}([ \t]*)(?=\|)", rf"\g<1>{new}\g<2>", row)
                output.append(row)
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
            output.append(line)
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
        if _identity_only(paragraph_text, language):
            continue
        if in_original_appendix:
            clean = None if any(paragraph_text.startswith(prefix) for prefix in language["appendix_internal_prefixes"]) else paragraph_text
        else:
            clean = _clean_narrative(paragraph_text, language)
        if clean:
            output.append(clean)
    return "\n".join(output)


def publication_footer(timestamp: str) -> str:
    """Format the publication footer from the language resource.

    Args:
        timestamp: Report generation time for the footer.

    Returns:
        The configured user-facing footer text.
    """
    return _language()["footer"].format(timestamp=timestamp)
