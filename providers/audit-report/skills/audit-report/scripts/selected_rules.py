# -*- coding: utf-8 -*-
"""Parse selected, authorized rule documents as source data without judging them."""

from __future__ import annotations

import json
import hashlib
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


_ID_HEADERS = {"编号", "序号", "规则编号", "规则id", "规则号", "条款号"}
_TITLE_HEADERS = {"名称", "检查项", "项目", "规则名称", "规则标题"}
_REQUIREMENT_HEADERS = {
    "审核要求", "审核内容", "检查内容", "检查要求", "规则要求", "要求", "requirement",
}
_FAIL_WHEN_HEADERS = {"不通过条件", "判定条件", "判定规则", "failwhen"}
_SEVERITY_HEADERS = {"等级", "建议等级", "风险等级", "严重程度", "severity"}


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _heading(value: Any) -> str:
    value = unicodedata.normalize("NFKC", _text(value)).lower()
    return re.sub(r"[\s：:（）()【】\[\]_-]+", "", value)


def _header_map(values: list[Any]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, raw in enumerate(values):
        key = _heading(raw)
        if key in {_heading(item) for item in _ID_HEADERS}:
            mapping.setdefault("id", index)
        elif key in {_heading(item) for item in _TITLE_HEADERS}:
            mapping.setdefault("title", index)
        elif (
            key in {_heading(item) for item in _FAIL_WHEN_HEADERS}
            or "不通过条件" in key
            or ("判定规则" in key and ("fail" in key or "条件" in key))
        ):
            mapping.setdefault("fail_when", index)
        elif key in {_heading(item) for item in _REQUIREMENT_HEADERS}:
            mapping.setdefault("requirement", index)
        elif key in {_heading(item) for item in _SEVERITY_HEADERS} or "等级" in key:
            mapping.setdefault("severity", index)
    return mapping


def _make_rule(
    *, document_id: str, file_name: str, source_rule_id: str, source_position: str,
    title: str = "", requirement: str = "", fail_when: str = "", severity: str = "",
    source_fields: dict[str, Any] | None = None, source_sheet_name: str = "",
) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "source_document_id": document_id,
        "source_document_name": file_name,
        "source_rule_id": source_rule_id,
        "source_position": source_position,
    }
    if title:
        rule["title"] = title
    if requirement:
        rule["requirement"] = requirement
    if fail_when:
        rule["fail_when"] = fail_when
    if severity:
        rule["severity"] = severity
    if source_fields:
        rule["source_fields"] = source_fields
    if source_sheet_name:
        rule["source_sheet_name"] = source_sheet_name
        rule["source_original_rule_id"] = source_rule_id
        rule["source_rule_identity"] = f"{source_sheet_name}:{source_rule_id}"
    return rule


def _tabular_rules(
    rows: list[list[Any]], *, document_id: str, file_name: str, position_prefix: str,
    source_sheet_name: str = "",
) -> list[dict[str, Any]]:
    header_index = -1
    mapping: dict[str, int] = {}
    for index, row in enumerate(rows):
        candidate = _header_map(row)
        if set(candidate).intersection({"requirement", "fail_when"}):
            header_index, mapping = index, candidate
            break
    if header_index < 0:
        return []

    headers = rows[header_index]
    recognized = set(mapping.values())
    result: list[dict[str, Any]] = []
    for row_index in range(header_index + 1, len(rows)):
        row = rows[row_index]
        if row and all(
            not _text(cell) or re.fullmatch(r":?-{3,}:?", _text(cell)) for cell in row
        ):
            continue
        get = lambda name: _text(row[mapping[name]]) if name in mapping and mapping[name] < len(row) else ""
        title, requirement, fail_when = get("title"), get("requirement"), get("fail_when")
        if not any(_text(value) for value in row):
            continue
        raw_id = get("id")
        if not requirement and not fail_when:
            if not raw_id:
                continue
            raise ValueError(
                f"规则表第 {row_index + 1} 行存在内容，但缺少可识别的审核要求/不通过条件: {file_name}"
            )
        source_id = raw_id or f"@row:{position_prefix}:{row_index + 1}"
        extras = {
            _text(headers[index]): _text(row[index])
            for index in range(min(len(headers), len(row)))
            if index not in recognized and _text(headers[index]) and _text(row[index])
        }
        result.append(_make_rule(
            document_id=document_id, file_name=file_name, source_rule_id=source_id,
            source_position=f"{position_prefix}:{row_index + 1}", title=title,
            requirement=requirement, fail_when=fail_when, severity=get("severity"),
            source_fields=extras, source_sheet_name=source_sheet_name,
        ))
    return result


def _parse_markdown_table(
    content: str, *, document_id: str, file_name: str,
) -> list[dict[str, Any]]:
    lines = content.splitlines()
    table_rows: list[list[Any]] = []
    positions: list[str] = []
    result: list[dict[str, Any]] = []

    def flush() -> None:
        if not table_rows:
            return
        parsed = _tabular_rules(
            table_rows, document_id=document_id, file_name=file_name,
            position_prefix=f"{Path(file_name).stem}",
        )
        if parsed:
            for rule in parsed:
                # Use each parsed row's actual position, including skipped group headers.
                row_index = int(rule["source_position"].rsplit(":", 1)[1]) - 1
                line_no = positions[row_index]
                rule["source_position"] = line_no
                if str(rule["source_rule_id"]).startswith("@row:"):
                    rule["source_rule_id"] = f"@{line_no}"
            result.extend(parsed)
        table_rows.clear()
        positions.clear()

    for line_no, line in enumerate(lines, start=1):
        docx_row = re.match(r"^\s*(T\d+-R\d+)\s*\|\s*(.*)$", line)
        if docx_row:
            cells = [cell.strip() for cell in docx_row.group(2).split("|")]
            table_rows.append(cells)
            positions.append(docx_row.group(1))
        elif "|" in line:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            table_rows.append(cells)
            positions.append(f"line:{line_no}")
        else:
            flush()
    flush()
    return result


def _parse_numbered_text(
    content: str, *, document_id: str, file_name: str,
) -> list[dict[str, Any]]:
    pattern = re.compile(
        r"^\s*(?:P(\d+)\s*\|\s*)?(?:[-*]\s*)?"
        r"([A-Za-z]*\d+(?:[-.]\d+)*)\s*[.)、．:：]\s*(\S.*)$"
    )
    result: list[dict[str, Any]] = []
    current: tuple[int, str, str, list[str]] | None = None

    def append_current() -> None:
        if current is None:
            return
        start, paragraph, source_id, statements = current
        statement = "\n".join(statements)
        result.append(_make_rule(
            document_id=document_id, file_name=file_name, source_rule_id=source_id,
            source_position=f"P{int(paragraph):03d}" if paragraph else f"line:{start}",
            title=statement, requirement=statement,
        ))

    for line_no, line in enumerate(content.splitlines(), start=1):
        match = pattern.match(line)
        if match:
            append_current()
            paragraph, source_id, statement = match.groups()
            current = (line_no, paragraph or "", source_id, [statement.strip()])
            continue
        if current is not None and line.strip():
            continuation = re.sub(r"^\s*P\d+\s*\|\s*", "", line).strip()
            if continuation:
                current[3].append(continuation)
    append_current()
    return result


def _parse_json(
    content: str, *, document_id: str, file_name: str,
) -> list[dict[str, Any]]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"规则 JSON 格式错误: {file_name}: {exc}") from exc
    rows = payload.get("rules") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"规则 JSON 必须包含 rules 列表: {file_name}")
    result: list[dict[str, Any]] = []
    known = {"id", "rule_id", "source_rule_id", "title", "name", "requirement", "fail_when", "severity"}
    for index, item in enumerate(rows, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"规则 JSON 第 {index} 条规则不是对象: {file_name}")
        title = _text(item.get("title") or item.get("name"))
        requirement = _text(item.get("requirement"))
        fail_when = _text(item.get("fail_when"))
        if not requirement and not fail_when:
            raise ValueError(f"规则 JSON 第 {index} 条规则缺少 requirement/fail_when: {file_name}")
        source_id = _text(item.get("source_rule_id") or item.get("rule_id") or item.get("id"))
        source_id = source_id or f"@row:rules:{index}"
        extras = {key: value for key, value in item.items() if key not in known}
        rule = _make_rule(
            document_id=document_id, file_name=file_name, source_rule_id=source_id,
            source_position=f"rules[{index}]", title=title, requirement=requirement,
            fail_when=fail_when, severity=_text(item.get("severity")), source_fields=extras,
        )
        result.append(rule)
    return result


def _read_excel(
    path: Path, document_id: str, file_name: str,
    rule_sheets: list[str] | None = None,
) -> list[dict[str, Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("openpyxl is required to parse selected Excel rule documents") from exc
    workbook = load_workbook(path, data_only=True)
    rules: list[dict[str, Any]] = []
    try:
        available = [sheet.title for sheet in workbook.worksheets]
        if rule_sheets is not None:
            requested = list(dict.fromkeys(str(name) for name in rule_sheets if str(name).strip()))
            unknown = [name for name in requested if name not in available]
            if unknown:
                raise ValueError(
                    f"规则工作表不存在: {file_name}: {', '.join(unknown)}"
                )
            sheets = [workbook[name] for name in requested]
        else:
            if len(workbook.worksheets) == 1:
                sheets = list(workbook.worksheets)
                candidates = sheets
            else:
                candidates = []
                for sheet in workbook.worksheets:
                    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
                    try:
                        parsed = _tabular_rules(rows, document_id=document_id, file_name=file_name,
                                                position_prefix=sheet.title, source_sheet_name=sheet.title)
                    except ValueError:
                        parsed = []
                    if parsed:
                        candidates.append(sheet)
                if len(candidates) > 1:
                    raise ValueError(
                        f"规则 Excel 包含多个可识别工作表，请明确选择: {file_name}: "
                        + ", ".join(sheet.title for sheet in candidates)
                    )
                sheets = candidates
            if len(candidates) > 1:
                raise ValueError(
                    f"规则 Excel 包含多个可识别工作表，请明确选择: {file_name}: "
                    + ", ".join(sheet.title for sheet in candidates)
                )
        for sheet in sheets:
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
            parsed = _tabular_rules(
                rows, document_id=document_id, file_name=file_name, position_prefix=sheet.title,
                source_sheet_name=sheet.title,
            )
            if not parsed:
                raise ValueError(f"规则工作表无法识别规则条目: {file_name}: {sheet.title}")
            try:
                drawing_fingerprint = _sheet_drawing_fingerprint(sheet)
            except ValueError as exc:
                raise ValueError(f"规则工作表嵌入图片无法读取: {file_name}: {sheet.title}: {exc}") from exc
            for rule in parsed:
                if drawing_fingerprint:
                    rule["source_sheet_drawing_fingerprint"] = drawing_fingerprint
            rules.extend(parsed)
    finally:
        workbook.close()
    return rules


def _sheet_drawing_fingerprint(sheet: Any) -> str:
    """Fingerprint embedded worksheet drawings by anchor and binary image content."""
    entries: list[bytes] = []
    for image in getattr(sheet, "_images", []) or []:
        try:
            anchor = getattr(image, "anchor", None)
            anchor_ref = getattr(anchor, "_from", anchor)
            location = ":".join(str(getattr(anchor_ref, name, "")) for name in ("col", "row", "colOff", "rowOff"))
            entries.append(location.encode("utf-8") + b"\0" + bytes(image._data()))
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            raise ValueError(f"embedded drawing data is unreadable: {exc}") from exc
    if not entries:
        return ""
    return hashlib.sha256(b"".join(sorted(entries))).hexdigest()


def list_rule_sheets(path: Path) -> list[dict[str, Any]]:
    """List real Excel worksheet choices without parsing or selecting their contents."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in {".xlsx", ".xlsm", ".xls", ".et"}:
        return []
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    try:
        effective_path = path
        if suffix in {".xls", ".et"}:
            scripts = Path(__file__).resolve().parent
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            from extract_report import ensure_xlsx_file
            temp_dir = tempfile.TemporaryDirectory(prefix="rule-sheets-xls-")
            effective_path = ensure_xlsx_file(path, Path(temp_dir.name))
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("openpyxl is required to inspect Excel rule documents") from exc
        workbook = load_workbook(effective_path, read_only=True, data_only=True)
        try:
            result = []
            for sheet in workbook.worksheets:
                rows = [list(row) for row in sheet.iter_rows(values_only=True)]
                try:
                    rules = _tabular_rules(rows, document_id="", file_name=path.name,
                                           position_prefix=sheet.title, source_sheet_name=sheet.title)
                    error = ""
                except ValueError as exc:
                    rules, error = [], str(exc)
                result.append({"name": sheet.title, "rule_count": len(rules),
                               "recognizable": bool(rules), "error": error})
            return result
        finally:
            workbook.close()
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def read_rule_document(
    path: Path, *, document_id: str, file_name: str,
    rule_sheets: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Read structured rule entries from one selected source document.

    The function preserves source identifiers and positions, and rejects documents
    whose rules cannot be identified explicitly rather than inferring their meaning.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"规则文档不存在: {path}")
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        rules = _read_excel(path, document_id, file_name, rule_sheets)
    elif suffix in {".xls", ".et"}:
        scripts = Path(__file__).resolve().parent
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from extract_report import ensure_xlsx_file
        with tempfile.TemporaryDirectory(prefix="rule-read-xls-") as tmp_dir:
            converted_xlsx = ensure_xlsx_file(path, Path(tmp_dir))
            rules = _read_excel(converted_xlsx, document_id, file_name, rule_sheets)
    elif suffix == ".json":
        rules = _parse_json(path.read_text(encoding="utf-8-sig"), document_id=document_id, file_name=file_name)
    elif suffix in {".md", ".markdown", ".txt", ".csv"}:
        content = path.read_text(encoding="utf-8-sig")
        rules = _parse_markdown_table(content, document_id=document_id, file_name=file_name)
        if not rules:
            rules = _parse_numbered_text(content, document_id=document_id, file_name=file_name)
    elif suffix in {".pdf", ".docx", ".doc", ".wps"}:
        scripts = Path(__file__).resolve().parent
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import audit_materials
        material = audit_materials.read_material(path)
        content = str(material.get("content") or "")
        rules = _parse_markdown_table(content, document_id=document_id, file_name=file_name)
        if not rules:
            rules = _parse_numbered_text(content, document_id=document_id, file_name=file_name)
    else:
        raise ValueError(f"不支持的规则文档格式: {suffix or '(无扩展名)'}")

    if not rules:
        raise ValueError(f"无法识别规则条目或文档没有可识别的规则: {file_name}")
    seen: set[tuple[str, str, str]] = set()
    for rule in rules:
        identity = (rule.get("source_sheet_name", ""), rule["source_rule_id"], rule["source_position"])
        if identity in seen:
            raise ValueError(f"同一规则文档规则来源位置重复: {file_name}: {identity[0]} {identity[1]} {identity[2]}")
        seen.add(identity)
    return rules


def _severity(value: str, file_name: str, source_id: str) -> str:
    match = re.match(r"\s*([ABC])(?:级|\b|\s|·|：|:)", value, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    explicit_risk = {"低": "C", "中": "B", "高": "A"}
    normalized = unicodedata.normalize("NFKC", value).strip()
    if normalized in explicit_risk:
        return explicit_risk[normalized]
    raise ValueError(f"规则等级无法兼容 A/B/C，不能推断: {file_name} {source_id}: {value!r}")


def _semantic_key(rule: dict[str, Any]) -> str:
    """Build a stable exact-check key without normalizing meaningful symbols."""
    payload = {
        key: rule.get(key, "")
        for key in ("source_title", "module", "source_requirement", "_semantic_fail_when", "severity", "source_fields", "_semantic_image")
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_selected_rule_pack(documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a generic compatible rule pack from explicitly selected documents."""
    rules: list[dict[str, Any]] = []
    seen_identity: set[tuple[str, str]] = set()
    by_id: dict[str, dict[str, Any]] = {}
    by_semantics: dict[str, dict[str, Any]] = {}
    ordered = sorted(documents, key=lambda item: str(item["document_id"]))
    raw_documents: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    reserved_numeric_ids: set[str] = set()
    generated_id_by_source: dict[str, str] = {}
    for document in ordered:
        document_id = str(document["document_id"])
        file_name = str(document["file_name"])
        raw_rules = read_rule_document(
            Path(document["path"]), document_id=document_id, file_name=file_name,
            rule_sheets=document.get("rule_sheets"),
        )
        raw_documents.append((document, raw_rules))
        for raw in raw_rules:
            source_id = str(raw["source_rule_id"]).strip()
            numeric_id = re.fullmatch(r"(?:R\s*)?(\d+)", source_id, re.IGNORECASE)
            if numeric_id and int(numeric_id.group(1)) > 0:
                reserved_numeric_ids.add(f"R{int(numeric_id.group(1)):02d}")
    next_generated_id = 1
    for document, raw_rules in raw_documents:
        document_id = str(document["document_id"])
        file_name = str(document["file_name"])
        for raw in raw_rules:
            source_id = raw["source_rule_id"]
            identity = (document_id, raw.get("source_rule_identity", source_id), raw["source_position"])
            if identity in seen_identity:
                raise ValueError(f"选中文档规则身份重复: {document_id}/{source_id}")
            seen_identity.add(identity)
            original_id = raw.get("source_original_rule_id", source_id)
            source_label = f"来源：{file_name}；原编号：{original_id}"
            source_title = raw.get("title") or raw.get("requirement") or "来源规则原文"
            source_condition = raw.get("fail_when") or (
                f"不满足以下要求：{raw['requirement']}" if raw.get("requirement") else source_title
            )
            raw_severity = raw.get("severity")
            defaulted = not bool(raw_severity)
            severity = "C" if defaulted else _severity(str(raw_severity), file_name, source_id)
            normalized_source_id = str(source_id).strip()
            numeric_id = re.fullmatch(r"(?:R\s*)?(\d+)", normalized_source_id, re.IGNORECASE)
            generated_id = (
                f"R{int(numeric_id.group(1)):02d}" if numeric_id and int(numeric_id.group(1)) > 0
                else generated_id_by_source.get(normalized_source_id, "")
            )
            if not generated_id:
                while f"R{next_generated_id:02d}" in reserved_numeric_ids or f"R{next_generated_id:02d}" in by_id:
                    next_generated_id += 1
                generated_id = f"R{next_generated_id:02d}"
                next_generated_id += 1
                generated_id_by_source[normalized_source_id] = generated_id
            if not generated_id:
                raise ValueError(f"规则缺少有效原始编号: {file_name}")
            rule: dict[str, Any] = {
                "id": generated_id,
                "module": "选中文档规则",
                "title": f"{source_title}（{source_label}）",
                "severity": severity,
                "fail_when": f"{source_condition}（{source_label}）",
                "scope": "single",
                "stage": "project",
                "requires": ["text"],
                "check": {"type": "manual"},
                "source_document_id": document_id,
                "source_document_name": file_name,
                "source_rule_id": source_id,
                "source_rule_identity": raw.get("source_rule_identity", source_id),
                "source_position": raw["source_position"],
                "source_title": source_title,
                "source_requirement": raw.get("requirement", ""),
                "_semantic_fail_when": raw.get("fail_when") or (
                    f"不满足以下要求：{raw['requirement']}" if raw.get("requirement") else source_title
                ),
                # Image-bearing checks are conservatively source-distinct unless a future
                # extractor supplies a verified content hash; coordinates alone are unsafe.
                "_semantic_image": raw.get("source_sheet_drawing_fingerprint", ""),
                "severity_defaulted": defaulted,
                "severity_source": "defaulted: source document omitted severity" if defaulted else str(raw_severity),
            }
            if raw.get("source_fields"):
                rule["source_fields"] = raw["source_fields"]
            if raw.get("source_sheet_name"):
                rule["source_sheet_name"] = raw["source_sheet_name"]
                rule["source_original_rule_id"] = raw["source_original_rule_id"]
            provenance = {
                "source_document_id": document_id,
                "source_document_name": file_name,
                "source_sheet_name": raw.get("source_sheet_name", ""),
                "source_rule_id": source_id,
                "source_position": raw["source_position"],
            }
            semantic_key = _semantic_key(rule)
            existing = by_id.get(generated_id)
            if existing is not None and _semantic_key(existing) != semantic_key:
                raise ValueError(
                    f"选中的规则来源存在编号冲突，条件不同无法合并: {generated_id} "
                    f"({existing.get('source_document_name')} vs {file_name})"
                )
            existing = by_semantics.get(semantic_key)
            if existing is not None:
                existing.setdefault("source_aliases", []).append(provenance)
                by_id[generated_id] = existing
                continue
            rule["source_aliases"] = [provenance]
            by_id[generated_id] = rule
            by_semantics[semantic_key] = rule
            rules.append(rule)
    for rule in rules:
        rule.pop("_semantic_fail_when", None)
        rule.pop("_semantic_image", None)
    if not rules:
        raise ValueError("没有可构建的选中文档规则")
    return {
        "pack": "role-selected",
        "version": "1.0.0",
        "title": "Selected authorized document rules",
        "selection_mode": "authorized_documents",
        "rules": rules,
    }

