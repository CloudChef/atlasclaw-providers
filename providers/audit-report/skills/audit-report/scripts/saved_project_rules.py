from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from audit_project_prompts import render_report_template
from audit_workflow import _markdown, normalize_project_rule_table


def refresh_saved_project_rule_answers(
    raw_markdown: str,
    workflow: dict[str, Any],
    output_dir: Path,
    ruleset: Any,
    materials: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str], list[str]]:
    """Refresh validated saved project answers without changing workflow artifacts.

    Only complete records with an in-output source file, matching source hash, and a
    unique saved-markdown match are refreshed. The returned warning strings use the
    project-ID URL encoding used by the document audit workflow.

    Args:
        raw_markdown: Saved combined report, before publication formatting.
        workflow: Saved project manifest, including source hashes and old answers.
        output_dir: Directory containing the copied audit attempt.
        ruleset: Rules frozen for this audit.
        materials: Saved input materials used to check input availability.

    Returns:
        Updated report, obsolete warnings, and newly evaluated format warnings.
        Unverifiable or unreadable project records remain unchanged.
    """
    output_root = output_dir.resolve()
    refreshed: dict[str, list[str]] = {}
    old_warnings: list[str] = []
    new_warnings: list[str] = []
    report = raw_markdown

    warnings_by_project = {
        str(item.get("project_id")): list(item.get("warnings") or [])
        for item in workflow.get("project_rule_warnings", [])
        if isinstance(item, dict) and item.get("project_id") is not None
    }
    for record in workflow.get("projects", []):
        if not isinstance(record, dict) or record.get("status") != "complete":
            continue
        project_id = str(record.get("id") or "未知项目")
        source_name = record.get("completed_response_file")
        saved_markdown = record.get("markdown")
        expected_hash = record.get("final_sha256")
        if not isinstance(source_name, str) or not isinstance(saved_markdown, str):
            continue
        source_path = Path(source_name)
        if source_path.is_absolute():
            continue
        try:
            resolved_source = (output_root / source_path).resolve(strict=True)
            if not resolved_source.is_relative_to(output_root) or not resolved_source.is_file():
                continue
            source_text = resolved_source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, RuntimeError):
            continue
        actual_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        if not isinstance(expected_hash, str) or actual_hash != expected_hash:
            continue
        if report.count(saved_markdown) != 1:
            continue

        try:
            normalized, rule_warnings = normalize_project_rule_table(
                _markdown(source_text, f"Project {project_id}"), ruleset, materials,
            )
        except ValueError:
            continue
        report = report.replace(saved_markdown, normalized, 1)
        refreshed[project_id] = rule_warnings
        prior = warnings_by_project.get(project_id, record.get("rule_warnings", []))
        old_warnings.extend(_encoded_warnings(project_id, prior))
        new_warnings.extend(_encoded_warnings(project_id, rule_warnings))

    if refreshed:
        report = _refresh_warning_section(report, warnings_by_project, refreshed)
    return report, old_warnings, new_warnings


def _encoded_warnings(project_id: str, warnings: list[str]) -> list[str]:
    encoded_id = quote(project_id, safe="")
    result = []
    for warning in warnings:
        match = re.fullmatch(r"project_rule_(missing|malformed|input_missing):([^:]+)(?::(.*))?", warning)
        if match:
            suffix = f":{match.group(3)}" if match.group(3) else ""
            result.append(f"project_rule_{match.group(1)}:{match.group(2)}:{encoded_id}{suffix}")
    return result


def _warning_row(project_id: str, warnings: list[str]) -> str | None:
    identifiers = [match.group(1) for warning in warnings
                   if (match := re.match(r"project_rule_(?:missing|malformed|input_missing):([A-Z]\d+)", warning))]
    if not identifiers:
        return None
    return render_report_template(
        "project-rule-warning-row.md", PROJECT_ID=project_id,
        RULE_IDS=", ".join(dict.fromkeys(identifiers)),
    ).strip()


def _refresh_warning_section(
    markdown: str, existing: dict[str, list[str]], refreshed: dict[str, list[str]],
) -> str:
    heading = render_report_template("project-rule-warnings-heading.md").strip()
    old_rows = [row for project_id, warnings in existing.items()
                if (row := _warning_row(project_id, warnings))]
    if not old_rows:
        return markdown
    old_block = "\n".join([heading, *old_rows])
    if markdown.count(old_block) != 1:
        return markdown
    merged = {**existing, **refreshed}
    new_rows = [row for project_id, warnings in merged.items()
                if (row := _warning_row(project_id, warnings))]
    new_block = "\n".join([heading, *new_rows]) if new_rows else ""
    return markdown.replace(old_block, new_block, 1)
