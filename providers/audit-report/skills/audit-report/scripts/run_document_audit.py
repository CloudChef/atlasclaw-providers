#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run local preparation, a configured LLM audit, and local Word delivery.

Python dependencies and model credentials come from the AtlasClaw runtime.
Existing skill programs are called without changing their implementations.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import html
import hashlib
import json
import os
import re
import sys
import inspect
import subprocess
from string import Template
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Awaitable
from urllib.parse import quote, unquote

import httpx
from dotenv import dotenv_values

from _bg_pool import run_bg_audit
from audit_preparation import file_digest, has_automatic_page_pair, prepare_report, prepare_visual_pdf, report_text
from review_reason import ensure_specific_review_reason, normalize_review_detail_reasons
from rule_tables import find_rule_tables, split_cells


async def _emit_progress(callback, stage: str, completed: int, total: int, message: str) -> None:
    """Send a progress event to either synchronous or asynchronous callers."""
    if callback is None:
        return
    result = callback({"stage": stage, "completed": completed, "total": total, "message": message})
    if inspect.isawaitable(result):
        await result


def configured_model(config_path: Path, token_id: str | None = None) -> dict[str, Any]:
    """Resolve a Core model token and dotenv values without logging credentials."""
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    environment = {**dotenv_values(config_path.parent / ".env"), **os.environ}

    def resolve(value: Any) -> str:
        return re.sub(r"\$\{([^}]+)\}", lambda item: str(environment.get(item[1]) or ""), str(value or ""))

    settings = config.get("model", {})
    selected = token_id or settings.get("primary")
    token = next((item for item in settings.get("tokens", []) if item.get("id") == selected), None)
    if token is None:
        raise ValueError("Selected model token is not configured")
    result = {name: resolve(token.get(name)) for name in ("id", "model", "api_key", "base_url", "api_type")}
    result["provider"] = resolve(token.get("provider") or "")
    result["max_tokens"] = settings.get("max_tokens")
    if not all(result.get(name) for name in ("model", "api_key", "base_url")):
        raise ValueError("Selected model configuration is incomplete")
    if result["api_type"] not in ("", "openai"):
        raise ValueError("This skill CLI requires an OpenAI-compatible model endpoint")
    return result


def _effective_max_tokens(model: dict[str, Any], explicit: int | None = None) -> int | None:
    """Resolve a user-specified output limit without imposing a default cap."""
    value = explicit if explicit is not None else model.get("max_tokens")
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("max_output_tokens must be a positive integer")
    try:
        resolved = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_output_tokens must be a positive integer") from exc
    if resolved < 1:
        raise ValueError("max_output_tokens must be a positive integer")
    return resolved


def _read_material_for_audit(reader: Callable[..., dict[str, Any]], file: Path,
                             output_dir: Path, rule_sheets: set[str] | None = None) -> dict[str, Any]:
    """Read a material while preserving compatibility with injected legacy readers."""
    parameters = inspect.signature(reader).parameters
    if "output_dir" in parameters:
        if not file.is_file():
            return reader(file)
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        material_dir = output_dir / "material-images" / digest[:16]
        if "rule_sheets" in parameters:
            return reader(file, material_dir, rule_sheets=rule_sheets)
        return reader(file, material_dir)
    return reader(file)


def _delivery_file_exists(value: Any, report_dir: Path) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    root = report_dir.resolve()
    path = Path(value)
    resolved = (path if path.is_absolute() else root / path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return False
    return resolved.is_file() and resolved.stat().st_size > 0


def _validate_delivery_result(result: Any, report_dir: Path, *, allow_incomplete: bool = False) -> list[str]:
    problems: list[str] = []
    if not isinstance(result, dict):
        raise RuntimeError("Local report delivery is incomplete: invalid delivery result")
    report_format = result.get("report_format", "pdf")
    report_file = result.get("report_file") or result.get("report_pdf")
    if report_format == "docx":
        report_docx = result.get("report_docx") or report_file
        if not isinstance(result.get("report_file"), str) or not isinstance(result.get("report_docx"), str):
            problems.append("report DOCX contract fields are incomplete")
        generated_at = result.get("report_generated_at")
        try:
            parsed_generated_at = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
            if parsed_generated_at.utcoffset() != timezone.utc.utcoffset(parsed_generated_at):
                raise ValueError
        except (TypeError, ValueError):
            problems.append("report generation timestamp is missing or not UTC")
        if not _delivery_file_exists(report_docx, report_dir):
            problems.append("report DOCX is missing or empty")
        else:
            docx_path = Path(report_docx)
            if not docx_path.is_absolute():
                docx_path = report_dir / docx_path
            final_path = Path(report_file) if isinstance(report_file, str) else docx_path
            if not final_path.is_absolute():
                final_path = report_dir / final_path
            if docx_path.resolve() != final_path.resolve() or docx_path.suffix.lower() != ".docx":
                problems.append("report DOCX contract paths or extension are invalid")
            else:
                from render_docx import validate_docx

                require_images = any(
                    isinstance(finding, dict) and finding.get("status") == "captured"
                    and finding.get("images") for finding in result.get("findings", [])
                )
                if require_images:
                    md_ref = (
                        result.get("published_markdown")
                        or result.get("enriched_markdown")
                        or result.get("markdown")
                    )
                    if isinstance(md_ref, str) and md_ref.strip():
                        md_path = Path(md_ref)
                        if not md_path.is_absolute():
                            md_path = report_dir / md_path
                        if md_path.is_file():
                            try:
                                from report_presentation import prepare_publication_markdown
                                pub_md = prepare_publication_markdown(
                                    md_path.read_text(encoding="utf-8", errors="replace")
                                )
                                if not re.search(r"!\[[^\]]*\]\([^)]+\)", pub_md):
                                    require_images = False
                            except Exception:
                                pass
                try:
                    validate_docx(docx_path, require_images=require_images)
                except (OSError, RuntimeError, ValueError):
                    problems.append("report DOCX structure is invalid")
    elif report_format == "pdf":
        if not _delivery_file_exists(result.get("report_pdf") or report_file, report_dir):
            problems.append("report PDF is missing or empty")
    else:
        problems.append("report format is missing or unsupported")
    for key in ("errors", "evidence_errors"):
        value = result.get(key)
        if not isinstance(value, list) or value:
            problems.append(f"{key} is missing or non-empty")
    findings = result.get("findings")
    if not isinstance(findings, list):
        problems.append("findings is missing or invalid")
    else:
        for index, finding in enumerate(findings, start=1):
            label = finding.get("id") if isinstance(finding, dict) else None
            label = str(label or f"finding #{index}")
            if not isinstance(finding, dict) or finding.get("status") != "captured":
                problems.append(f"{label} was not captured")
                continue
            if not _delivery_file_exists(finding.get("image"), report_dir):
                problems.append(f"{label} main evidence image is missing or empty")
            images = finding.get("images")
            if not isinstance(images, list) or not images:
                problems.append(f"{label} has no evidence images")
                continue
            for image in images:
                if not isinstance(image, dict):
                    problems.append(f"{label} has an invalid evidence image entry")
                    continue
                if not _delivery_file_exists(image.get("image"), report_dir):
                    problems.append(f"{label} evidence image is missing or empty")
                if not _delivery_file_exists(image.get("reference"), report_dir):
                    problems.append(f"{label} evidence reference is missing or empty")
            comparison_images = finding.get("comparison_images")
            if comparison_images is not None:
                if not isinstance(comparison_images, list):
                    problems.append(f"{label} comparison images are invalid")
                else:
                    for image in comparison_images:
                        if not isinstance(image, dict):
                            problems.append(f"{label} has an invalid comparison image entry")
                            continue
                        if not _delivery_file_exists(image.get("image"), report_dir):
                            problems.append(f"{label} comparison image is missing or empty")
                        if not _delivery_file_exists(image.get("reference"), report_dir):
                            problems.append(f"{label} comparison reference is missing or empty")
    if problems and not allow_incomplete:
        raise RuntimeError("Local report delivery is incomplete: " + "; ".join(problems))
    return problems


def _safe_request_error(message: str, usage: dict[str, Any] | None = None) -> RuntimeError:
    error = RuntimeError(message)
    error.usage = usage or {}
    return error


def _apply_cli_reasoning_effort(
    payload: dict[str, Any],
    model: dict[str, Any],
    reasoning_effort: str | None,
) -> None:
    if not reasoning_effort:
        return
    effort = reasoning_effort.strip().lower()
    base_url = str(model.get("base_url") or "").lower()
    provider = str(model.get("provider") or "").lower()
    if provider == "openrouter" or "openrouter.ai" in base_url:
        payload["reasoning"] = {"enabled": False} if effort == "none" else {"effort": effort}
    elif provider == "deepseek" and effort in {"none", "minimal"}:
        payload["thinking"] = {"type": "disabled"}
    elif provider in {"opencode", "opencode-go"} or "opencode.ai" in base_url:
        payload["reasoning_effort"] = "low" if effort in {"none", "minimal"} else ("high" if effort == "medium" else effort)


async def request_markdown(
    model: dict[str, Any],
    prompt: str,
    max_tokens: int | None = None,
    *,
    reasoning_effort: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, dict]:
    """Call the configured model API once and collect its Markdown response.

    API error details are intentionally excluded from logs because remote error
    bodies can contain submitted documents. Responses and usage are saved locally.
    """
    payload = {"model": model["model"], "messages": [
        {"role": "system", "content": (Path(__file__).resolve().parent.parent / "references/audit-system.md").read_text(encoding="utf-8")},
        {"role": "user", "content": prompt},
    ], "stream": True, "stream_options": {"include_usage": True}}
    effective_max_tokens = _effective_max_tokens(model, max_tokens)
    if effective_max_tokens is not None:
        payload["max_tokens"] = effective_max_tokens
    elif (
        str(model.get("provider") or "").lower() == "openrouter"
        or "openrouter.ai" in str(model.get("base_url") or "").lower()
    ):
        payload["max_tokens"] = 16384
    _apply_cli_reasoning_effort(payload, model, reasoning_effort)
    chunks: list[str] = []
    usage: dict = {}
    finish = None

    async def _do_stream(http_client: httpx.AsyncClient) -> None:
        nonlocal usage, finish
        async with http_client.stream("POST", model["base_url"].rstrip("/") + "/chat/completions",
                                      headers={"Authorization": "Bearer " + model["api_key"]}, json=payload) as response:
            if response.status_code != 200:
                raise _safe_request_error(f"Model API rejected audit request (HTTP {response.status_code})", usage)
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                value = line[5:].strip()
                if value == "[DONE]":
                    break
                try:
                    event = json.loads(value)
                except json.JSONDecodeError:
                    raise _safe_request_error("Model API returned a malformed stream event", usage) from None
                if event.get("error"):
                    raise _safe_request_error("Model API reported a streaming failure", usage)
                if event.get("usage"):
                    usage = event["usage"]
                for choice in event.get("choices", []):
                    text = choice.get("delta", {}).get("content")
                    if isinstance(text, str):
                        chunks.append(text)
                    if choice.get("finish_reason") is not None:
                        finish = choice["finish_reason"]

    if client is not None:
        await _do_stream(client)
    else:
        async with httpx.AsyncClient(timeout=None) as owned_client:
            await _do_stream(owned_client)
    text = "".join(chunks)
    if finish != "stop" or not text.strip():
        raise _safe_request_error(
            f"Model response is incomplete (finish_reason={finish or 'missing'}, has_content={bool(text.strip())})",
            usage,
        )
    return text, usage


async def request_visual(
    model: dict[str, Any],
    prompt: str,
    images: list[dict[str, Any]],
    max_tokens: int | None = None,
    *,
    reasoning_effort: str | None = None,
    client: httpx.AsyncClient | None = None,
    return_usage: bool = False,
) -> Any:
    """Call the configured image-capable model with prepared page images."""
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for image in images:
        media_type = str(image.get("media_type") or "image/png")
        encoded = base64.b64encode(image["data"]).decode("ascii")
        content.append({"type": "text", "text": f"Image {image.get('identifier', '')} (Page {image.get('page', '')})"})
        content.append({"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}})
    payload: dict[str, Any] = {
        "model": model["model"],
        "messages": [
            {"role": "system", "content": (Path(__file__).resolve().parent.parent / "references/audit-system.md").read_text(encoding="utf-8")},
            {"role": "user", "content": content},
        ],
        "stream": False,
    }
    effective_max_tokens = _effective_max_tokens(model, max_tokens)
    if effective_max_tokens is not None:
        payload["max_tokens"] = effective_max_tokens
    elif (
        str(model.get("provider") or "").lower() == "openrouter"
        or "openrouter.ai" in str(model.get("base_url") or "").lower()
    ):
        payload["max_tokens"] = 6144
    _apply_cli_reasoning_effort(payload, model, reasoning_effort)
    try:
        if client is not None:
            response = await client.post(
                model["base_url"].rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + model["api_key"]},
                json=payload,
            )
        else:
            async with httpx.AsyncClient(timeout=None) as owned_client:
                response = await owned_client.post(
                    model["base_url"].rstrip("/") + "/chat/completions",
                    headers={"Authorization": "Bearer " + model["api_key"]},
                    json=payload,
                )
    except httpx.HTTPError as exc:
        raise _safe_request_error(f"Visual model API transport failed ({type(exc).__name__})") from None
    if response.status_code != 200:
        raise _safe_request_error(f"Visual model rejected audit request (HTTP {response.status_code})", {})
    try:
        data = response.json()
    except (TypeError, ValueError):
        raise _safe_request_error("Visual model returned malformed JSON") from None
    if not isinstance(data, dict):
        raise _safe_request_error("Visual model returned an invalid response")
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    if not isinstance(choice, dict):
        choice = {}
    message = choice.get("message")
    text = message.get("content") if isinstance(message, dict) else None
    finish_reason = choice.get("finish_reason")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if finish_reason != "stop" or not isinstance(text, str) or not text.strip():
        raise _safe_request_error(
            f"Visual model response is incomplete (finish_reason={finish_reason or 'missing'}, "
            f"has_content={bool(isinstance(text, str) and text.strip())})",
            usage,
        )
    if return_usage:
        return text, usage
    return text


def validate_markdown(markdown: str, required_rule_ids: list[str] | None = None,
                      rule_severities: dict[str, str] | None = None) -> str:
    """Check the output container only, without making audit judgments."""
    text = markdown.strip()
    outer_fence = re.match(
        r"^(`{3,}|~{3,})(?:markdown|md)?[ \t]*\r?\n([\s\S]*?)\r?\n\1[ \t]*$",
        text, re.IGNORECASE,
    )
    if outer_fence:
        text = outer_fence.group(2).strip()
    text = normalize_review_detail_reasons(text)
    text = _canonicalize_confirmed_finding_coverage(text)
    visible = re.sub(r"(?ms)^[ \t]{0,3}(```|~~~)[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$", "", text)
    if not re.search(r"(?m)^#{1,6}[ \t]+\S", visible):
        raise ValueError("Model response is not a complete Markdown report")
    from _rules import load_rules
    incomplete = []
    rule_ids = load_rules().ids if required_rule_ids is None else required_rule_ids
    rows_by_rule = _coverage_rows(text, rule_ids)
    malformed = _malformed_coverage_rules(text)
    for rule_id in rule_ids:
        if rule_id in malformed or not _coverage_row_complete(rows_by_rule[rule_id]):
            incomplete.append(rule_id)
    if incomplete:
        raise ValueError("Model response has missing or incomplete coverage rows: " + ", ".join(incomplete))
    from audit_delivery import FINDING_RE
    finding_ids = [match.group(1) for match in FINDING_RE.finditer(text)]
    if len(finding_ids) != len(set(finding_ids)):
        raise ValueError("Model response contains duplicate finding identifiers")
    return text


def _candidate_disposition_table_complete(markdown: str) -> bool:
    """Return whether the explicit candidate table contains each disposition."""
    header = re.search(
        r"(?m)^\|\s*原候选编号\s*\|.*全局复核结果.*最终问题编号.*\|\s*$", markdown,
    )
    if not header:
        return False
    lines = markdown[header.end():].splitlines()
    rows: list[list[str]] = []
    for line in lines:
        if not line.lstrip().startswith("|"):
            if rows:
                break
            continue
        cells = [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
        if not cells or all(re.fullmatch(r"-+", cell) for cell in cells):
            continue
        rows.append(cells)
    return bool(rows) and all(
        len(cells) >= 5 and cells[0] and cells[3] and cells[4]
        for cells in rows
    )


def _report_completeness_warnings(markdown: str, required_rule_ids: list[str]) -> list[str]:
    """Describe missing model output without interpreting any business result."""
    markdown = _canonicalize_confirmed_finding_coverage(markdown)
    warnings: list[str] = []
    overall_match = re.search(r"(?m)^\*\*总评\s*[：:]\s*([^*\n]+)\*\*", markdown)
    if not overall_match or not overall_match.group(1).strip() or "<" in overall_match.group(1):
        warnings.append("overall_verdict_missing")
    if ("模型未提供部分候选处置结论" in markdown
            and not _candidate_disposition_table_complete(markdown)):
        warnings.append("candidate_disposition_missing")
    if not find_rule_tables(markdown, full_report=True):
        warnings.append("coverage_table_missing")
    rows_by_rule = _coverage_rows(markdown, required_rule_ids)
    malformed = _malformed_coverage_rules(markdown)
    for rule_id in required_rule_ids:
        if rule_id in malformed or not _coverage_row_complete(rows_by_rule[rule_id]):
            warnings.append(f"coverage_row_missing:{rule_id}")
    return warnings


def _input_dependency_warnings(markdown: str, ruleset: Any,
                               materials: list[dict[str, Any]] | None) -> list[str]:
    """Flag model PASS rows whose declared material dependency was not supplied."""
    if materials is None:
        return []
    from audit_materials import material_availability
    available = material_availability(materials)["kinds"]
    rows = _coverage_rows(markdown, ruleset.ids)
    warnings = []
    for rule_id, rule in ruleset.rules.items():
        raw_requires = rule.get("requires") or []
        requires = {raw_requires} if isinstance(raw_requires, str) else set(raw_requires)
        missing = sorted(requires & {"standard", "ledger", "materials"} - available)
        if missing and len(rows[rule_id]) == 1:
            cells = [cell.strip().strip("`* ") for cell in split_cells(rows[rule_id][0])[1:]]
            if len(cells) >= 4 and cells[3].startswith("通过"):
                warnings.append(f"input_dependency_missing:{rule_id}:{','.join(missing)}")
    return warnings


def _report_resource(name: str, **values: str) -> str:
    from audit_project_prompts import render_report_template
    return render_report_template(name, **values).strip()


def _sync_published_markdown(result: dict[str, Any], markdown_path: Path) -> str | None:
    """Sync the delivery-gated Markdown to the canonical published report path."""
    published_path = result.get("published_markdown")
    if not isinstance(published_path, str) or not published_path.strip():
        return None
    source = Path(published_path)
    if not source.is_absolute():
        source = markdown_path.parent / source
    if not source.is_file():
        return None
    try:
        content = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if not content.strip():
        return None
    if source.resolve() != markdown_path.resolve():
        markdown_path.write_text(content, encoding="utf-8")
    result["published_markdown_path"] = str(markdown_path.resolve())
    return content


def _gate_after_delivery_failure(markdown: str, result: dict[str, Any]) -> str:
    """Fail closed on publication evidence when delivery returns no gated Markdown."""
    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    from evidence_publication import apply_evidence_publication_gate
    findings = result.get("findings")
    return apply_evidence_publication_gate(markdown, findings if isinstance(findings, list) else [],
                                           verified_merge_targets=result.get("verified_merge_targets"))


_COVERAGE_COLUMNS = ("rule_id", "module", "item", "severity", "result", "basis")


def _canonical_coverage_row(table: Any, row: Any) -> str:
    """Project schema columns into the validation order without altering the source table."""
    cells = [row.cells[table.columns[name]] if table.columns[name] < len(row.cells) else ""
             for name in _COVERAGE_COLUMNS]
    return "| " + " | ".join(cells) + " |"


def _coverage_rows(markdown: str, required_rule_ids: list[str], *,
                   preserve_layout: bool = False) -> dict[str, list[str]]:
    """Collect all authorized result rows, retaining duplicates for completeness checks."""
    rows_by_rule: dict[str, list[str]] = {rule_id: [] for rule_id in required_rule_ids}
    for table in find_rule_tables(markdown, full_report=True):
        for row in table.rows:
            rule_id = row.cells[table.columns["rule_id"]].strip("`*_ ")
            if rule_id in rows_by_rule:
                rows_by_rule[rule_id].append(
                    markdown[row.start:row.end] if preserve_layout else _canonical_coverage_row(table, row)
                )
    return rows_by_rule


def _malformed_coverage_rules(markdown: str) -> set[str]:
    """Keep ambiguous column counts from being accepted after projection."""
    return {
        row.cells[table.columns["rule_id"]].strip("`*_ ")
        for table in find_rule_tables(markdown, full_report=True)
        for row in table.rows if len(row.cells) != len(table.headers)
    }


_COVERAGE_RESULT = re.compile(
    r"^(?:不通过|通过|不适用|待复核|证据不足|N/?A)(?:[（(][^（）()]*[）)])?$",
    re.IGNORECASE,
)


def _coverage_result_is_recognized(value: str) -> bool:
    """Accept only complete coverage states, optionally followed by a short note."""
    return _COVERAGE_RESULT.fullmatch(value.strip()) is not None


def _canonicalize_confirmed_finding_coverage(markdown: str) -> str:
    """Map explicit confirmed Finding references to the rule-level FAIL synonym."""
    from audit_workflow import _finding_rule_ids
    from finding_ids import FINDING_ID_PATTERN

    appendix = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", markdown)
    main_markdown = markdown[:appendix.start()] if appendix else markdown
    lines = main_markdown.splitlines()
    finding_rules = _finding_rule_ids(main_markdown)
    confirmed_issue_rows: set[tuple[str, str]] = set()
    confirmed_dispositions: set[tuple[str, str]] = set()
    main_dispositions: dict[tuple[str, str], set[str]] = {}
    tables: list[tuple[list[str], list[list[str]]]] = []
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        table_lines = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            table_lines.append(lines[index])
            index += 1
        if len(table_lines) < 2:
            continue
        header = [cell.strip().strip("`* ") for cell in table_lines[0].strip().strip("|").split("|")]
        rows = [
            [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
            for line in table_lines[2:]
        ]
        tables.append((header, rows))

    for header, rows in tables:
        result_label = next((label for label in ("复核结果", "处置", "全局复核结果") if label in header), None)
        result_column = header.index(result_label) if result_label else None
        rule_column = header.index("规则号") if "规则号" in header else None
        id_labels = ("问题编号", "FID", "最终问题编号", "序号/FID", "原候选编号")
        id_columns = [header.index(label) for label in id_labels if label in header]
        if result_column is None or not id_columns:
            continue
        for cells in rows:
            if result_column >= len(cells) or (rule_column is not None and rule_column >= len(cells)):
                continue
            rule_match = (re.fullmatch(r"[A-Z]\d{2,}", cells[rule_column])
                          if rule_column is not None else None)
            if rule_column is not None and not rule_match:
                continue
            status = cells[result_column]
            for id_column in id_columns:
                if id_column >= len(cells):
                    continue
                finding_match = re.fullmatch(FINDING_ID_PATTERN, cells[id_column])
                if not finding_match:
                    continue
                matched_rules = ([rule_match.group(0)] if rule_match else
                                 sorted(finding_rules.get(finding_match.group(0), set())))
                for rule_id in matched_rules:
                    pair = (finding_match.group(0), rule_id)
                    main_dispositions.setdefault(pair, set()).add(status)
                    if ("问题编号" in header and "规则号" in header and "复核结果" in header
                            and status == "成立" and id_column == header.index("问题编号")):
                        confirmed_issue_rows.add(pair)
                    if "原候选编号" in header and status == "成立":
                        confirmed_dispositions.add(pair)

    confirmed = {
        (finding_id, rule_id)
        for finding_id, rule_id in confirmed_issue_rows & confirmed_dispositions
        if rule_id in finding_rules.get(finding_id, set())
        and main_dispositions.get((finding_id, rule_id)) == {"成立"}
    }
    if not confirmed:
        return markdown

    replacements: list[tuple[int, int, str]] = []
    for table in find_rule_tables(markdown, full_report=True):
        for row in table.rows:
            result_index = table.columns["result"]
            if result_index >= len(row.cells):
                continue
            rule_id = row.cells[table.columns["rule_id"]].strip("`*_ ")
            reference_match = re.fullmatch(
                rf"成立[（(](?P<ids>{FINDING_ID_PATTERN}(?:\s*[、,，]\s*{FINDING_ID_PATTERN})*)[）)]",
                row.cells[result_index].strip("`*_ "),
            )
            if not reference_match:
                continue
            finding_ids = re.findall(FINDING_ID_PATTERN, reference_match.group("ids"))
            if finding_ids and all((finding_id, rule_id) in confirmed for finding_id in finding_ids):
                cells = list(row.cells)
                cells[result_index] = "不通过"
                replacements.append((row.start, row.end, "| " + " | ".join(cells) + " |"))
    for start, end, replacement in reversed(replacements):
        markdown = markdown[:start] + replacement + markdown[end:]
    return markdown


def _coverage_has_placeholder(cells: list[str]) -> bool:
    """Allow Markdown line breaks but reject unfilled template fields."""
    content = re.sub(r"<br\s*/?>", "", "|".join(cells), flags=re.IGNORECASE)
    return re.search(r"<[^>]+>", content) is not None


def _coverage_row_complete(rows: list[str]) -> bool:
    if len(rows) != 1:
        return False
    cells = [cell.strip().strip("`* ") for cell in split_cells(rows[0])[1:]]
    return (
        len(cells) >= 5
        and _coverage_result_is_recognized(cells[3])
        and bool(cells[4])
        and not _coverage_has_placeholder(cells)
    )


def _source_rows_as_table_data(rows: list[str]) -> str:
    return "<br>".join(html.escape(row, quote=False).replace("|", "&#124;") for row in rows)


def _strip_summary_provenance(markdown: str) -> str:
    """Remove the internal summary contract from publication-only Markdown."""
    from audit_summary_provenance import strip_summary_provenance

    return strip_summary_provenance(markdown)


def _saved_summary_source_markdown(output_dir: Path) -> str | None:
    """Read the completed summary response, falling back only for legacy manifests."""
    workflow_path = output_dir / "workflow.json"
    if not workflow_path.exists() and not workflow_path.is_symlink():
        workflow = {}
    else:
        try:
            workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None
        if not isinstance(workflow, dict):
            return None

    summary = workflow.get("summary")
    has_selection = isinstance(summary, dict) and "completed_response_file" in summary
    selected_name = summary.get("completed_response_file") if has_selection else "audit-main-raw.md"
    if (not isinstance(selected_name, str) or not selected_name
            or selected_name in {".", ".."} or "/" in selected_name or "\\" in selected_name
            or not re.fullmatch(r"[A-Za-z0-9_.-]+\.md", selected_name)):
        return None

    selected_path = output_dir / selected_name
    try:
        output_root = output_dir.resolve(strict=True)
        resolved_path = selected_path.resolve(strict=True)
        if (selected_path.is_symlink() or not resolved_path.is_file()
                or resolved_path.parent != output_root):
            return None
        return _strip_summary_provenance(resolved_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        # A manifest selection is authoritative: never fall back to a known-stale
        # first attempt if its completed response artifact is missing or unreadable.
        return None


def normalize_publishable_report(
    markdown: str,
    required_rule_ids: list[str],
    rules_dir: Path | None = None,
    *,
    preserved_source_markdown: str | None = None,
    materials: list[dict[str, Any]] | None = None,
    ruleset: Any = None,
) -> str:
    """Preserve model conclusions and mark every absent or malformed conclusion pending."""
    text = markdown.strip()
    outer_fence = re.match(
        r"^(`{3,}|~{3,})(?:markdown|md)?[ \t]*\r?\n([\s\S]*?)\r?\n\1[ \t]*$",
        text, re.IGNORECASE,
    )
    if outer_fence:
        text = outer_fence.group(2).strip()

    # Apply the same publish-time guard used by validation so saved/regenerated
    # reports cannot retain a wholly generic REVIEW reason in finding details.
    text = normalize_review_detail_reasons(text)
    text = _canonicalize_confirmed_finding_coverage(text)

    from _rules import load_rules
    rule_set = ruleset or (load_rules(rules_dir) if rules_dir is not None else load_rules())
    from audit_materials import material_availability
    available_kinds = material_availability(materials)["kinds"] if materials is not None else None
    original = text
    if not re.search(r"(?m)^#{1,6}[ \t]+\S", text):
        text = _report_resource("incomplete-title.md") + "\n\n" + text

    verdict_match = re.search(r"(?m)^\*\*总评\s*[：:]\s*([^*\n]*?)\s*\*\*", text)
    verdict_missing = not verdict_match or not verdict_match.group(1).strip() or "<" in verdict_match.group(1)
    if verdict_missing:
        verdict_line = _report_resource("pending-overall.md")
        if verdict_match:
            text = text[:verdict_match.start()] + verdict_line + text[verdict_match.end():]
        else:
            total_heading = re.search(r"(?m)^#{1,3}[^\n]*总评[^\n]*$", text)
            if total_heading:
                following_heading = re.search(r"(?m)^#{1,3}\s+", text[total_heading.end():])
                insert_at = total_heading.end() + following_heading.start() if following_heading else len(text)
                text = text[:insert_at].rstrip() + "\n\n" + verdict_line + "\n\n" + text[insert_at:].lstrip()
            else:
                text = text.rstrip() + "\n\n" + _report_resource("pending-overall-section.md") + "\n\n" + verdict_line + "\n"

    # Identify tables by schema. Chapter wording and ordering are presentation only.
    tables = find_rule_tables(text, full_report=True)
    rows_by_rule = _coverage_rows(text, required_rule_ids)
    malformed = _malformed_coverage_rules(text)
    preserved_source_text = (_canonicalize_confirmed_finding_coverage(preserved_source_markdown)
                             if preserved_source_markdown else "")
    preserved_source_rows = _coverage_rows(preserved_source_text, required_rule_ids)
    original_rows = _coverage_rows(text, required_rule_ids, preserve_layout=True)
    original_source_rows = _coverage_rows(preserved_source_text, required_rule_ids, preserve_layout=True)
    malformed_source = _malformed_coverage_rules(preserved_source_text)
    pending_rows: list[str] = []
    for rule_id in required_rule_ids:
        rows = rows_by_rule[rule_id]
        cells = [cell.strip().strip("`* ") for cell in split_cells(rows[0])[1:]] if len(rows) == 1 else []
        source_rows = preserved_source_rows.get(rule_id, [])
        source_incomplete = bool(source_rows) and (rule_id in malformed_source or not _coverage_row_complete(source_rows))
        evidence_rows = original_source_rows[rule_id] if source_incomplete else (
            original_rows[rule_id] if rows and (rule_id in malformed or not _coverage_row_complete(rows)) else []
        )
        raw_requires = rule_set.rules.get(rule_id, {}).get("requires") or []
        requires = {raw_requires} if isinstance(raw_requires, str) else set(raw_requires)
        missing_dependencies = sorted(
            requires
            & {"standard", "ledger", "materials"} - (available_kinds or set())
        ) if available_kinds is not None else []
        dependency_blocked = bool(missing_dependencies and len(rows) == 1 and len(cells) >= 4
                                  and cells[3].startswith("通过"))
        valid = rule_id not in malformed and not source_incomplete and not dependency_blocked and (
            len(rows) == 1 and len(cells) >= 5
            and _coverage_result_is_recognized(cells[3])
            and bool(cells[4]) and not _coverage_has_placeholder(cells)
        )
        if valid:
            continue
        rule = getattr(rule_set, "rules", {}).get(rule_id, {})
        metadata_rows = source_rows if source_incomplete else rows
        evidence_cells = [cell.strip().strip("`* ") for cell in split_cells(metadata_rows[0])[1:]] if metadata_rows else []
        row_cells = cells if cells else evidence_cells
        module = str((row_cells[0] if len(row_cells) > 0 else "") or rule.get("module") or _report_resource("pending-rule-module.md"))
        name = str((row_cells[1] if len(row_cells) > 1 else "") or rule.get("name") or rule.get("title") or _report_resource("pending-rule-name.md"))
        severity = str((row_cells[2] if len(row_cells) > 2 else "") or rule.get("severity") or _report_resource("pending-rule-severity.md"))
        status = _report_resource("pending-rule-status.md")
        if dependency_blocked:
            evidence_rows = original_rows[rule_id]
        if dependency_blocked:
            input_labels = {"standard": "检测标准", "ledger": "设备台账", "materials": "配套材料"}
            reason = _report_resource(
                "pending-reason-input-missing.md",
                ORIGINAL_ROWS=_source_rows_as_table_data(evidence_rows),
                MISSING_INPUTS=", ".join(input_labels.get(kind, kind) for kind in missing_dependencies),
            )
        elif len(cells) >= 4 and cells[3] and not _coverage_result_is_recognized(cells[3]):
            reason = _report_resource(
                "pending-reason-unrecognized-status.md", ORIGINAL_STATUS=cells[3].replace("|", "&#124;"),
            )
        elif evidence_rows:
            reason = _report_resource(
                "pending-reason-preserved.md", ORIGINAL_ROWS=_source_rows_as_table_data(evidence_rows),
            )
        else:
            reason = _report_resource("pending-reason-missing.md" if not rows else "pending-reason-malformed.md")
        pending_rows.append(_report_resource(
            "pending-coverage-row.md", RULE_ID=rule_id, MODULE=module, CHECK=name,
            SEVERITY=severity, STATUS=status, REASON=reason,
        ))

    # Edit only identified table rows, preserving column order, extra fields and prose.
    pending_by_rule = {split_cells(row)[0].strip("`*_ "): row for row in pending_rows}
    emitted: set[str] = set()
    replacements: list[tuple[int, int, str]] = []
    for table in tables:
        for row in table.rows:
            rule_id = row.cells[table.columns["rule_id"]].strip("`*_ ")
            if rule_id not in rows_by_rule:
                continue
            if rule_id in emitted:
                replacements.append((row.start, row.end, ""))
                continue
            emitted.add(rule_id)
            cells = list(row.cells)
            if rule_id in pending_by_rule:
                canonical = split_cells(pending_by_rule[rule_id])
                cells.extend([""] * (len(table.headers) - len(cells)))
                cells = cells[:len(table.headers)]
                for name, value in zip(_COVERAGE_COLUMNS, canonical):
                    cells[table.columns[name]] = value
            result_index, basis_index = table.columns["result"], table.columns["basis"]
            if cells[result_index].strip("`*_ ").startswith("待复核"):
                cells[basis_index] = ensure_specific_review_reason(cells[basis_index])
            replacement = "| " + " | ".join(cells) + " |"
            replacements.append((row.start, row.end, replacement))

    missing_rows = [row for rule_id, row in pending_by_rule.items() if rule_id not in emitted]
    if tables:
        first = tables[0]
        header_width = len(split_cells(text[first.start:].splitlines()[0]))
        additions = []
        for row in missing_rows:
            cells = [""] * header_width
            for name, value in zip(_COVERAGE_COLUMNS, split_cells(row)):
                cells[first.columns[name]] = value
            additions.append("| " + " | ".join(cells) + " |")
        if additions:
            # Apply insertions before row edits at the same ending offset.
            replacements.append((first.end, first.end, "\n" + "\n".join(additions)))
        for start, end, replacement in sorted(replacements, reverse=True):
            text = text[:start] + replacement + text[end:]
    else:
        table = _report_resource("pending-coverage-header.md")
        if missing_rows:
            table += "\n" + "\n".join(missing_rows)
        appendix = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", text)
        insert_at = appendix.start() if appendix else len(text)
        text = (text[:insert_at].rstrip() + "\n\n" + _report_resource("pending-coverage-heading.md")
                + "\n\n" + table + "\n\n" + text[insert_at:])

    warnings = _report_completeness_warnings(original, required_rule_ids)
    if not warnings and _candidate_disposition_table_complete(original):
        text = re.sub(
            r"(?m)^>\s*报告已生成，部分结果待复核：模型未提供部分候选处置结论；[^\n]*\n?",
            "", text,
        )
    if warnings or verdict_missing:
        if "报告已生成，部分结果待复核" not in text:
            notice = _report_resource("incomplete-notice.md")
            first_heading = re.search(r"(?m)^#{1,6}[ \t]+", text)
            insert_at = first_heading.start() if first_heading else 0
            text = text[:insert_at] + notice + "\n\n" + text[insert_at:]
    return text.strip()


def _apply_source_identity(markdown: str, source_metadata: dict[str, Any] | None) -> str:
    """Replace model-supplied upload identity with values from the document record."""
    if not source_metadata:
        return markdown
    section = re.search(r"(?m)^##\s*1[.、 ]*审核对象\s*$", markdown)
    filename = str(source_metadata.get("file_name") or "").replace("|", r"\|").replace("`", r"\`")
    report_no = str(source_metadata.get("report_no") or "").strip().replace("|", r"\|").replace("`", r"\`")
    size = source_metadata.get("size")
    sha256 = str(source_metadata.get("sha256") or "").strip()
    values: dict[str, str] = {}
    if filename:
        values["文件名"] = f"`{filename}`"
    if report_no and report_no not in {"—", "-", "未提供"}:
        values["报告编号"] = report_no
    if size is not None and str(size).strip():
        try:
            values["文件大小"] = f"{int(size):,} bytes"
        except (TypeError, ValueError):
            values["文件大小"] = str(size)
    if sha256:
        values["SHA-256"] = f"`{sha256}`"
    source_format = str(source_metadata.get("source_format") or Path(str(source_metadata.get("file_name") or "")).suffix.lstrip(".")).lower()
    page_note = (
        "页码说明：本报告的页码是转换后审核 PDF 的物理页码；DOCX 转换可能重新分页，"
        "请勿直接当作原 Word/WPS 页码。可在脱敏 PDF 或证据截图中按此页码定位。"
        if source_format == "docx" else ""
    )
    if not section:
        rows = "\n".join(
            _report_resource("source-identity-row.md", LABEL=label, VALUE=value)
            for label, value in values.items()
        )
        object_section = _report_resource("source-identity-section.md", ROWS=rows)
        notice = page_note + "\n\n" if page_note and page_note not in markdown else ""
        title = re.search(r"(?m)^#{1,6}[ \t]+[^\n]+$", markdown)
        if title:
            return markdown[:title.end()] + "\n\n" + notice + object_section + "\n\n" + markdown[title.end():].lstrip()
        return notice + object_section + "\n\n" + markdown

    prefix = markdown[:section.start()]
    if page_note and page_note not in markdown:
        prefix = prefix.rstrip() + "\n\n" + page_note + "\n\n"
    following = re.search(r"(?m)^#{1,2}\s+", markdown[section.end():])
    end = section.end() + following.start() if following else len(markdown)
    object_text = markdown[section.start():end]
    tail = markdown[end:]
    for label, value in values.items():
        pattern = re.compile(rf"(?m)^(\|\s*{re.escape(label)}\s*\|\s*)([^\n]*?)(\s*\|\s*)$")
        row = f"| {label} | {value} |"
        if pattern.search(object_text):
            object_text = pattern.sub(lambda match: f"{match.group(1)}{value}{match.group(3)}", object_text, count=1)
        else:
            object_text = object_text.rstrip() + "\n" + row + "\n"
    return prefix + object_text + tail


def _source_pagination_context(source_metadata: dict[str, Any] | None) -> str:
    """Render the trusted source-pagination prompt context from preparation metadata."""
    template_path = Path(__file__).resolve().parent.parent / "references/source-pagination-context.md"
    source = source_metadata or {}
    source_format = str(source.get("source_format") or "unknown").lower()
    if source_format not in {"pdf", "docx"}:
        source_format = "unknown"
    renderer = str(source.get("conversion_renderer") or "unknown")
    if renderer not in {"none (source PDF)", "LibreOffice", "Microsoft Word"}:
        renderer = "unknown"
    pagination_basis = str(source.get("pagination_basis") or "unknown")
    if pagination_basis not in {
        "source_pdf_page_count_only", "converted_docx_pdf_physical_page_index",
    }:
        pagination_basis = "unknown"
    matches = source.get("pagination_matches_source") is True
    source_page_count = source.get("source_page_count")
    if isinstance(source_page_count, bool) or not isinstance(source_page_count, int) or source_page_count < 1:
        source_page_count_text = "unknown"
    else:
        source_page_count_text = str(source_page_count)
    page_count = source.get("prepared_page_count")
    if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 1:
        page_count_text = "unknown"
    else:
        page_count_text = str(page_count)
    automatic_numbering = source.get("has_automatic_numbering")
    automatic_numbering_text = "N/A" if source_format == "pdf" else (
        "true" if automatic_numbering is True else "false" if automatic_numbering is False else "unknown"
    )
    page_fields = source.get("has_page_number_fields")
    page_fields_text = "N/A" if source_format == "pdf" else (
        "true" if page_fields is True else "false" if page_fields is False else "unknown"
    )
    template = Template(template_path.read_text(encoding="utf-8"))
    return template.substitute(
        SOURCE_FORMAT=source_format,
        CONVERSION_RENDERER=renderer,
        PAGINATION_MATCHES_SOURCE="true" if matches else "false / unverified",
        PAGINATION_BASIS=pagination_basis,
        SOURCE_PAGE_COUNT=source_page_count_text,
        PREPARED_PAGE_COUNT=page_count_text,
        HAS_AUTOMATIC_NUMBERING=automatic_numbering_text,
        HAS_PAGE_NUMBER_FIELDS=page_fields_text,
    )


async def render_saved_report(
    raw_markdown: str,
    output_dir: Path,
    source_pdf: Path,
    required_rule_ids: list[str],
    *,
    rules_dir: Path | None = None,
    source_metadata: dict[str, Any] | None = None,
    ruleset: Any = None,
) -> dict[str, Any]:
    """Regenerate a saved audit report using local formatting and delivery only."""
    from audit_delivery import deliver_report

    raw_markdown = _strip_summary_provenance(raw_markdown)
    output_dir.mkdir(parents=True, exist_ok=True)
    warnings = _report_completeness_warnings(raw_markdown, required_rule_ids)
    summary_markdown = _saved_summary_source_markdown(output_dir)
    if summary_markdown is not None:
        warnings.extend(_report_completeness_warnings(summary_markdown, required_rule_ids))
    prior_completion_path = output_dir / "completion.json"
    if prior_completion_path.is_file():
        try:
            prior_completion = json.loads(prior_completion_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            prior_completion = {}
        prior_warnings = prior_completion.get("warnings") if isinstance(prior_completion, dict) else []
        if isinstance(prior_warnings, list):
            delivery_only = {"delivery_evidence_incomplete", "docx_delivery_failed", "docx_render_fallback"}
            current_coverage_warnings = {
                item for item in warnings
                if isinstance(item, str) and item.startswith("coverage_row_missing:")
            }
            for item in prior_warnings:
                if not isinstance(item, str) or item in delivery_only:
                    continue
                if item.startswith("coverage_row_missing:"):
                    if item in current_coverage_warnings:
                        warnings.append(item)
                    continue
                warnings.append(item)
    warnings = list(dict.fromkeys(_display_warning(item) for item in warnings))
    materials_path = output_dir / "materials-used.json"
    try:
        saved_materials = json.loads(materials_path.read_text(encoding="utf-8")) if materials_path.is_file() else None
    except (OSError, UnicodeDecodeError, ValueError):
        saved_materials = None
    active_rules = ruleset
    if active_rules is None:
        from _rules import load_rules
        active_rules = load_rules(rules_dir) if rules_dir is not None else load_rules()
    workflow_path = output_dir / "workflow.json"
    try:
        saved_workflow = json.loads(workflow_path.read_text(encoding="utf-8")) if workflow_path.is_file() else {}
    except (OSError, UnicodeDecodeError, ValueError):
        saved_workflow = {}
    if isinstance(saved_workflow, dict):
        from saved_project_rules import refresh_saved_project_rule_answers
        raw_markdown, obsolete_warnings, refreshed_warnings = refresh_saved_project_rule_answers(
            raw_markdown, saved_workflow, output_dir, active_rules, saved_materials,
        )
        obsolete = set(obsolete_warnings)
        warnings = [warning for warning in warnings if warning not in obsolete]
        warnings.extend(refreshed_warnings)
    warnings.extend(_input_dependency_warnings(raw_markdown, active_rules, saved_materials))
    if summary_markdown:
        warnings.extend(_input_dependency_warnings(summary_markdown, active_rules, saved_materials))
    warnings = list(dict.fromkeys(warnings))
    from audit_workflow import canonicalize_combined_report_after_id_mapping
    normalized = normalize_publishable_report(
        canonicalize_combined_report_after_id_mapping(raw_markdown), required_rule_ids, rules_dir=rules_dir,
        preserved_source_markdown=summary_markdown,
        materials=saved_materials,
        ruleset=active_rules,
    )
    from finding_ids import normalize_published_finding_ids
    normalized, id_warnings = normalize_published_finding_ids(normalized)
    # Stable-ID mapping can make a main final finding and its project appendix
    # share an ID.  Demote only that mapped appendix copy before delivery.
    normalized = canonicalize_combined_report_after_id_mapping(normalized)
    warnings.extend(id_warnings)
    normalized = _apply_source_identity(normalized, source_metadata)
    normalized = normalized.replace("报告未完成", "报告已生成，部分结果待复核")
    if warnings and "报告已生成，部分结果待复核" not in normalized:
        normalized = _report_resource("incomplete-notice.md") + "\n\n" + normalized
    if warnings:
        block = _pipeline_incomplete_block(warnings)
        normalized = _insert_pipeline_incomplete_block(normalized, block)
    markdown_path = output_dir / "audit.md"
    markdown_path.write_text(normalized, encoding="utf-8")
    output_docx = output_dir / "audit-report.docx"
    try:
        result = await run_bg_audit(
            deliver_report, markdown_path, source_pdf, output_docx,
            selected_rules=getattr(active_rules, "selection_mode", "builtin") == "authorized_documents",
            **({"automatic_page_pair": True} if (source_metadata or {}).get("automatic_page_pair") else {}),
        )
    except Exception as exc:  # noqa: BLE001 - report regeneration remains explicitly reviewable
        result = {"report_file": None, "report_docx": None, "report_format": "docx",
                  "report_pdf": None, "errors": [type(exc).__name__], "evidence_errors": [], "findings": []}
        warnings.append("docx_delivery_failed")
    if not isinstance(result, dict):
        result = {"report_file": None, "report_docx": None, "report_format": "docx",
                  "report_pdf": None, "errors": ["invalid_delivery_result"],
                  "evidence_errors": [], "findings": []}
    published_markdown = _sync_published_markdown(result, markdown_path)
    publication_fallback = published_markdown is None
    normalized = published_markdown if published_markdown is not None else _gate_after_delivery_failure(normalized, result)
    if publication_fallback:
        markdown_path.write_text(normalized, encoding="utf-8")
    problems = _validate_delivery_result(result, output_dir, allow_incomplete=True)
    docx_missing = not _delivery_file_exists(result.get("report_docx") or result.get("report_file"), output_dir)
    evidence_problems = [problem for problem in problems if problem != "report DOCX is missing or empty"]
    fallback_source = markdown_path
    if publication_fallback:
        warnings.append("delivery_evidence_incomplete")
    if evidence_problems:
        warnings.append("delivery_evidence_incomplete")
        affected_ids = {
            match.group(0) for problem in evidence_problems
            if (match := re.search(r"F-[A-Za-z0-9-]+", problem))
        }
        for finding in result.get("findings", []):
            if isinstance(finding, dict) and finding.get("id") in affected_ids:
                finding["status"] = "error"
                finding["evidence_verified"] = False
                finding["verification_reason"] = _report_resource("missing-evidence-pending.md")
        if affected_ids:
            normalized = _gate_after_delivery_failure(normalized, result)
            markdown_path.write_text(normalized, encoding="utf-8")
            fallback_source = markdown_path
        if fallback_source.is_file():
            content = fallback_source.read_text(encoding="utf-8")
            if "证据截图未完整生成" not in content:
                fallback_source.write_text(
                    content.rstrip() + "\n\n" + _report_resource("evidence-incomplete.md") + "\n",
                    encoding="utf-8",
                )
    if docx_missing:
        warnings.extend(["docx_delivery_failed", "docx_render_fallback"])
        fallback_source = markdown_path
    warnings = list(dict.fromkeys(_display_warning(item) for item in warnings))
    if evidence_problems or docx_missing or publication_fallback:
        preview_path = await run_bg_audit(_render_report_docx_fallback, fallback_source, output_docx)
        if preview_path is None:
            warnings.append(_display_warning("html_preview_unavailable"))
        result.update({"report_file": str(output_docx), "report_docx": str(output_docx),
                       "report_format": "docx", "report_pdf": None,
                       "report_generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "report_html": str(preview_path) if preview_path else None,
                       "html": str(preview_path) if preview_path else None})
    result.update({
        "completion_status": "needs_review" if warnings else "complete",
        "warnings": warnings,
        "raw_response": "audit-raw.md" if (output_dir / "audit-raw.md").is_file() else None,
        "partial_response_files": sorted(
            path.relative_to(output_dir).as_posix()
            for path in output_dir.rglob("*-raw.*") if path.is_file()
        ),
    })
    final_problems = _validate_delivery_result(result, output_dir, allow_incomplete=True)
    if any(problem.startswith("report DOCX") or problem.startswith("report generation timestamp")
           for problem in final_problems):
        raise RuntimeError("Editable Word delivery failed validation: " + "; ".join(final_problems))
    (output_dir / "delivery.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "completion.json").write_text(
        json.dumps({key: result[key] for key in (
            "completion_status", "warnings", "raw_response", "partial_response_files",
        )}, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    return result


def _incomplete_report_shell(
    output_dir: Path, failure_type: str, required_rule_ids: list[str], rules_dir: Path | None = None,
) -> str:
    """Load a visible incomplete-report shell and list saved partial responses."""
    partial_paths = sorted(path for path in output_dir.rglob("*-raw.*")
                           if path.is_file() and path.name != "audit-raw.md"
                           and (not path.is_relative_to(output_dir / "visual")))
    partials = [path.relative_to(output_dir).as_posix() for path in partial_paths]
    partial_text = "\n".join(f"- `{path}`" for path in partials) if partials else _report_resource("no-partial-responses.md")
    shell = _report_resource("incomplete-audit.md", FAILURE_TYPE=failure_type, PARTIAL_FILES=partial_text)
    partial_appendix = []
    seen_finding_ids: set[str] = set()
    try:
        from audit_delivery import FINDING_RE
    except Exception:
        FINDING_RE = re.compile(r"(?!)")
    partial_paths.sort(key=lambda path: (
        0 if path.parent.name == "projects" else 1,
        0 if "retry" in path.name else 1,
        path.as_posix(),
    ))
    for path in partial_paths:
        body = _strip_summary_provenance(path.read_text(encoding="utf-8")).strip()
        if body:
            relative = path.relative_to(output_dir).as_posix()
            finding_ids = {match.group(1) for match in FINDING_RE.finditer(body)}
            duplicate_ids = finding_ids & seen_finding_ids
            heading = _report_resource("partial-response-heading.md", FILE=relative)
            if duplicate_ids:
                body = "\n".join("> " + line for line in body.splitlines())
            partial_appendix.append(f"\n\n{heading}\n\n{body}")
            seen_finding_ids.update(finding_ids)
    if partial_appendix:
        shell = shell.rstrip() + "\n\n" + _report_resource("incomplete-appendix-heading.md") + "\n" + "".join(partial_appendix)
    return normalize_publishable_report(_strip_summary_provenance(shell), required_rule_ids, rules_dir=rules_dir)


def _visual_failure_details(
    visual_dir: Path, completed_results: list[dict[str, Any]], *, group_size: int,
    report_page_count: int,
) -> str:
    """Describe every report page omitted from validated visual groups."""
    try:
        manifest = json.loads((visual_dir / "visual.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        manifest = {}
    if not isinstance(manifest, dict):
        manifest = {}
    page_count = manifest.get("page_count")
    if not isinstance(page_count, int) or page_count < 1:
        page_count = report_page_count
    if not isinstance(page_count, int) or page_count < 1:
        return _report_resource("visual-incomplete.md")
    completed_pages = {
        page for result in completed_results
        for page in result.get("pages", [])
        if isinstance(page, int) and 1 <= page <= page_count
    }
    skipped_no_image_pages = {
        int(item["page"])
        for item in (manifest.get("pages") or [])
        if isinstance(item, dict)
        and isinstance(item.get("page"), int)
        and item.get("status") == "skipped_no_image"
    }
    unavailable_pages = set(range(1, page_count + 1)) - completed_pages - skipped_no_image_pages
    if not unavailable_pages:
        return ""

    groups_by_number = {
        item.get("group"): item for item in manifest.get("errors", [])
        if isinstance(item, dict) and isinstance(item.get("group"), int)
    } if isinstance(manifest.get("errors"), list) else {}
    root_diagnostics = manifest.get("diagnostics")
    rows = []
    for group_number, start in enumerate(range(1, page_count + 1, group_size), start=1):
        group_pages = [page for page in range(start, min(start + group_size, page_count + 1))
                       if page in unavailable_pages]
        if not group_pages:
            continue
        error = groups_by_number.get(group_number)
        diagnostics = error.get("diagnostics") if isinstance(error, dict) else None
        if not isinstance(diagnostics, dict) and isinstance(root_diagnostics, dict) \
                and root_diagnostics.get("stage") == "preparation":
            diagnostics = root_diagnostics
        reason, trace = _visual_failure_reason(
            diagnostics, str(error.get("status") or "failed") if isinstance(error, dict) else "failed",
        )
        rows.append(_report_resource(
            "visual-failure-row.md", GROUP=str(group_number),
            PAGES=", ".join(map(str, group_pages)), REASON=reason, TRACE=trace,
        ))
    if not rows:
        return _report_resource("visual-incomplete.md")
    return _report_resource("visual-failure-heading.md") + "\n\n" + "\n".join(rows)


def _visual_failure_reason(diagnostics: Any, status: str = "failed") -> tuple[str, str]:
    """Map safe diagnostics to concise report text and optional trace fields."""
    try:
        reasons = json.loads(
            (Path(__file__).resolve().parent.parent / "references" / "report"
             / "visual-failure-reasons.json").read_text(encoding="utf-8"),
        )
    except (OSError, UnicodeError, json.JSONDecodeError):
        reasons = {}
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    category = str(diagnostics.get("category") or "")
    code = str(diagnostics.get("code") or "")
    stage = str(diagnostics.get("stage") or "")
    if stage == "preparation" or category == "preparation_error":
        if code == "material_image_missing":
            reason_key = "missing_image"
        elif code == "visual_page_markers_invalid":
            reason_key = "page_markers"
        elif code == "visual_pdf_invalid" or code == "visual_pdf_empty":
            reason_key = "pdf_invalid"
        elif code == "visual_page_render_failed" or code == "visual_render_settings_invalid":
            reason_key = "render_preparation"
        elif code in {"visual_prompt_build_failed", "material_image_prompt_build_failed"}:
            reason_key = "prompt_preparation"
        elif code == "material_image_read_failed":
            reason_key = "image_read"
        else:
            reason_key = "preparation"
    elif status == "cancelled" or category == "cancelled":
        reason_key = "cancelled"
    elif code == "visual_model_empty" or category == "empty_text":
        reason_key = "empty_text"
    elif category == "timeout":
        reason_key = "timeout"
    elif category in {"incomplete", "incomplete_output"}:
        reason_key = "incomplete_output"
    elif category in {"http", "provider_http_error", "upstream_http_error"}:
        reason_key = "http_error"
    elif category in {"agent_validation", "validation_error"}:
        reason_key = "agent_validation"
    elif category == "retry_exhausted":
        reason_key = "retry_exhausted"
    elif category in {"model_error", "provider_error"}:
        reason_key = "model_error"
    else:
        reason_key = "fallback"
    reason = reasons.get(reason_key, reasons.get("fallback", "")) if isinstance(reasons, dict) else ""
    trace_parts = []
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}", code):
        trace_parts.append(f"code={code}")
    response_metadata = diagnostics.get("response_metadata")
    http_status = diagnostics.get("status")
    if isinstance(response_metadata, dict):
        upstream_status = response_metadata.get("upstream_status")
        if isinstance(upstream_status, int) and 100 <= upstream_status <= 599:
            http_status = upstream_status
    if reason_key == "http_error" and isinstance(http_status, int) and 100 <= http_status <= 599:
        trace_parts.append(f"HTTP {http_status}")
    source = diagnostics.get("source")
    source_identifier = diagnostics.get("source_identifier")
    if isinstance(source, str) and len(source) <= 128 and "/" not in source and "\\" not in source:
        trace_parts.append(f"source={source}")
    if isinstance(source_identifier, str) and len(source_identifier) <= 160 and "\\" not in source_identifier:
        trace_parts.append(f"source_id={source_identifier}")
    source_identifiers = diagnostics.get("source_identifiers")
    if isinstance(source_identifiers, list):
        safe_ids = [value for value in source_identifiers[:5]
                    if isinstance(value, str) and len(value) <= 160 and "\\" not in value]
        if safe_ids:
            trace_parts.append("source_ids=" + ",".join(safe_ids))
    validation = diagnostics.get("validation")
    if isinstance(validation, dict):
        missing = validation.get("missing_pages")
        missing_count = validation.get("missing_page_count")
        if isinstance(missing, list) and all(type(page) is int and 1 <= page <= 1_000_000 for page in missing):
            if isinstance(missing_count, int) and missing_count > 30:
                trace_parts.append(f"missing_page_count={missing_count}")
            if missing:
                trace_parts.append("missing_pages=" + ",".join(map(str, missing[:30])))
    trace = f" ({', '.join(trace_parts)})" if trace_parts else ""
    return reason, trace


def _material_visual_failure(output_dir: Path, status: str) -> str:
    """Render a user-facing reason for unavailable embedded image transcription."""
    try:
        manifest = json.loads((output_dir / "material-visual.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        manifest = {}
    diagnostics = manifest.get("diagnostics") if isinstance(manifest, dict) else None
    if not isinstance(diagnostics, dict) and isinstance(manifest, dict):
        attempts = manifest.get("attempts")
        if isinstance(attempts, list):
            diagnostics = next((item.get("diagnostics") for item in attempts
                                if isinstance(item, dict) and isinstance(item.get("diagnostics"), dict)), None)
    status = str(manifest.get("status") or status) if isinstance(manifest, dict) else status
    reason, trace = _visual_failure_reason(diagnostics, status)
    return _report_resource("visual-material-failure.md", REASON=reason, TRACE=trace)


def _pipeline_incomplete_block(
    warnings: list[str], *, failure_type: str = "", visual_prepare_error: str | None = None,
    failed_materials: list[str] | None = None,
) -> str:
    """Render visible process status separately from the model's business verdict."""
    details: list[str] = []
    for warning in warnings:
        if warning == "overall_verdict_missing":
            detail = _report_resource("pipeline-detail-overall.md")
        elif warning.startswith("coverage_row_missing:"):
            detail = _report_resource("pipeline-detail-coverage.md", RULE_ID=warning.split(":", 1)[1])
        elif warning.startswith("input_dependency_missing:"):
            _, rule_id, dependencies = warning.split(":", 2)
            input_labels = {"standard": "检测标准", "ledger": "设备台账", "materials": "配套材料"}
            dependency_labels = ", ".join(
                input_labels.get(kind, kind) for kind in dependencies.split(",")
            )
            detail = _report_resource("pipeline-detail-input-dependency.md", RULE_ID=rule_id,
                                      DEPENDENCIES=dependency_labels)
        elif warning.startswith(("project_rule_missing:", "project_rule_malformed:",
                                 "project_rule_input_missing:")):
            parts = warning.split(":")
            rule_id = parts[1] if len(parts) > 1 else "未知规则"
            project_id = unquote(parts[2]) if len(parts) > 2 else "项目"
            resource = ("pipeline-project-rule-missing.md" if warning.startswith("project_rule_missing:") else
                        "pipeline-project-rule-malformed.md" if warning.startswith("project_rule_malformed:") else
                        "pipeline-project-rule-input-missing.md")
            values = {"PROJECT": project_id, "RULE_ID": rule_id}
            if warning.startswith("project_rule_input_missing:"):
                input_labels = {"standard": "检测标准", "ledger": "设备台账", "materials": "配套材料"}
                values["DEPENDENCIES"] = ", ".join(
                    input_labels.get(kind, kind)
                    for kind in (parts[3].split(",") if len(parts) > 3 else [])
                ) or "未提供"
            detail = _report_resource(resource, **values)
        elif warning.startswith("stage_provenance_pending:"):
            parts = warning.split(":", 2)
            stage = unquote(parts[1]) if len(parts) > 1 else "审核阶段"
            reason = unquote(parts[2]) if len(parts) > 2 else "来源位置未能核对。"
            detail = _report_resource("pipeline-detail-provenance.md", STAGE=stage, REASON=reason)
        elif warning == "coverage_table_missing":
            detail = _report_resource("pipeline-detail-coverage-all.md")
        elif warning == "candidate_disposition_missing":
            detail = _report_resource("pipeline-detail-disposition.md")
        elif warning.startswith(("finding_id_rule_unassigned:", "finding_id_rule_conflict:", "finding_id_duplicate_unassigned:")):
            detail = _report_resource(
                "pipeline-detail-finding-id-unassigned.md",
                FINDING_ID=warning.split(":", 1)[1],
            )
        elif warning == "report_text_unavailable":
            detail = _report_resource("pipeline-detail-text.md")
        elif warning.startswith("docx_table_supplement_"):
            detail = _report_resource("pipeline-detail-docx-tables.md")
        elif warning == "required_visual_stage_failed":
            detail = _report_resource(
                "pipeline-detail-visual.md",
                ERROR_TYPE=failure_type or _report_resource("pipeline-unknown-error-type.md"),
            )
        elif warning == "required_visual_stage_unavailable":
            detail = (_report_resource("pipeline-detail-visual-source.md", ERROR_TYPE=visual_prepare_error)
                      if visual_prepare_error else _report_resource("pipeline-detail-visual-missing.md"))
        elif warning == "local_image_facts_unavailable":
            detail = _report_resource(
                "pipeline-detail-image-facts.md",
                ERROR_TYPE=failure_type or _report_resource("pipeline-unknown-error-type.md"),
            )
        elif warning in {"audit_workflow_incomplete", "incomplete_report_shell"}:
            detail = _report_resource(
                "pipeline-detail-workflow.md",
                ERROR_TYPE=failure_type or _report_resource("pipeline-unknown-error-type.md"),
            )
        elif warning.startswith("reference_material_unavailable:"):
            filename = warning.split(":", 1)[1].replace("\r", " ").replace("\n", " ").replace("|", "\\|")
            detail = _report_resource("pipeline-detail-reference.md", FILENAME=filename)
        elif warning == "embedded_material_visual_stage_failed":
            detail = "参考资料中的部分嵌入图片未能完成视觉识别，涉及图片内容的规则请结合原资料人工核对。"
        elif warning == "summary_provenance_pending":
            detail = "部分审核说明中的参考资料引用未自动关联原文位置，审核结论已生成，请结合原文核对。"
        elif warning == "cross_review_provenance_pending":
            detail = "跨项目核查中部分参考资料引用未自动关联原文位置，请结合原文核对。"
        elif warning.startswith("project_provenance_pending:"):
            proj = unquote(warning.split(":", 1)[1]) or "部分检测项目"
            detail = f"检测项目 {proj} 的部分参考资料引用未自动关联原文位置，请结合原文核对。"
        elif warning.startswith("project_scope_unavailable:"):
            proj = unquote(warning.split(":", 1)[1]) or "部分检测项目"
            detail = f"检测项目 {proj} 未能完成自动审核，请重试未完成项目或结合原文人工核查。"
        elif warning in {"delivery_evidence_incomplete", "pdf_delivery_failed", "pdf_render_fallback",
                         "docx_delivery_failed", "docx_render_fallback"}:
            detail = _report_resource("pipeline-detail-delivery.md")
        else:
            detail = _report_resource("pipeline-detail-generic.md", STAGE=warning)
        details.append(_report_resource("pipeline-detail-item.md", DETAIL=detail))
    for filename in failed_materials or []:
        safe_name = filename.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
        detail = _report_resource("pipeline-detail-reference.md", FILENAME=safe_name)
        details.append(_report_resource("pipeline-detail-item.md", DETAIL=detail))
    unique_details = list(dict.fromkeys(details))
    if not unique_details:
        return ""
    return _report_resource("pipeline-incomplete.md", DETAILS="\n".join(unique_details))


def _insert_pipeline_incomplete_block(markdown: str, block: str) -> str:
    if not block or "## 流程状态" in markdown:
        return markdown
    title = re.search(r"(?m)^#{1,6}[ \t]+[^\n]+", markdown)
    if not title:
        return block + "\n\n" + markdown
    return markdown[:title.end()] + "\n\n" + block + "\n\n" + markdown[title.end():].lstrip()


def _display_warning(warning: str) -> str:
    """Convert finding-ID warning keys into user-readable completion text."""
    prefixes = ("finding_id_rule_unassigned:", "finding_id_rule_conflict:", "finding_id_duplicate_unassigned:")
    if warning.startswith(prefixes):
        finding_id = warning.split(":", 1)[1]
        return _report_resource(
            "pipeline-detail-finding-id-unassigned.md", FINDING_ID=finding_id
        ).strip()
    if warning.startswith("stage_provenance_pending:"):
        parts = warning.split(":", 2)
        stage = unquote(parts[1]) if len(parts) > 1 else "审核阶段"
        reason = unquote(parts[2]) if len(parts) > 2 else "来源位置未能核对。"
        return _report_resource("pipeline-detail-provenance.md", STAGE=stage, REASON=reason).strip()
    if warning == "html_preview_unavailable":
        return _report_resource("html-preview-unavailable.md").strip()
    return warning


def _apply_material_manifest(materials: list[dict[str, Any]],
                             material_manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Attach frozen source IDs and withhold files that do not match the frozen inputs."""
    if material_manifest is None:
        return materials
    entries = material_manifest.get("materials", []) if isinstance(material_manifest, dict) else []
    if not isinstance(entries, list):
        return materials
    unmatched = set(range(len(entries)))
    matches: dict[int, int] = {}
    for item_index, item in enumerate(materials):
        filename = str(item.get("filename") or "")
        digest = str(item.get("sha256") or "")
        exact = [index for index in unmatched
                 if str(entries[index].get("filename") or "") == filename
                 and digest and str(entries[index].get("sha256") or "") == digest]
        if exact:
            match_index = exact[0]
            matches[item_index] = match_index
            unmatched.remove(match_index)
    # Resolve same-name files by input order only after exact digest matches are consumed.
    for item_index, item in enumerate(materials):
        if item_index in matches:
            continue
        filename = str(item.get("filename") or "")
        ordered = [index for index in unmatched
                   if str(entries[index].get("filename") or "") == filename]
        if ordered:
            match_index = min(ordered, key=lambda index: abs(index - item_index))
            matches[item_index] = match_index
            unmatched.remove(match_index)
    annotated = []
    for item_index, item in enumerate(materials):
        if item_index not in matches:
            annotated.append({
                **item,
                "content": "[Material content withheld because it is not in the frozen input manifest.]",
                "read_error": "not_in_frozen_manifest",
            })
            continue
        entry = entries[matches[item_index]]
        item = {**item}
        for key in ("reference_id", "source", "attachment_id", "standard_id", "preprocessed_index"):
            if entry.get(key) is not None:
                item[key] = entry[key]
        material_type = entry.get("material_type")
        if material_type is not None:
            item["material_type"] = material_type
        kind = entry.get("kind")
        if kind is None:
            kind = {"test_standard": "standard", "equipment_ledger": "ledger"}.get(
                str(material_type), material_type,
            )
        if kind is not None:
            item["kind"] = kind
        expected_digest = str(entry.get("sha256") or "")
        if expected_digest:
            item["expected_sha256"] = expected_digest
        actual_digest = str(item.get("sha256") or "")
        if expected_digest and actual_digest and expected_digest != actual_digest:
            item["read_error"] = "sha256_mismatch"
            item["expected_sha256"] = expected_digest
            item["content"] = "[Material content withheld because its SHA-256 does not match the frozen input.]"
        annotated.append(item)
    # A manifest entry with no corresponding file is still a selected input and
    # must be visible as unavailable, especially for report-specific R46 checks.
    for index, entry in enumerate(entries):
        if index in unmatched:
            annotated.append({
                "filename": str(entry.get("filename") or "unknown material"),
                "kind": str(entry.get("kind") or "supplement"),
                "content": "[Selected material is unavailable; see read status.]",
                "sha256": "", "expected_sha256": str(entry.get("sha256") or ""),
                "source_position": [], "read_error": "selected_material_unavailable",
                **{key: entry[key] for key in (
                    "reference_id", "source", "attachment_id", "standard_id",
                ) if entry.get(key) is not None},
            })
    return annotated


def _failed_material_record(filename: str, error: Exception, digest: str) -> dict[str, Any]:
    """Keep an unreadable selected file visible to the model and R46 availability checks."""
    return {
        "filename": filename,
        "kind": "supplement",
        "content": "[Material body unavailable; see read status.]",
        "sha256": digest,
        "source_position": [],
        "read_error": type(error).__name__,
    }


def _next_material_reference_id(materials: list[dict[str, Any]]) -> str:
    """Allocate a generated M reference after all frozen material references."""
    existing = {str(item.get("reference_id") or "") for item in materials}
    numeric = [int(match.group(1)) for reference in existing
               if (match := re.fullmatch(r"M(\d+)", reference))]
    candidate = max(numeric, default=len(materials)) + 1
    while f"M{candidate:02d}" in existing:
        candidate += 1
    return f"M{candidate:02d}"


def _prepared_table_material(prepared: dict, pdf_path: Path, output_dir: Path,
                             source_sha256: str | None) -> dict[str, Any] | None:
    """Read and archive only the verified DOCX table supplement for this prepared PDF."""
    from docx_table_supplement import SUPPLEMENT_FILENAME, read_table_supplement

    record = prepared.get("table_supplement")
    if record is None:
        return None
    if not isinstance(record, dict):
        raise ValueError("Prepared table supplement is unavailable")
    pdf_path = pdf_path.resolve()
    data = read_table_supplement(pdf_path.parent, record)
    if data is None:
        return None
    if (prepared.get("source_format") != "docx" or prepared.get("pdf") != str(pdf_path)
            or not re.fullmatch(r"[0-9a-f]{64}", str(prepared.get("source_sha256") or ""))
            or (source_sha256 and source_sha256 != prepared["source_sha256"])
            or file_digest(pdf_path) != prepared.get("pdf_sha256")):
        raise ValueError("Prepared table supplement source mismatch")
    content = data.decode("utf-8")
    positions = []
    rows = 0
    for number, line in enumerate(content.splitlines(), 1):
        match = re.match(r"^表 (T\d+) \| (列参考 )?行 (\d+) \| ", line)
        if match is None:
            raise ValueError("Invalid prepared table supplement row")
        positions.append({"line": number, "table": match[1], "row": int(match[3])})
        rows += int(match[2] is None)
    if not rows or rows != record.get("row_count"):
        raise ValueError("Prepared table supplement row count mismatch")
    archived = output_dir / SUPPLEMENT_FILENAME
    if archived != pdf_path.with_name(SUPPLEMENT_FILENAME):
        archived.write_bytes(data)
    return {"filename": SUPPLEMENT_FILENAME, "kind": "docx-table-supplement",
            "source": "desensitized_report", "content": content,
            "sha256": record["sha256"], "source_position": positions}


def _annotate_embedded_image_identity(item: dict[str, Any], file: Path,
                                      material_manifest: dict[str, Any] | None,
                                      default_reference_id: str) -> dict[str, Any]:
    """Attach collision-safe source identity to every embedded image record."""
    entries = material_manifest.get("materials", []) if isinstance(material_manifest, dict) else []
    matches = [entry for entry in entries if isinstance(entry, dict)
               and str(entry.get("filename") or "") == file.name
               and str(entry.get("sha256") or "") == str(item.get("sha256") or "")]
    if len(matches) > 1:
        parent_matches = [entry for entry in matches if str(entry.get("standard_id") or "") in file.parts]
        matches = parent_matches
    entry = matches[0] if len(matches) == 1 else {}
    reference_id = str(entry.get("reference_id") or item.get("reference_id") or default_reference_id)
    document_id = str(entry.get("document_id") or entry.get("standard_id") or entry.get("attachment_id") or reference_id)
    for image in item.get("embedded_images") or []:
        if isinstance(image, dict):
            image.update({
                "source_filename": item.get("filename") or file.name,
                "source_reference_id": reference_id,
                "source_document_id": document_id,
                "identifier": f"{reference_id}:{item.get('filename') or file.name}:{image.get('sheet')}!{image.get('cell')}:{image.get('filename')}:{str(image.get('sha256') or '')[:12]}",
            })
    item["reference_id"] = reference_id
    return item


def _manifest_rule_sheets(file: Path, material_manifest: dict[str, Any] | None) -> set[str] | None:
    """Resolve worksheet filters only from one unambiguous hash/name manifest entry."""
    if not isinstance(material_manifest, dict):
        return None
    if not file.is_file():
        return None
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    entries = [entry for entry in material_manifest.get("materials", [])
               if isinstance(entry, dict)
               and str(entry.get("filename") or "") == file.name
               and str(entry.get("sha256") or "").lower() == digest.lower()]
    if len(entries) > 1:
        entries = [entry for entry in entries if str(entry.get("standard_id") or "") in file.parts]
    if len(entries) != 1:
        return None
    standard_id = str(entries[0].get("standard_id") or "")
    sources = material_manifest.get("rules", {}).get("sources", [])
    source_matches = [source for source in sources if isinstance(source, dict)
                      and str(source.get("document_id") or "") == standard_id
                      and str(source.get("file_name") or source.get("filename") or "") == file.name
                      and str(source.get("sha256") or "").lower() == digest.lower()]
    if len(source_matches) != 1:
        return None
    sheets = source_matches[0].get("rule_sheets")
    if not isinstance(sheets, list) or not sheets:
        return None
    return {str(sheet) for sheet in sheets if str(sheet).strip()}


def _render_report_pdf_fallback(markdown_path: Path, output_pdf: Path) -> None:
    """Use the normal Markdown and PDF renderers for a delivery fallback."""
    from audit_delivery import _render_pdf, _subset_and_validate_pdf

    html_path = output_pdf.with_suffix(".html")
    render_script = Path(__file__).resolve().parent / "render_report.py"
    rendered = subprocess.run(
        [sys.executable, str(render_script), str(markdown_path), "--out", str(html_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if rendered.returncode != 0 or not html_path.is_file():
        raise RuntimeError("The local Markdown renderer could not create the report HTML")
    _render_pdf(html_path, output_pdf)
    _subset_and_validate_pdf(output_pdf)
    if not output_pdf.is_file() or output_pdf.stat().st_size == 0:
        raise RuntimeError("The local PDF renderer did not create a report")


def _render_report_docx_fallback(markdown_path: Path, output_docx: Path) -> Path | None:
    """Render gated Markdown as editable DOCX and return only a fresh HTML preview."""
    from render_docx import render_docx

    html_path = output_docx.with_suffix(".html")
    html_temp = output_docx.with_name(
        f".{output_docx.stem}.{os.getpid()}.{id(markdown_path)}.preview.tmp.html"
    )
    render_script = Path(__file__).resolve().parent / "render_report.py"
    render_docx(markdown_path, output_docx)
    if not output_docx.is_file() or output_docx.stat().st_size == 0:
        raise RuntimeError("The local DOCX renderer did not create a report")
    html_temp.unlink(missing_ok=True)
    try:
        rendered = subprocess.run(
            [sys.executable, str(render_script), str(markdown_path), "--out", str(html_temp)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if rendered.returncode != 0 or not html_temp.is_file() or html_temp.stat().st_size == 0:
            html_path.unlink(missing_ok=True)
            return None
        html_temp.replace(html_path)
        return html_path
    except (OSError, subprocess.SubprocessError):
        html_path.unlink(missing_ok=True)
        return None
    finally:
        html_temp.unlink(missing_ok=True)


def _verify_desensitization_confirmation_gate(
    pdf_path: Path,
    visual_pdf: Path | None,
    material_paths: list[Path],
    confirmation_receipt: dict[str, Any] | None,
    *,
    require_confirmation: bool = False,
) -> None:
    """Hard gate: verify every file leaving to LLM matches the human-confirmed SHA-256 whitelist."""
    if confirmation_receipt is None:
        if require_confirmation:
            raise RuntimeError("Desensitization confirmation receipt is required before model submission")
        return
    if not isinstance(confirmation_receipt, dict):
        raise RuntimeError("Desensitization confirmation receipt is invalid")
    cid = str(confirmation_receipt.get("confirmation_id") or "").strip()
    bundle_sha = str(confirmation_receipt.get("bundle_sha256") or "").strip()
    raw_hashes = confirmation_receipt.get("confirmed_file_hashes")
    if not cid or not bundle_sha or not isinstance(raw_hashes, dict) or not raw_hashes:
        raise RuntimeError("Desensitization confirmation receipt is incomplete")

    allowed_by_path: dict[str, str] = {}
    allowed_by_name_hash: set[tuple[str, str]] = set()
    allowed_hashes: set[str] = set()
    for raw_k, raw_v in raw_hashes.items():
        digest = str(raw_v or "").strip().lower()
        if not digest:
            continue
        p = Path(str(raw_k))
        try:
            allowed_by_path[str(p.resolve())] = digest
        except OSError:
            allowed_by_path[str(p)] = digest
        allowed_by_name_hash.add((p.name, digest))
        allowed_hashes.add(digest)

    resolved_pdf = Path(pdf_path).resolve()
    if not resolved_pdf.is_file():
        raise RuntimeError("Confirmed desensitized report PDF is missing")
    live_pdf_sha = file_digest(resolved_pdf).lower()
    expected_pdf_sha = allowed_by_path.get(str(resolved_pdf))
    if expected_pdf_sha is not None:
        if live_pdf_sha != expected_pdf_sha:
            raise RuntimeError("Desensitization confirmation gate rejected modified report PDF")
    elif live_pdf_sha not in allowed_hashes:
        raise RuntimeError("Desensitization confirmation gate rejected unconfirmed report PDF")

    if visual_pdf is not None:
        resolved_vis = Path(visual_pdf).resolve()
        if not resolved_vis.is_file():
            raise RuntimeError("Confirmed desensitized visual PDF is missing")
        live_vis_sha = file_digest(resolved_vis).lower()
        if live_vis_sha != live_pdf_sha or live_vis_sha not in allowed_hashes:
            raise RuntimeError("Desensitization confirmation gate rejected unconfirmed visual PDF")

    for mat in material_paths:
        resolved_mat = Path(mat).resolve()
        if not resolved_mat.is_file():
            raise RuntimeError(f"Confirmed desensitized material is missing: {resolved_mat.name}")
        live_mat_sha = file_digest(resolved_mat).lower()
        expected_mat_sha = allowed_by_path.get(str(resolved_mat))
        if expected_mat_sha is not None:
            if live_mat_sha != expected_mat_sha:
                raise RuntimeError(f"Desensitization confirmation gate rejected modified material: {resolved_mat.name}")
        elif (resolved_mat.name, live_mat_sha) not in allowed_by_name_hash:
            raise RuntimeError(f"Desensitization confirmation gate rejected unconfirmed material: {resolved_mat.name}")


_DESENS_CORE_CACHE: Any = None
_FILENAME_SENSITIVE_SHORTHANDS = (
    "常州星宇", "星宇车灯", "星宇股份", "星宇",
    "延锋伟世通", "延锋彼欧", "延锋安道拓", "延锋", "延电",
    "上汽", "一汽", "广汽", "北汽", "吉利", "长安", "长城", "东风",
    "理想", "华为", "大众", "宝马", "奔驰", "奥迪", "丰田", "本田", "日产", "福特", "通用",
)


def _load_desensitize_core_module() -> Any:
    global _DESENS_CORE_CACHE
    if _DESENS_CORE_CACHE is not None:
        return _DESENS_CORE_CACHE
    import importlib.util

    core_path = Path(__file__).resolve().parents[2] / "document-desensitize" / "scripts" / "desensitize_core.py"
    if not core_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_audit_desensitize_core_fn", core_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    _DESENS_CORE_CACHE = mod
    return mod


def _sanitize_material_filename_for_model(raw_name: str, core_mod: Any, policy: Any) -> str:
    text = str(raw_name or "").strip()
    if not text or core_mod is None or policy is None:
        return text
    p = Path(text)
    suffix = p.suffix
    stem = text[:-len(suffix)] if (suffix and text.endswith(suffix)) else text
    if not stem:
        return text
    clean_stem, _ = core_mod.redact_direct_pii_in_text(stem, policy, replacement="[已脱敏]")
    return f"{clean_stem}{suffix}"


def _sanitize_materials_for_model(
    materials: list[dict[str, Any]],
    custom_terms: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Scrub customer/OEM/supplier names from reference material display filenames before LLM prompts."""
    if not materials:
        return materials
    core_mod = _load_desensitize_core_module()
    if core_mod is None:
        return materials
    extra_terms = [*_FILENAME_SENSITIVE_SHORTHANDS]
    if isinstance(custom_terms, (list, tuple)):
        extra_terms.extend(str(t) for t in custom_terms if str(t or "").strip())
    policy = core_mod.load_policy("lab-audit-report", custom_terms=extra_terms)

    sanitized_list: list[dict[str, Any]] = []
    for item in materials:
        if not isinstance(item, dict):
            sanitized_list.append(item)
            continue
        updated = dict(item)
        if isinstance(updated.get("filename"), str) and updated["filename"]:
            updated["filename"] = _sanitize_material_filename_for_model(updated["filename"], core_mod, policy)
        if isinstance(updated.get("source_position"), list):
            new_pos = []
            for pos in updated["source_position"]:
                if isinstance(pos, dict) and isinstance(pos.get("document"), str):
                    new_pos.append({
                        **pos,
                        "document": _sanitize_material_filename_for_model(pos["document"], core_mod, policy),
                    })
                else:
                    new_pos.append(pos)
            updated["source_position"] = new_pos
        if isinstance(updated.get("embedded_images"), list):
            new_imgs = []
            for img in updated["embedded_images"]:
                if isinstance(img, dict):
                    img_copy = dict(img)
                    for k in ("filename", "document", "source_filename", "document_name"):
                        if isinstance(img_copy.get(k), str) and img_copy[k]:
                            img_copy[k] = _sanitize_material_filename_for_model(img_copy[k], core_mod, policy)
                    new_imgs.append(img_copy)
                else:
                    new_imgs.append(img)
            updated["embedded_images"] = new_imgs
        sanitized_list.append(updated)
    return sanitized_list


def _signature_presence_markdown(records: list[dict[str, Any]]) -> str:
    """Format zero-PII local signature-presence facts for R01/R02 checks after signature redaction."""
    lines = [
        "# 本地脱敏前签名存在性核验记录（无个人信息）",
        "",
        "以下事实在本地物理擦除编制/审核/批准人姓名与手写签名图像前自动提取，仅用于核验签名栏是否已签署（不包含任何姓名或图像）：",
        "",
        "| 页码 | 签名栏位 | 脱敏前是否存在手写签名/签字 |",
        "| --- | --- | --- |",
    ]
    for entry in records:
        if not isinstance(entry, dict):
            continue
        page = entry.get("page") or "-"
        field = str(entry.get("field") or entry.get("label") or "签名栏").strip()
        present = "存在（已脱敏擦除）" if entry.get("present") else "未检测到"
        lines.append(f"| 第 {page} 页 | {field} | {present} |")
    return "\n".join(lines) + "\n"


async def audit_prepared(pdf_path: Path, material_paths: list[Path], output_dir: Path,
                         submit: Callable[[str], Awaitable[str]],
                         on_progress: Callable[[dict], Awaitable[None]] | None = None,
                         rules_dir: Path | None = None,
                         visual_pdf: Path | None = None,
                         submit_visual: Callable[[str, list[dict[str, Any]]], Awaitable[str]] | None = None,
                         visual_dpi: int = 108,
                         require_visual: bool = False,
                         visual_prepare_error: str | None = None,
                         source_metadata: dict[str, Any] | None = None,
                         material_manifest: dict[str, Any] | None = None,
                         material_sheet_filters: dict[str, set[str] | list[str] | tuple[str, ...]] | None = None,
                         visual_cache_dir: Path | None = None,
                         material_visual_cache_dir: Path | None = None,
                         visual_cache_identity: Callable[[], Awaitable[str | None] | str | None] | None = None,
                         visual_cache_context: str | None = None,
                         prepared_report: dict[str, Any] | None = None,
                         report_visual_cache_dir: Path | None = None,
                         retry_project_run_dir: Path | None = None,
                         confirmation_receipt: dict[str, Any] | None = None,
                         require_confirmation: bool = False,
                         signature_presence: list[dict[str, Any]] | None = None) -> dict:
    """Submit supplied content to an LLM and deliver an editable report with preview."""
    await run_bg_audit(
        _verify_desensitization_confirmation_gate,
        pdf_path,
        visual_pdf,
        material_paths,
        confirmation_receipt,
        require_confirmation=require_confirmation,
    )
    from audit_materials import read_material
    from audit_delivery import deliver_report
    from audit_workflow import execute_audit

    output_dir.mkdir(parents=True, exist_ok=True)
    # Report-page responses are validated per group; material-image caches use a
    # separate protocol and are only provided by callers supplying visual_cache_dir.
    page_cache_dir = report_visual_cache_dir or visual_cache_dir
    source_context = _source_pagination_context(source_metadata)
    text_context = source_context
    visual_cache_context = hashlib.sha256(
        (source_context + "\0" + str(visual_cache_context or "")).encode("utf-8")
    ).hexdigest()

    async def submit_with_source_context(prompt: str) -> str:
        return await submit(text_context + "\n\n" + prompt)

    async def submit_visual_with_source_context(
        prompt: str, images: list[dict[str, Any]],
    ) -> str:
        if submit_visual is None:
            raise RuntimeError("Visual submission is unavailable")
        return await submit_visual(source_context + "\n\n" + prompt, images)

    if (visual_pdf is None) != (submit_visual is None) and not require_visual:
        raise ValueError("Visual PDF and visual model bridge must be provided together")
    incomplete_reasons: list[str] = []
    partial_failure_type = ""
    index_task: asyncio.Task[Any] | None = None
    index_result: Any = None
    index_artifact: Any = None
    index_failure: BaseException | None = None
    visual_markdown = ""
    visual_incomplete = False
    visual_has_validated_groups = False
    visual_stage_started = False
    visual_observations_validated = False
    visual_observed_pages: list[int] = []

    async def cancel_and_drain(tasks: list[asyncio.Task[Any]]) -> None:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def start_index_task(active_rules: Any) -> asyncio.Task[Any]:
        from audit_index import build_index_artifact
        return asyncio.create_task(build_index_artifact(
            text, count, submit_with_source_context, output_dir,
            on_progress=on_progress, rules_dir=rules_dir, ruleset=active_rules,
            **({"retry_run_dir": retry_project_run_dir} if retry_project_run_dir else {}),
        ))
    try:
        text, count = await run_bg_audit(report_text, pdf_path)
    except Exception as exc:  # noqa: BLE001 - still publish an explicitly incomplete shell
        text, count = "", 0
        incomplete_reasons.append("report_text_unavailable")
        partial_failure_type = type(exc).__name__
    materials = []
    failed_materials: list[str] = []

    async def _load_one_material(file: Path) -> tuple[Path, dict[str, Any] | None, Exception | None]:
        try:
            sheet_filter = None
            if material_sheet_filters:
                sheet_filter = material_sheet_filters.get(str(file)) or material_sheet_filters.get(file.name)
            if sheet_filter is None:
                sheet_filter = _manifest_rule_sheets(Path(file), material_manifest)
            item = await run_bg_audit(
                _read_material_for_audit, read_material, file, output_dir, sheet_filter,
            )
            return file, item, None
        except Exception as exc:  # noqa: BLE001 - one unreadable reference must not block delivery
            return file, None, exc

    loaded_materials = await asyncio.gather(*(_load_one_material(file) for file in material_paths))
    for file, item, exc in loaded_materials:
        if exc is None and item is not None:
            item = _annotate_embedded_image_identity(
                item, Path(file), material_manifest, _next_material_reference_id(materials),
            )
            materials.append(item)
        else:
            filename = Path(file).name
            incomplete_reasons.append(f"reference_material_unavailable:{filename}")
            failed_materials.append(filename)
            partial_failure_type = partial_failure_type or type(exc).__name__
            try:
                digest = hashlib.sha256(Path(file).read_bytes()).hexdigest()
            except OSError:
                digest = ""
            materials.append(_failed_material_record(filename, exc, digest))

    materials = _apply_material_manifest(materials, material_manifest)
    materials = _sanitize_materials_for_model(
        materials,
        (confirmation_receipt or {}).get("custom_terms") if isinstance(confirmation_receipt, dict) else None,
    )
    for item in materials:
        if item.get("read_error"):
            filename = str(item.get("filename") or "unknown material")
            reason = f"reference_material_unavailable:{filename}"
            if reason not in incomplete_reasons:
                incomplete_reasons.append(reason)
            if filename not in failed_materials:
                failed_materials.append(filename)
            partial_failure_type = partial_failure_type or str(item["read_error"])

    from _rules import load_rules
    active_rules = load_rules(rules_dir) if rules_dir is not None else load_rules()
    required_rule_ids = active_rules.ids

    if require_visual and (visual_pdf is None or submit_visual is None):
        incomplete_reasons.append("required_visual_stage_unavailable")

    embedded_material_images = [
        image
        for material in materials
        for image in (material.get("embedded_images") or [])
        if isinstance(image, dict)
    ]
    image_scan: dict[int, list[dict[str, Any]]] = {}
    parallel_visual_tasks = bool(embedded_material_images and submit_visual and visual_pdf)
    material_retry = ({"retry_dir": retry_project_run_dir / "material-visual"} if retry_project_run_dir else {})
    parallel_results: list[Any] | None = None
    if parallel_visual_tasks:
        import audit_visual

        await _emit_progress(on_progress, "visual", 0, 1, "正在并行核查报告页面和材料图片")
        visual_stage_started = True
        transcription_task = asyncio.create_task(audit_visual.transcribe_material_images(
            embedded_material_images, submit_visual, output_dir / "material-visual",
            rules_dir=rules_dir,
            visual_cache_dir=material_visual_cache_dir or visual_cache_dir,
            visual_cache_identity=visual_cache_identity,
            **material_retry,
        ))
        inspection_task = asyncio.create_task(audit_visual.inspect_report(
            visual_pdf, text, submit_visual_with_source_context, output_dir / "visual",
            on_progress=on_progress, rules_dir=rules_dir, visual_dpi=visual_dpi,
            visual_cache_dir=page_cache_dir, read_only_cache=report_visual_cache_dir is not None,
            visual_cache_identity=visual_cache_identity,
            visual_cache_context=visual_cache_context,
            only_visual_pages=True, image_scan=image_scan,
            group_size=audit_visual.SELECTIVE_GROUP_SIZE,
            image_format="jpeg",
        ))
        if count > 0:
            index_task = start_index_task(active_rules)
        visual_tasks = [transcription_task, inspection_task]
        if index_task is not None:
            visual_tasks.append(index_task)
        try:
            parallel_results = await asyncio.gather(*visual_tasks, return_exceptions=True)
            if index_task is not None:
                index_result = parallel_results[2]
        except asyncio.CancelledError:
            await cancel_and_drain(visual_tasks)
            raise

    if embedded_material_images:
        if submit_visual is None:
            incomplete_reasons.append("embedded_material_visual_stage_unavailable")
        else:
            try:
                import audit_visual

                if parallel_results is None:
                    transcription = await audit_visual.transcribe_material_images(
                        embedded_material_images, submit_visual, output_dir / "material-visual",
                        rules_dir=rules_dir,
                        visual_cache_dir=material_visual_cache_dir or visual_cache_dir,
                        visual_cache_identity=visual_cache_identity,
                        **material_retry,
                    )
                else:
                    transcription_result = parallel_results[0]
                    if isinstance(transcription_result, asyncio.CancelledError):
                        raise transcription_result
                    if isinstance(transcription_result, BaseException):
                        raise transcription_result
                    transcription = transcription_result
                if transcription.strip():
                    materials.append({
                        "filename": "embedded-material-images.md",
                        "kind": "visual-facts",
                        "content": transcription,
                        "sha256": hashlib.sha256(transcription.encode("utf-8")).hexdigest(),
                        "source_position": [
                            {key: image.get(key) for key in ("source_filename", "source_reference_id",
                                                             "source_document_id", "identifier", "sheet", "cell", "row", "column")
                             if image.get(key) is not None}
                            for image in embedded_material_images
                        ],
                        "reference_id": _next_material_reference_id(materials),
                    })
            except Exception as exc:  # noqa: BLE001 - preserve explicit partial-stage state
                incomplete_reasons.append("embedded_material_visual_stage_failed")
                partial_failure_type = partial_failure_type or type(exc).__name__
                failure_content = _material_visual_failure(output_dir / "material-visual", "failed")
                materials.append({
                    "filename": "embedded-material-images.md", "kind": "visual-facts",
                    "content": failure_content,
                    "sha256": hashlib.sha256(failure_content.encode("utf-8")).hexdigest(),
                    "source_position": [
                        {key: image.get(key) for key in (
                            "source_filename", "source_reference_id", "source_document_id", "identifier",
                            "sheet", "cell", "row", "column",
                        ) if image.get(key) is not None}
                        for image in embedded_material_images
                    ],
                    "read_error": type(exc).__name__,
                    "reference_id": _next_material_reference_id(materials),
                })

    visual_skipped_no_images = False
    if submit_visual is not None and visual_pdf is not None:
        import audit_visual
        if parallel_results is None:
            await _emit_progress(on_progress, "visual", 0, 1, "正在筛查并核查页面图像")
        try:
            if parallel_results is None:
                inspection_task = asyncio.create_task(audit_visual.inspect_report(
                    visual_pdf, text, submit_visual_with_source_context, output_dir / "visual",
                    on_progress=on_progress, rules_dir=rules_dir, visual_dpi=visual_dpi,
                    visual_cache_dir=page_cache_dir, read_only_cache=report_visual_cache_dir is not None,
                    visual_cache_identity=visual_cache_identity,
                    visual_cache_context=visual_cache_context,
                    only_visual_pages=True, image_scan=image_scan,
                    group_size=audit_visual.SELECTIVE_GROUP_SIZE,
                    image_format="jpeg",
                ))
                if count > 0:
                    index_task = start_index_task(active_rules)
                    try:
                        index_result, visual_result = await asyncio.gather(
                            index_task, inspection_task, return_exceptions=True,
                        )
                    except asyncio.CancelledError:
                        await cancel_and_drain([index_task, inspection_task])
                        raise
                    if isinstance(visual_result, BaseException):
                        raise visual_result
                    visual_results = visual_result
                else:
                    visual_results = await inspection_task
            else:
                visual_result = parallel_results[1]
                if isinstance(visual_result, asyncio.CancelledError):
                    raise visual_result
                if isinstance(visual_result, BaseException):
                    raise visual_result
                visual_results = visual_result
            visual_sections = []
            visual_observations_validated = bool(visual_results)
            visual_observed_pages = sorted({
                page for group in visual_results for page in (group.get("pages") or [])
                if isinstance(page, int)
            })
            if not visual_results:
                visual_skipped_no_images = True
                visual_markdown = (
                    _report_resource("visual-record-title.md")
                    + "\n\n本报告经本地页面图像特征筛查，未发现待核查的试验照片、扫描页或曲线图表页，已自动跳过视觉模型调用。"
                )
            else:
                for index, result in enumerate(visual_results, start=1):
                    pages = result.get("pages") or []
                    group_number = result.get("group")
                    if not isinstance(group_number, int) or group_number < 1:
                        group_number = ((pages[0] - 1) // audit_visual.SELECTIVE_GROUP_SIZE + 1) if pages else index
                    label = f"第 {pages[0]}–{pages[-1]} 页" if len(pages) > 1 else (f"第 {pages[0]} 页" if pages else f"组 {index}")
                    visual_sections.append(
                        _report_resource("visual-group-heading.md", GROUP=str(group_number), LABEL=label)
                        + "\n\n" + result.get("markdown", "").strip()
                    )
                visual_markdown = _report_resource("visual-record-title.md") + "\n\n" + "\n\n---\n\n".join(visual_sections)
                if count > len(visual_observed_pages) > 0:
                    skipped_cnt = count - len(visual_observed_pages)
                    visual_markdown += (
                        f"\n\n---\n\n> 注：其余 {skipped_cnt} 页经本地页面筛查为纯文字/表格页（无试验照片或曲线图），已自动跳过视觉模型核查。"
                    )
            visual_incomplete = False
        except Exception as exc:  # noqa: BLE001 - visible missing stage, continue with text and partial evidence
            visual_stage_started = True
            incomplete_reasons.append("required_visual_stage_failed")
            partial_failure_type = partial_failure_type or type(exc).__name__
            visual_markdown = _report_resource("visual-stage-failed.md", ERROR_TYPE=type(exc).__name__)
            visual_incomplete = True
            try:
                completed_results = audit_visual.load_completed_visual_results(output_dir / "visual")
            except Exception:  # noqa: BLE001 - incompatible manifests never become evidence
                completed_results = []
            if completed_results:
                sections = []
                for index, result in enumerate(completed_results, start=1):
                    pages = result.get("pages") or []
                    group_number = result.get("group")
                    if not isinstance(group_number, int) or group_number < 1:
                        group_number = ((pages[0] - 1) // audit_visual.GROUP_SIZE + 1) if pages else index
                    label = f"第 {pages[0]}–{pages[-1]} 页" if pages else f"组 {index}"
                    sections.append(
                        _report_resource("visual-group-heading.md", GROUP=str(group_number), LABEL=label)
                        + "\n\n" + str(result.get("markdown") or "").strip()
                    )
                visual_markdown += "\n\n" + "\n\n---\n\n".join(sections)
            visual_has_validated_groups = bool(completed_results)
            visual_observed_pages = sorted({
                page for group in completed_results for page in (group.get("pages") or [])
                if isinstance(page, int)
            })
            visual_markdown += "\n\n" + _visual_failure_details(
                output_dir / "visual", completed_results, group_size=audit_visual.GROUP_SIZE,
                report_page_count=count,
            )
        if visual_prepare_error:
            visual_markdown += _report_resource("visual-source-failed.md")
        (output_dir / "visual.md").write_text(visual_markdown, encoding="utf-8")
        materials.append({
            "filename": "visual-review.md",
            "kind": "visual",
            "content": visual_markdown,
            "sha256": hashlib.sha256(visual_markdown.encode("utf-8")).hexdigest(),
            "source_position": [{"document": "视觉模型逐页观察记录"}],
            "reference_id": _next_material_reference_id(materials),
        })
        import image_facts
        if visual_skipped_no_images:
            facts = {
                "pdf": str(Path(visual_pdf).resolve()),
                "page_count": count,
                "image_count": 0,
                "images": [],
                "displayed_boxes": {},
                "exact_duplicates": [],
                "ratio_median": None,
                "ratio_outliers": [],
            }
            facts_markdown = image_facts.to_markdown(facts)
            (output_dir / "image-facts.json").write_text(
                json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        else:
            try:
                facts = await run_bg_audit(image_facts.scan_pdf, visual_pdf, image_scan)
                facts_markdown = image_facts.to_markdown(facts)
                (output_dir / "image-facts.json").write_text(
                    json.dumps(facts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            except Exception as exc:  # noqa: BLE001 - local image facts are supplemental, not a gate
                incomplete_reasons.append("local_image_facts_unavailable")
                partial_failure_type = partial_failure_type or type(exc).__name__
                facts_markdown = _report_resource("image-facts-unavailable.md")
        materials.append({
            "filename": "image-facts.md",
            "kind": "visual-facts",
            "content": facts_markdown,
            "sha256": hashlib.sha256(facts_markdown.encode("utf-8")).hexdigest(),
            "source_position": [{"document": "本地图片尺寸/哈希事实"}],
            "reference_id": _next_material_reference_id(materials),
        })
        await _emit_progress(
            on_progress, "visual", 1, 1,
            (_report_resource("visual-progress-partial.md") if visual_has_validated_groups
             else _report_resource("visual-progress-failed.md"))
            if visual_incomplete else (
                "报告无待核查图片页，已自动跳过"
                if visual_skipped_no_images
                else (
                    f"页面图像核查完成（已核查 {len(visual_observed_pages)}/{count} 页含图页）"
                    if 0 < len(visual_observed_pages) < count
                    else "页面图像核查完成"
                )
            ),
        )
    elif require_visual:
        visual_markdown = _report_resource("visual-stage-not-run.md")
        if visual_prepare_error:
            visual_markdown += _report_resource("visual-source-failed.md")
        (output_dir / "visual.md").write_text(visual_markdown, encoding="utf-8")
        materials.append({
            "filename": "visual-review.md", "kind": "visual", "content": visual_markdown,
            "sha256": hashlib.sha256(visual_markdown.encode("utf-8")).hexdigest(),
            "source_position": [{"document": "视觉阶段状态"}],
            "reference_id": _next_material_reference_id(materials),
        })
        await _emit_progress(on_progress, "visual", 1, 1, _report_resource("visual-progress-not-run.md"))

    if index_result is not None:
        if isinstance(index_result, asyncio.CancelledError):
            raise index_result
        if isinstance(index_result, BaseException):
            index_failure = index_result
            partial_failure_type = partial_failure_type or type(index_result).__name__
            incomplete_reasons.append("audit_workflow_incomplete")
        else:
            index_artifact = index_result

    table_material = None
    if prepared_report and "table_supplement" in prepared_report:
        try:
            table_material = await run_bg_audit(
                _prepared_table_material, prepared_report, pdf_path, output_dir,
                (source_metadata or {}).get("sha256"),
            )
        except (OSError, ValueError):
            incomplete_reasons.append("docx_table_supplement_unavailable")
        if table_material:
            ref = _next_material_reference_id(materials)
            table_material["reference_id"] = ref
            materials.append(table_material)
            text_context += "\n" + _report_resource("docx-table-source.md", REFERENCE_ID=ref)
            if prepared_report["table_supplement"].get("truncated"):
                incomplete_reasons.append("docx_table_supplement_truncated")

    if signature_presence:
        sig_md = _signature_presence_markdown(signature_presence)
        (output_dir / "signature-presence.md").write_text(sig_md, encoding="utf-8")
        materials.append({
            "filename": "signature-presence.md",
            "kind": "visual-facts",
            "content": sig_md,
            "sha256": hashlib.sha256(sig_md.encode("utf-8")).hexdigest(),
            "source_position": [{"document": "本地脱敏前签名存在性核验记录"}],
            "reference_id": _next_material_reference_id(materials),
        })

    (output_dir / "materials-used.json").write_text(json.dumps([
        {"reference_id": item.get("reference_id") or f"M{index:02d}",
         **{key: item.get(key) for key in (
             "filename", "kind", "sha256", "source", "attachment_id", "standard_id", "read_error",
             "expected_sha256",
         )}}
        for index, item in enumerate(materials, start=1)
    ], ensure_ascii=False, indent=2), encoding="utf-8")
    submission = {
        "page_count": count, "report_characters": len(text),
        "rule_ids": required_rule_ids,
        "materials": [{"filename": item["filename"], "kind": item["kind"],
                       "reference_id": item.get("reference_id") or f"M{index:02d}",
                       "sha256": item["sha256"], "characters": len(item["content"]),
                       **{key: item[key] for key in (
                           "source", "attachment_id", "standard_id", "read_error", "expected_sha256",
                       ) if item.get(key) is not None}}
                      for index, item in enumerate(materials, start=1)],
    }
    submission_path = output_dir / "submission.json"

    def save_submission() -> None:
        submission_path.write_text(json.dumps(submission, ensure_ascii=False, indent=2), encoding="utf-8")

    save_submission()
    print(f"Prepared {count} pages and {len(materials)} reference files.", flush=True)
    raw = output_dir / "audit-raw.md"
    if index_failure is not None:
        # The workflow normally creates these ledgers after accepting an index artifact. An
        # overlapped index failure skips that boundary, so persist the same run-level evidence
        # here without making another model request.
        from audit_workflow import _coverage_ledger, _save_json

        try:
            index_stage = json.loads((output_dir / "index" / "index-stage.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            index_stage = {}
        index_record = index_stage.get("index", {}) if isinstance(index_stage, dict) else {}
        index_requests = index_stage.get("requests", []) if isinstance(index_stage, dict) else []
        if not isinstance(index_requests, list):
            index_requests = []
        normalized_requests = [
            {**request, "status": request.get("status", "unknown"),
             "validated": False}
            for request in index_requests if isinstance(request, dict)
        ]
        visual_manifest_status = ""
        try:
            if (output_dir / "visual" / "visual.json").is_file():
                visual_manifest_status = str(
                    json.loads((output_dir / "visual" / "visual.json").read_text(encoding="utf-8")).get("status") or ""
                )
        except (OSError, ValueError):
            visual_manifest_status = ""
        visual_wf_status = (
            "skipped" if (visual_skipped_no_images or visual_manifest_status == "skipped") else
            "validated_observations" if (
                visual_observations_validated
                and (len(visual_observed_pages) == count or visual_manifest_status == "complete")
            ) else
            "partial" if visual_has_validated_groups else
            "partial" if visual_observations_validated else
            "failed" if visual_stage_started and visual_incomplete else "not_submitted"
        )
        workflow_state = {
            "status": "incomplete", "page_count": count, "rule_ids": list(required_rule_ids),
            "materials": [{"reference_id": item.get("reference_id") or f"M{index:02d}",
                           "filename": item.get("filename"),
                           "status": "read_failed" if item.get("read_error") else "received"}
                          for index, item in enumerate(materials, 1)],
            "index": {**index_record, "status": "failed", "error_type": type(index_failure).__name__,
                      "error_code": (getattr(index_failure, "code", None)
                                     if isinstance(getattr(index_failure, "code", None), str)
                                     else next((request.get("error_code") for request in normalized_requests
                                                if request.get("error_code")), None)),
                      "reason": "项目目录索引未能通过验证；项目、跨项目和总结阶段未提交。",
                      "attempts": index_record.get("attempts", [])},
            "requests": normalized_requests,
            "visual": {"status": visual_wf_status,
                       "observed_pages": visual_observed_pages,
                       "manifest_file": "visual/visual.json" if (visual_stage_started or visual_manifest_status) else None},
            "projects": [], "cross_group_plan": {"status": "not_submitted"},
            "cross_review": {"status": "not_submitted"},
            "summary": {"status": "not_submitted"},
            "unavailable_project_scopes": [{"status": "not_submitted",
                                              "page_ranges": [[1, count]] if count else [],
                                              "rule_ids": list(required_rule_ids),
                                              "material_ids": [item.get("reference_id") or f"M{index:02d}"
                                                               for index, item in enumerate(materials, 1)]}],
            "coverage_file": "coverage.json",
        }
        coverage = _coverage_ledger(count, [], active_rules, {}, requests=normalized_requests)
        coverage.update({
            "index": workflow_state["index"], "stage_provenance": {
                "index": {"status": "failed", "request_sequences": [r.get("sequence") for r in normalized_requests]},
                "visual": {"status": workflow_state["visual"]["status"]},
                "project-review": {"status": "not_submitted"},
                "cross-review": {"status": "not_submitted"},
                "summary": {"status": "not_submitted"},
            },
            "material_statuses": {str(item.get("reference_id") or f"M{index:02d}"): {
                "filename": item.get("filename"), "status": "read_failed" if item.get("read_error") else "not_submitted",
            } for index, item in enumerate(materials, 1)},
            "unavailable_project_scopes": workflow_state["unavailable_project_scopes"],
            "visual": workflow_state["visual"],
            "cross_group_plan": {"status": "not_submitted"},
            "summary_stage": {"status": "not_submitted", "request_sequences": []},
        })
        _save_json(output_dir / "workflow.json", workflow_state)
        _save_json(output_dir / "coverage.json", coverage)
        index_failure_type = type(index_failure).__name__
        markdown = _incomplete_report_shell(output_dir, index_failure_type, required_rule_ids, rules_dir)
        (output_dir / "audit-incomplete.md").write_text(markdown, encoding="utf-8")
    else:
        execute_kwargs = {"on_progress": on_progress, "rules_dir": rules_dir, "ruleset": active_rules}
        if index_artifact is not None:
            execute_kwargs["index_artifact"] = index_artifact
        if retry_project_run_dir is not None:
            execute_kwargs["retry_project_run_dir"] = retry_project_run_dir
        try:
            markdown = await execute_audit(
                text, materials, count, submit_with_source_context, output_dir, **execute_kwargs,
            )
            if table_material:
                table_appendix = _report_resource(
                    "docx-table-appendix.md", REFERENCE_ID=table_material["reference_id"],
                    ROWS="\n".join(f"- {line}" for line in table_material["content"].splitlines()),
                )
                # The publication renderer intentionally hides the raw project archive.
                archive = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", markdown)
                split_at = archive.start() if archive else len(markdown)
                markdown = markdown[:split_at].rstrip() + "\n\n" + table_appendix + "\n\n" + markdown[split_at:]
            raw.write_text(markdown, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - preserve partial stage files and publish a review shell
            workflow_failure_type = type(exc).__name__
            partial_failure_type = partial_failure_type or workflow_failure_type
            incomplete_reasons.append("audit_workflow_incomplete")
            markdown = _incomplete_report_shell(output_dir, workflow_failure_type, required_rule_ids, rules_dir)
            (output_dir / "audit-incomplete.md").write_text(markdown, encoding="utf-8")

    workflow_path = output_dir / "workflow.json"
    workflow_state = {}
    if workflow_path.is_file():
        try:
            workflow_state = json.loads(workflow_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            workflow_state = {}
        for project_warning in workflow_state.get("project_rule_warnings", []):
            if isinstance(project_warning, dict):
                project_id = str(project_warning.get("project_id") or "未知项目")
                for item in project_warning.get("warnings", []):
                    if not isinstance(item, str):
                        continue
                    match = re.match(r"project_rule_(missing|malformed|input_missing):([^:]+)(?::(.*))?$", item)
                    if match:
                        incomplete_reasons.append(
                            f"project_rule_{match.group(1)}:{match.group(2)}:{quote(project_id, safe='')}"
                            + (f":{match.group(3)}" if match.group(3) else "")
                        )
        project_provenance = workflow_state.get("project_provenance")
        if not isinstance(project_provenance, dict):
            project_provenance = {
                str(record.get("id") or "未知项目"): record.get("provenance", {})
                for record in workflow_state.get("projects", []) if isinstance(record, dict)
            }
        for project_id, provenance in project_provenance.items():
            if isinstance(provenance, dict) and provenance.get("status") == "needs_review":
                stage = quote(f"项目 {project_id}", safe="")
                reason = quote(str(provenance.get("pending_reason") or "来源位置未能核对。"), safe="")
                incomplete_reasons.append(f"stage_provenance_pending:{stage}:{reason}")
        cross_provenance = workflow_state.get("cross_review_provenance")
        if not isinstance(cross_provenance, dict):
            cross_provenance = workflow_state.get("cross_review", {}).get("provenance", {})
        if isinstance(cross_provenance, dict) and cross_provenance.get("status") == "needs_review":
            reason = quote(str(cross_provenance.get("pending_reason") or "来源位置未能核对。"), safe="")
            incomplete_reasons.append(f"stage_provenance_pending:{quote('跨项目核查', safe='')}:{reason}")

    def _normalize_before_delivery_sync() -> Path:
        init_warns = _report_completeness_warnings(markdown, required_rule_ids)
        init_warns.extend(_input_dependency_warnings(markdown, active_rules, materials))
        summ_md = _saved_summary_source_markdown(output_dir)
        if summ_md is not None:
            init_warns.extend(_report_completeness_warnings(summ_md, required_rule_ids))
            init_warns = list(dict.fromkeys(init_warns))
        from audit_workflow import canonicalize_combined_report_after_id_mapping
        norm = normalize_publishable_report(
            canonicalize_combined_report_after_id_mapping(_strip_summary_provenance(markdown)),
            required_rule_ids, rules_dir=rules_dir,
            preserved_source_markdown=summ_md,
            materials=materials,
            ruleset=active_rules,
        )
        from finding_ids import normalize_published_finding_ids
        norm, fid_warns = normalize_published_finding_ids(norm)
        norm = canonicalize_combined_report_after_id_mapping(norm)
        incomplete_reasons.extend(fid_warns)
        norm = _apply_source_identity(norm, source_metadata)
        norm = norm.replace("报告未完成", "报告已生成，部分结果待复核")
        if init_warns:
            incomplete_reasons.extend(init_warns)
        if "报告已生成，部分结果待复核" in norm and not init_warns and partial_failure_type:
            incomplete_reasons.append("incomplete_report_shell")
        if require_visual and any(reason.startswith("required_visual_") for reason in incomplete_reasons):
            if "视觉核查状态" not in norm:
                norm = norm.rstrip() + "\n\n" + _report_resource("visual-incomplete.md") + "\n"
        pipe_block = _pipeline_incomplete_block(
            incomplete_reasons, failure_type=partial_failure_type,
            visual_prepare_error=visual_prepare_error, failed_materials=failed_materials,
        )
        norm = _insert_pipeline_incomplete_block(norm, pipe_block)
        src = output_dir / "audit.md"
        src.write_text(norm, encoding="utf-8")
        return src

    render_source = await run_bg_audit(_normalize_before_delivery_sync)
    normalized = render_source.read_text(encoding="utf-8")
    await _emit_progress(on_progress, "delivery", 0, 1, "正在生成审核报告 Word")
    output_docx = output_dir / "audit-report.docx"
    try:
        result = await run_bg_audit(
            deliver_report, render_source, pdf_path, output_docx,
            selected_rules=getattr(active_rules, "selection_mode", "builtin") == "authorized_documents",
            **({"automatic_page_pair": True} if (source_metadata or {}).get("automatic_page_pair") else {}),
            **({"retry_run_dir": retry_project_run_dir}
               if retry_project_run_dir and not failed_materials and workflow_state.get("index", {}).get("reused") else {}),
        )
    except Exception as exc:  # noqa: BLE001 - retry delivery after adding a visible technical status
        result = {"report_file": None, "report_docx": None, "report_format": "docx",
                  "report_pdf": None, "errors": [type(exc).__name__], "evidence_errors": [], "findings": []}
        incomplete_reasons.append("docx_delivery_failed")
    if not isinstance(result, dict):
        result = {"report_file": None, "report_docx": None, "report_format": "docx",
                  "report_pdf": None, "errors": ["invalid_delivery_result"],
                  "evidence_errors": [], "findings": []}
    published_markdown = _sync_published_markdown(result, render_source)
    publication_fallback = published_markdown is None
    normalized = published_markdown if published_markdown is not None else _gate_after_delivery_failure(normalized, result)
    if publication_fallback:
        render_source.write_text(normalized, encoding="utf-8")
    delivery_problems = _validate_delivery_result(result, output_dir, allow_incomplete=True)
    docx_missing = not _delivery_file_exists(result.get("report_docx") or result.get("report_file"), output_dir)
    evidence_problems = [problem for problem in delivery_problems if problem != "report DOCX is missing or empty"]
    fallback_source = render_source
    if publication_fallback:
        incomplete_reasons.append("delivery_evidence_incomplete")
    if evidence_problems:
        incomplete_reasons.append("delivery_evidence_incomplete")
        affected_ids = {
            match.group(0) for problem in evidence_problems
            if (match := re.search(r"F-[A-Za-z0-9-]+", problem))
        }
        for finding in result.get("findings", []):
            if isinstance(finding, dict) and finding.get("id") in affected_ids:
                finding["status"] = "error"
                finding["evidence_verified"] = False
                finding["verification_reason"] = _report_resource("missing-evidence-pending.md")
        if affected_ids:
            normalized = _gate_after_delivery_failure(normalized, result)
            render_source.write_text(normalized, encoding="utf-8")
            fallback_source = render_source
        warning = "\n\n" + _report_resource("evidence-incomplete.md") + "\n"
        if "证据截图未完整生成" not in normalized:
            normalized = normalized.rstrip() + warning
            render_source.write_text(normalized, encoding="utf-8")
    if docx_missing:
        incomplete_reasons.append("docx_delivery_failed")
        incomplete_reasons.append("docx_render_fallback")
    if evidence_problems or docx_missing or publication_fallback:
        preview_path = await run_bg_audit(_render_report_docx_fallback, fallback_source, output_docx)
        if preview_path is None:
            incomplete_reasons.append("html_preview_unavailable")
        result.update({"report_file": str(output_docx), "report_docx": str(output_docx),
                       "report_format": "docx", "report_pdf": None,
                       "report_generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "report_html": str(preview_path) if preview_path else None,
                       "html": str(preview_path) if preview_path else None})
    (output_dir / "delivery.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    final_problems = _validate_delivery_result(result, output_dir, allow_incomplete=True)
    if any(problem.startswith("report DOCX") or problem.startswith("report generation timestamp")
           for problem in final_problems):
        raise RuntimeError("Editable Word delivery failed validation: " + "; ".join(final_problems))
    warnings = list(dict.fromkeys(_display_warning(item) for item in incomplete_reasons))
    completion = {
        "completion_status": "needs_review" if warnings else "complete",
        "warnings": warnings,
        "raw_response": "audit-raw.md" if raw.is_file() else None,
        "partial_response_files": sorted(path.relative_to(output_dir).as_posix()
                                          for path in output_dir.rglob("*-raw.*") if path.is_file()),
    }
    (output_dir / "completion.json").write_text(json.dumps(completion, ensure_ascii=False, indent=2), encoding="utf-8")
    result.update(completion)
    (output_dir / "delivery.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    await _emit_progress(on_progress, "delivery", 1, 1, "审核 Word 已生成，部分结果待复核" if warnings else "审核 Word 生成完成")
    return result


async def run_cli(args: argparse.Namespace) -> None:
    import time as _time
    import audit_workflow

    cli_started = _time.perf_counter()
    output = args.out.resolve()
    print("Preparing report locally before model submission.", flush=True)
    prep_started = _time.perf_counter()
    prepared = await run_bg_audit(prepare_report, args.report, output)
    visual = None
    if not getattr(args, "no_visual", False):
        import inspect as _inspect
        visual_kwargs: dict[str, Any] = {}
        try:
            if "desensitized_pdf" in _inspect.signature(prepare_visual_pdf).parameters:
                visual_kwargs["desensitized_pdf"] = prepared["pdf"]
        except (TypeError, ValueError):
            pass
        visual = await run_bg_audit(
            prepare_visual_pdf,
            args.report,
            output,
            **visual_kwargs,
        )
        print(f"Prepared {visual['page_count']} visual pages from the desensitized document.", flush=True)
    prep_seconds = round(_time.perf_counter() - prep_started, 3)
    model = configured_model(args.core_config, args.model_token_id)
    if getattr(args, "model", None):
        model = dict(model)
        model["model"] = args.model
    max_tokens = _effective_max_tokens(model, args.max_output_tokens)
    visual_model = dict(model)
    if getattr(args, "visual_model", None):
        visual_model["model"] = args.visual_model

    usage_records: list[dict[str, Any]] = []

    def _stage_reasoning_effort(stage: str) -> str | None:
        normalized = str(stage or "").strip().lower()
        if (
            normalized == "index"
            or normalized.startswith("index-")
            or normalized == "cross-group-plan"
            or normalized.endswith(":contract-repair")
            or normalized.endswith(":provenance-repair")
        ):
            return "none"
        return None

    def save_usage() -> None:
        (output / "model-usage.json").write_text(json.dumps(
            {
                "model": model["model"],
                "visual_model": visual_model["model"],
                "prep_seconds": prep_seconds,
                "elapsed_seconds": round(_time.perf_counter() - cli_started, 3),
                "requests": usage_records,
            },
            ensure_ascii=False, indent=2
        ), encoding="utf-8")

    shared_client = httpx.AsyncClient(
        timeout=None,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=60.0),
    )

    async def request(stage: str, prompt: str) -> str:
        effort = _stage_reasoning_effort(stage)
        print(f"Submitting {stage} audit request to configured model {model['model']} (effort={effort or 'default'}).", flush=True)
        req_started = _time.perf_counter()
        try:
            text, usage = await request_markdown(
                model, prompt, max_tokens, reasoning_effort=effort, client=shared_client,
            )
        except Exception as exc:
            usage_records.append({
                "stage": stage,
                "model": model["model"],
                "reasoning_effort": effort,
                "duration_seconds": round(_time.perf_counter() - req_started, 3),
                "prompt_characters": len(prompt),
                "status": "failed",
                "usage": getattr(exc, "usage", {}),
            })
            save_usage()
            if isinstance(exc, httpx.HTTPError):
                raise RuntimeError(f"Model API transport failed ({type(exc).__name__})") from None
            raise
        usage_records.append({
            "stage": stage,
            "model": model["model"],
            "reasoning_effort": effort,
            "duration_seconds": round(_time.perf_counter() - req_started, 3),
            "prompt_characters": len(prompt),
            "response_characters": len(text),
            "status": "completed",
            "usage": usage,
        })
        save_usage()
        print(f"{stage} model response received ({round(_time.perf_counter() - req_started, 1)}s).", flush=True)
        return text

    async def submit(prompt: str) -> str:
        stage = audit_workflow.CURRENT_AUDIT_STAGE.get()
        if not stage:
            stage_markers = {
                "index": "本次任务：识别报告项目目录",
                "project-review": "本次任务：一个项目的完整审核",
                "cross-review": "本次任务：独立跨项目核查",
                "summary": "本次任务：全局审核与汇总",
            }
            matches = [(prompt.find(marker), name) for name, marker in stage_markers.items()
                       if prompt.find(marker) >= 0]
            stage = min(matches)[1] if matches else "text"
        return await request(stage, prompt)

    async def progress(event: dict) -> None:
        print(f"{event['stage']} {event['completed']}/{event['total']}: {event['message']}", flush=True)

    async def submit_visual(prompt: str, images: list[dict[str, Any]]) -> str:
        print(f"Submitting visual audit request to {visual_model['model']} (effort=none, images={len(images)}).", flush=True)
        req_started = _time.perf_counter()
        vis_max_tokens = min(max_tokens, 4096) if isinstance(max_tokens, int) else None
        try:
            text, usage = await request_visual(
                visual_model, prompt, images, vis_max_tokens,
                reasoning_effort="none", client=shared_client, return_usage=True,
            )
        except Exception as exc:
            usage_records.append({
                "stage": "visual",
                "model": visual_model["model"],
                "reasoning_effort": "none",
                "duration_seconds": round(_time.perf_counter() - req_started, 3),
                "image_count": len(images),
                "status": "failed",
                "usage": getattr(exc, "usage", {}),
            })
            save_usage()
            if isinstance(exc, httpx.HTTPError):
                raise RuntimeError(f"Visual model API transport failed ({type(exc).__name__})") from None
            raise
        usage_records.append({
            "stage": "visual",
            "model": visual_model["model"],
            "reasoning_effort": "none",
            "duration_seconds": round(_time.perf_counter() - req_started, 3),
            "image_count": len(images),
            "response_characters": len(text),
            "status": "completed",
            "usage": usage,
        })
        save_usage()
        print(f"visual model response received ({round(_time.perf_counter() - req_started, 1)}s).", flush=True)
        return text

    try:
        await audit_prepared(
            Path(prepared["pdf"]), args.materials, output, submit,
            on_progress=progress,
            visual_pdf=Path(visual["pdf"]) if visual else None,
            submit_visual=submit_visual if visual else None,
            visual_dpi=getattr(args, "visual_dpi", 128),
            visual_cache_dir=getattr(args, "visual_cache_dir", None),
            rules_dir=getattr(args, "rules_dir", None),
            **({"prepared_report": prepared} if "table_supplement" in prepared else {}),
            source_metadata={key: prepared.get(key) for key in (
                "source_format", "conversion_renderer", "pagination_matches_source",
                "pagination_basis", "source_page_count", "prepared_page_count",
                "has_automatic_numbering", "has_page_number_fields",
            )} | {"automatic_page_pair": await run_bg_audit(has_automatic_page_pair, args.report)},
        )
    finally:
        await shared_client.aclose()
        save_usage()
    print(f"Completed in {round(_time.perf_counter() - cli_started, 1)}s: " + str(output / "audit-report.docx"), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--materials", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--core-config", type=Path, required=True)
    parser.add_argument("--model-token-id")
    parser.add_argument("--model", help="Optional text model override (reuses base_url/api_key from token config)")
    parser.add_argument("--visual-model", help="Optional model override for page-image review")
    parser.add_argument("--visual-cache-dir", type=Path, help="Optional disk cache directory for visual & material image reviews")
    parser.add_argument("--visual-dpi", type=int, default=128, help="Page render DPI for visual review")
    parser.add_argument("--no-visual", action="store_true", help="Disable page-image visual review")
    parser.add_argument("--max-output-tokens", type=int)
    parser.add_argument("--rules-dir", type=Path, help="Explicit frozen rules snapshot directory")
    args = parser.parse_args()
    try:
        asyncio.run(run_cli(args))
        return 0
    except (ValueError, RuntimeError, OSError, httpx.HTTPError) as exc:
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
