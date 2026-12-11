# -*- coding: utf-8 -*-
"""Validate final-summary declarations against audited evidence and report decisions."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from finding_ids import FINDING_ID_PATTERN


_BLOCK = re.compile(r"```summary_provenance\s*\n(.*?)\n```", re.DOTALL)
_OPEN = re.compile(r"```summary_provenance[ \t]*(?:\r?\n|$)")
_FID = re.compile(rf"\b({FINDING_ID_PATTERN})\b")
_SOURCE_TOKEN = r"(?<![A-Za-z0-9_])(?:REPORT|M\d{2,})(?![A-Za-z0-9_])"


def strip_summary_provenance(markdown: str) -> str:
    """Remove internal summary declarations from a publication copy of Markdown."""
    cleaned = _BLOCK.sub("", markdown)
    unclosed = _OPEN.search(cleaned)
    if unclosed is not None:
        cleaned = cleaned[:unclosed.start()]
    return cleaned


def summary_validation_notice(errors: list[str]) -> str:
    """Describe structural evidence failures without exposing internal contracts to readers."""
    resource = Path(__file__).resolve().parents[1] / "references/report/summary-validation-reasons.json"
    templates = json.loads(resource.read_text(encoding="utf-8"))
    messages = []
    for error in errors:
        for item in templates["rules"]:
            match = re.search(item["pattern"], error)
            if match:
                messages.append(item["message"].format(**match.groupdict()))
                break
        else:
            messages.append(templates["default"])
    return "".join(dict.fromkeys(messages)) or templates["default"]


def required_project_scopes(
    unavailable: list[dict[str, Any]], records: list[dict[str, Any]], evidence_store: Any,
) -> dict[str, list[dict[str, Any]]]:
    """Map unresolved project/rule work to its immutable report and material ranges."""
    scopes = {str(item["project_id"]): dict(item) for item in unavailable
              if isinstance(item, dict) and isinstance(item.get("project_id"), str)}
    for record in records:
        affected = record.get("provenance", {}).get("affected_rule_ids", [])
        if not affected or str(record["id"]) in scopes:
            continue
        scopes[str(record["id"])] = {
            "project_id": str(record["id"]), "rule_ids": list(affected),
            "page_ranges": [[record["page_start"], record["page_end"]]],
            "material_ids": list(record.get("source_materials", [])),
        }
    result: dict[str, list[dict[str, Any]]] = {}
    for project_id, item in scopes.items():
        pages = sorted({page for start, end in item.get("page_ranges", [])
                        for page in range(start, end + 1)})
        ranges = evidence_store.source_ranges("REPORT", pages)
        scope = {
            "scope_id": item.get("scope_id") or f"project:{project_id}",
            "project_id": project_id, "page_ranges": item.get("page_ranges", []),
            "report_line_ranges": [{"line_start": row["line_start"], "line_end": row["line_end"]}
                                   for row in ranges],
            "material_ids": list(item.get("material_ids", [])),
        }
        for rule_id in item.get("rule_ids", []):
            result.setdefault(rule_id, []).append(scope)
    return result


def evidence_id(source_stage: str, scope: str, source_id: str, reference_id: str,
                line_start: int, line_end: int, content_sha256: str) -> str:
    """Return a stable short identifier for one immutable evidence range."""
    identity = [source_stage, scope, source_id, reference_id, line_start, line_end, content_sha256]
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return "EV-" + digest[:16]


def build_inherited_catalog(
    output_dir: Path,
    accepted_stages: list[dict[str, Any]],
    evidence_store: Any,
) -> dict[str, dict[str, Any]]:
    """Build citations only from upstream contracts already accepted by their stage validators."""
    catalog: dict[str, dict[str, Any]] = {}
    for stage in accepted_stages:
        stage_id = stage.get("stage_id")
        contract_file = stage.get("contract_file")
        if (not isinstance(stage_id, str) or stage.get("status") not in {"complete", "needs_review"}
                or not isinstance(contract_file, str)):
            continue
        try:
            contract = json.loads((output_dir / contract_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(contract, dict) or contract.get("schema_version") != 1:
            continue
        affected_rule_ids = set(stage.get("affected_rule_ids", []))
        if stage.get("contract_errors") and not affected_rule_ids:
            continue
        ranges = stage.get("snapshot", {}).get("exposed_ranges", [])
        if not isinstance(ranges, list):
            continue
        sources: list[tuple[str, str, list[str], Any]] = []
        valid_rule_ids: set[str] = set()
        for rule in contract.get("rules", []) if isinstance(contract.get("rules"), list) else []:
            if isinstance(rule, dict) and isinstance(rule.get("rule_id"), str):
                valid_rule_ids.add(rule["rule_id"])
                if rule["rule_id"] not in affected_rule_ids:
                    sources.append(("rule", rule["rule_id"], [rule["rule_id"]], rule.get("evidence", [])))
        for material in contract.get("materials", []) if isinstance(contract.get("materials"), list) else []:
            if not isinstance(material, dict) or material.get("status") != "used":
                continue
            material_id = material.get("reference_id")
            linked_rules = material.get("rule_ids")
            if (not isinstance(material_id, str) or not isinstance(linked_rules, list)
                    or any(not isinstance(rule_id, str) for rule_id in linked_rules)):
                continue
            eligible_rules = sorted((set(linked_rules) & valid_rule_ids) - affected_rule_ids)
            if eligible_rules:
                sources.append(("material", material_id, eligible_rules, material.get("evidence", [])))
        for fact in contract.get("facts", []) if isinstance(contract.get("facts"), list) else []:
            if isinstance(fact, dict) and isinstance(fact.get("id"), str):
                rule_ids = fact.get("rule_ids")
                if (isinstance(rule_ids, list) and all(isinstance(item, str) for item in rule_ids)
                        and not set(rule_ids) & affected_rule_ids):
                    sources.append(("fact", fact["id"], rule_ids, fact.get("evidence", [])))
        for scope, source_id, rule_ids, citations in sources:
            if not isinstance(citations, list):
                continue
            for citation in citations:
                if not isinstance(citation, dict):
                    continue
                ref, start, end = citation.get("reference_id"), citation.get("line_start"), citation.get("line_end")
                if scope == "material" and ref != source_id:
                    continue
                try:
                    span = evidence_store.validate_range(ref, start, end)
                except (KeyError, ValueError, TypeError):
                    continue
                if not _was_exposed(ranges, ref, start, end, span["content_sha256"]):
                    continue
                claimed_hash = citation.get("content_sha256")
                if claimed_hash is not None and claimed_hash != span["content_sha256"]:
                    continue
                identifier = evidence_id(stage_id, scope, source_id, ref, start, end, span["content_sha256"])
                catalog[identifier] = {
                    "evidence_id": identifier, "source_stage": stage_id, "scope": scope,
                    "source_id": source_id, "rule_ids": sorted(set(rule_ids)),
                    "reference_id": ref, "line_start": start, "line_end": end,
                    "content_sha256": span["content_sha256"], "range_sha256": span["range_sha256"],
                }
    return catalog


def extend_summary_catalog(
    catalog: dict[str, dict[str, Any]], stage_id: str, resolutions: list[dict[str, Any]],
    evidence_store: Any, rule_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Add only successfully returned summary-stage ranges to the citation catalog."""
    result = dict(catalog)
    for response in resolutions:
        if response.get("status") != "ok":
            continue
        ref = response.get("reference_id")
        for location in response.get("locations", []) if isinstance(response.get("locations"), list) else []:
            if not isinstance(location, dict):
                continue
            start, end = location.get("line_start"), location.get("line_end")
            try:
                span = evidence_store.validate_range(ref, start, end)
            except (KeyError, ValueError, TypeError):
                continue
            identifier = evidence_id(stage_id, "summary", "", ref, start, end, span["content_sha256"])
            result[identifier] = {
                "evidence_id": identifier, "source_stage": stage_id, "scope": "summary",
                "source_id": "", "rule_ids": list(rule_ids), "reference_id": ref,
                "line_start": start, "line_end": end, "content_sha256": span["content_sha256"],
                "range_sha256": span["range_sha256"],
            }
    return result


def prompt_catalog(catalog: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Return concise, hash-free evidence identifiers for a model prompt."""
    return [{key: item[key] for key in (
        "evidence_id", "source_stage", "scope", "source_id", "rule_ids",
        "reference_id", "line_start", "line_end",
    )} for item in catalog.values()]


def summary_evidence_rules(markdown: str, catalog: dict[str, dict[str, Any]]) -> set[str]:
    """Return rules whose declarations cite at least one newly retrieved summary range."""
    contract = _summary_contract(markdown)
    if not isinstance(contract, dict) or not isinstance(contract.get("rules"), list):
        return set()
    result = set()
    for entry in contract["rules"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("rule_id"), str):
            continue
        refs = entry.get("evidence_ids")
        if isinstance(refs, list) and any(catalog.get(ref, {}).get("scope") == "summary"
                                         for ref in refs if isinstance(ref, str)):
            result.add(entry["rule_id"])
    return result


def summary_evidence_findings(markdown: str, catalog: dict[str, dict[str, Any]]) -> set[str]:
    """Return Findings whose declarations cite at least one newly retrieved summary range."""
    contract = _summary_contract(markdown)
    if not isinstance(contract, dict) or not isinstance(contract.get("findings"), list):
        return set()
    result = set()
    for entry in contract["findings"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("finding_id"), str):
            continue
        refs = entry.get("evidence_ids")
        if isinstance(refs, list) and any(catalog.get(ref, {}).get("scope") == "summary"
                                         for ref in refs if isinstance(ref, str)):
            result.add(entry["finding_id"])
    return result


def _summary_contract(markdown: str) -> dict[str, Any] | None:
    matches = list(_BLOCK.finditer(markdown))
    if len(matches) != 1:
        return None
    try:
        parsed = json.loads(matches[0].group(1))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def append_prompt_catalog(prompt: str, catalog: dict[str, dict[str, Any]]) -> str:
    """Expose updated short IDs after the summary stage retrieves requested source text."""
    from audit_project_prompts import _summary_catalog_json, render_prompt_template
    rows = prompt_catalog(catalog)
    inherited = [row for row in rows if row.get("source_stage") != "summary"]
    if inherited and "\n```json\n" + _summary_catalog_json(inherited) + "\n```" in prompt:
        rows = [row for row in rows if row.get("source_stage") == "summary"]
    if not rows:
        return prompt
    payload = _summary_catalog_json(rows)
    return prompt + "\n\n" + render_prompt_template("summary-evidence-catalog.md", CATALOG=payload)


def _was_exposed(ranges: list[Any], ref: Any, start: Any, end: Any, content_hash: str) -> bool:
    """Check that an upstream citation remained inside its accepted stage exposure."""
    if not isinstance(ref, str) or type(start) is not int or type(end) is not int or start < 1 or end < start:
        return False
    cursor = start
    for item in sorted((entry for entry in ranges if isinstance(entry, dict)
                        and entry.get("reference_id") == ref),
                       key=lambda entry: entry.get("line_start", 0)):
        if type(item.get("line_start")) is not int or type(item.get("line_end")) is not int:
            continue
        if item["line_end"] < cursor:
            continue
        if item.get("content_sha256") != content_hash:
            continue
        if item["line_start"] > cursor:
            return False
        cursor = max(cursor, item["line_end"] + 1)
        if cursor > end:
            return True
    return False


def validate_summary_provenance(
    markdown: str,
    expected_rule_ids: list[str],
    expected_finding_ids: set[str],
    rule_responses: dict[str, dict[str, Any]],
    finding_dispositions: dict[str, str],
    evidence_catalog: dict[str, dict[str, Any]],
    required_scopes_by_rule: dict[str, list[dict[str, Any]]] | None = None,
    fresh_evidence_required_rules: set[str] | None = None,
    fresh_evidence_required_findings: set[str] | None = None,
    available_source_ids: set[str] | None = None,
) -> tuple[str, set[str], set[str], list[str]]:
    """Strip the machine contract and validate complete, source-linked final decisions."""
    matches = list(_BLOCK.finditer(markdown))
    openings = list(_OPEN.finditer(markdown))
    unclosed = len(openings) > len(matches)
    clean_source = markdown[:openings[-1].start()] if unclosed else markdown
    clean = _BLOCK.sub("", clean_source).strip()
    errors: list[str] = []
    affected_rules: set[str] = set()
    affected_findings: set[str] = set()
    if len(matches) != 1 or unclosed:
        errors.append("summary_provenance: expected exactly one closed summary_provenance block")
        return clean, set(expected_rule_ids), set(expected_finding_ids), errors
    try:
        contract = json.loads(matches[0].group(1))
    except json.JSONDecodeError as exc:
        return clean, set(expected_rule_ids), set(expected_finding_ids), [
            f"summary_provenance: invalid JSON at line {exc.lineno}, column {exc.colno}"
        ]
    if not isinstance(contract, dict) or type(contract.get("schema_version")) is not int or contract.get("schema_version") != 1:
        errors.append("summary_provenance: schema_version must be 1")
        return clean, set(expected_rule_ids), set(expected_finding_ids), errors

    rules = contract.get("rules")
    findings = contract.get("findings")
    if not isinstance(rules, list):
        errors.append("summary_provenance: rules must be a list")
        rules = []
    if not isinstance(findings, list):
        errors.append("summary_provenance: findings must be a list")
        findings = []

    def indexed(entries: list[Any], key: str, label: str, affected: set[str]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get(key), str) or not entry[key].strip():
                errors.append(f"{label}: every entry requires {key}")
                continue
            identifier = entry[key]
            if identifier in result:
                errors.append(f"{label}:{identifier}: duplicate entry")
                affected.add(identifier)
            else:
                result[identifier] = entry
        return result

    rule_entries = indexed(rules, "rule_id", "rule", affected_rules)
    finding_entries = indexed(findings, "finding_id", "finding", affected_findings)
    expected_rules = set(expected_rule_ids)
    for missing in expected_rules - rule_entries.keys():
        errors.append(f"rule:{missing}: missing provenance coverage")
        affected_rules.add(missing)
    for extra in rule_entries.keys() - expected_rules:
        errors.append(f"rule:{extra}: unknown rule ID")
        affected_rules.add(extra)
    for missing in expected_finding_ids - finding_entries.keys():
        errors.append(f"finding:{missing}: missing provenance coverage")
        affected_findings.add(missing)
    for extra in finding_entries.keys() - expected_finding_ids:
        errors.append(f"finding:{extra}: unknown final finding ID")
        affected_findings.add(extra)

    def validate_refs(entry: dict[str, Any], scope: str, identifier: str, rule_id: str | None,
                      required: bool = True) -> None:
        refs = entry.get("evidence_ids")
        if refs is None and not required:
            return
        if not isinstance(refs, list) or (required and not refs) or any(not isinstance(ref, str) for ref in refs):
            errors.append(f"{scope}:{identifier}: evidence_ids must be a {'' if required else 'valid '}list"
                          f"{' with at least one entry' if required else ''}")
            return
        if len(refs) != len(set(refs)):
            errors.append(f"{scope}:{identifier}: duplicate evidence_id")
        for ref in refs:
            source = evidence_catalog.get(ref)
            if source is None:
                errors.append(f"{scope}:{identifier}: unknown evidence_id {ref!r}")
                continue
            source_rules = source.get("rule_ids", [])
            if rule_id and rule_id not in source_rules:
                errors.append(f"{scope}:{identifier}: evidence_id {ref} is not validated for {rule_id}")

    for rule_id, entry in rule_entries.items():
        if rule_id not in expected_rules:
            continue
        result = entry.get("outcome")
        expected_result = str(rule_responses.get(rule_id, {}).get("result", "")).strip()
        if not isinstance(result, str) or _canonical_outcome(result) != _canonical_outcome(expected_result):
            errors.append(f"rule:{rule_id}: declared outcome does not match the main report")
            affected_rules.add(rule_id)
        if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
            errors.append(f"rule:{rule_id}: reason must be non-empty")
            affected_rules.add(rule_id)
        before = len(errors)
        validate_refs(entry, "rule", rule_id, rule_id,
                      required=_canonical_outcome(expected_result) not in {"review", "na"})
        if (rule_id in (fresh_evidence_required_rules or set())
                and _canonical_outcome(expected_result) == "pass"):
            refs = entry.get("evidence_ids")
            if not isinstance(refs, list) or not any(
                isinstance(ref, str) and evidence_catalog.get(ref, {}).get("scope") == "summary"
                for ref in refs
            ):
                errors.append(f"rule:{rule_id}: resolving an upstream gap requires newly retrieved evidence")
        if _canonical_outcome(expected_result) == "pass":
            before_scope = len(errors)
            _validate_scope_resolutions(
                entry, rule_id, (required_scopes_by_rule or {}).get(rule_id, []), evidence_catalog, errors,
            )
            if len(errors) != before_scope:
                affected_rules.add(rule_id)
        if len(errors) != before:
            affected_rules.add(rule_id)

    for finding_id, entry in finding_entries.items():
        if finding_id not in expected_finding_ids:
            continue
        rule_id = entry.get("rule_id")
        if not isinstance(rule_id, str) or rule_id not in expected_rules:
            errors.append(f"finding:{finding_id}: rule_id must identify an enabled rule")
            affected_findings.add(finding_id)
            rule_id = None
        disposition = entry.get("disposition")
        if (not isinstance(disposition, str)
                or _canonical_disposition(disposition) != _canonical_disposition(finding_dispositions.get(finding_id, ""))):
            errors.append(f"finding:{finding_id}: declared disposition does not match the main report")
            affected_findings.add(finding_id)
        if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
            errors.append(f"finding:{finding_id}: reason must be non-empty")
            affected_findings.add(finding_id)
        before = len(errors)
        validate_refs(entry, "finding", finding_id, rule_id,
                      required=_canonical_disposition(finding_dispositions.get(finding_id, "")) == "confirmed")
        if (finding_id in (fresh_evidence_required_findings or set())
                and _canonical_disposition(finding_dispositions.get(finding_id, "")) == "confirmed"):
            refs = entry.get("evidence_ids")
            if not isinstance(refs, list) or not any(
                isinstance(ref, str) and evidence_catalog.get(ref, {}).get("scope") == "summary"
                for ref in refs
            ):
                errors.append(f"finding:{finding_id}: resolving an upstream gap requires newly retrieved evidence")
        if len(errors) != before:
            affected_findings.add(finding_id)

    source_refs_by_rule = {
        rule_id: {evidence_catalog[ref].get("reference_id") for ref in (
            entry.get("evidence_ids") if isinstance(entry.get("evidence_ids"), list) else []
        )
                  if isinstance(ref, str) and ref in evidence_catalog}
        for rule_id, entry in rule_entries.items()
    }
    source_refs_by_finding = {
        finding_id: {evidence_catalog[ref].get("reference_id") for ref in (
            entry.get("evidence_ids") if isinstance(entry.get("evidence_ids"), list) else []
        )
                     if isinstance(ref, str) and ref in evidence_catalog}
        for finding_id, entry in finding_entries.items()
    }
    known_source_ids = set(available_source_ids) if available_source_ids is not None else {
        source.get("reference_id") for source in evidence_catalog.values()
        if isinstance(source, dict) and isinstance(source.get("reference_id"), str)
    }
    rule_outcomes = {
        rule_id: _canonical_outcome(str(rule_responses.get(rule_id, {}).get("result", "")))
        for rule_id in expected_rules
    }
    for identifier, mentions in _rule_table_source_mentions(
        markdown, expected_rules, {"证据/限制", "依据/限制", "证据位置/说明"},
    ).items():
        allowed = source_refs_by_rule.get(identifier, set())
        if rule_outcomes.get(identifier) in {"review", "na"}:
            allowed = allowed | known_source_ids
        for ref in mentions - allowed:
            errors.append(f"rule:{identifier}: Markdown source reference {ref} has no matching evidence_id")
            affected_rules.add(identifier)
    for identifier, mentions in _table_source_mentions(markdown, {"最终问题编号", "最终FID", "序号/FID", "FID", "问题编号", "问题ID"},
                                                        {"理由/依据", "复核依据", "理由"}).items():
        allowed = source_refs_by_finding.get(identifier, set())
        if _canonical_disposition(finding_dispositions.get(identifier, "")) == "pending":
            allowed = allowed | known_source_ids
        for ref in mentions - allowed:
            errors.append(f"finding:{identifier}: Markdown source reference {ref} has no matching evidence_id")
            affected_findings.add(identifier)
    for identifier, mentions in _finding_source_mentions(clean).items():
        allowed = source_refs_by_finding.get(identifier, set())
        if _canonical_disposition(finding_dispositions.get(identifier, "")) == "pending":
            allowed = allowed | known_source_ids
        for ref in mentions - allowed:
            errors.append(f"finding:{identifier}: Markdown source reference {ref} has no matching evidence_id")
            affected_findings.add(identifier)

    if errors:
        # Top-level or structural errors without an exact row marker invalidate all declared scope.
        if not affected_rules and not affected_findings:
            affected_rules.update(expected_rules)
            affected_findings.update(expected_finding_ids)
    return clean, affected_rules, affected_findings, errors


def _validate_scope_resolutions(
    entry: dict[str, Any], rule_id: str, scopes: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]], errors: list[str],
) -> None:
    """Require an explicit source-linked resolution for every unavailable project scope."""
    if not scopes:
        return
    declared = entry.get("resolved_scopes")
    if not isinstance(declared, list):
        errors.append(f"rule:{rule_id}: resolved_scopes must list every unavailable project scope")
        return
    entries: dict[str, dict[str, Any]] = {}
    for item in declared:
        if not isinstance(item, dict) or not isinstance(item.get("scope_id"), str):
            errors.append(f"rule:{rule_id}: resolved scope requires a scope_id")
            continue
        scope_id = item["scope_id"]
        if scope_id in entries:
            errors.append(f"rule:{rule_id}: duplicate resolved scope {scope_id}")
        entries[scope_id] = item
    required = {item["scope_id"]: item for item in scopes}
    for missing in required.keys() - entries.keys():
        errors.append(f"rule:{rule_id}: missing resolution for scope {missing}")
    for extra in entries.keys() - required.keys():
        errors.append(f"rule:{rule_id}: unknown resolved scope {extra}")
    rule_evidence_ids = entry.get("evidence_ids")
    rule_evidence = {ref for ref in rule_evidence_ids if isinstance(ref, str)} if isinstance(rule_evidence_ids, list) else set()
    for scope_id in required.keys() & entries.keys():
        resolution = entries[scope_id]
        scope = required[scope_id]
        scope_refs = resolution.get("evidence_ids")
        if not isinstance(scope_refs, list) or not scope_refs or any(not isinstance(ref, str) for ref in scope_refs):
            errors.append(f"rule:{rule_id}: scope {scope_id} requires newly retrieved evidence_ids")
            scope_refs = []
        if not set(scope_refs) <= rule_evidence:
            errors.append(f"rule:{rule_id}: scope {scope_id} evidence_ids must also appear in the rule evidence list")
        report_spans = []
        for evidence_ref in scope_refs:
            source = catalog.get(evidence_ref)
            if (source is None or source.get("scope") != "summary"
                    or source.get("reference_id") != "REPORT"):
                errors.append(f"rule:{rule_id}: scope {scope_id} requires newly retrieved REPORT evidence")
                continue
            report_spans.append(source)
        expected_ranges = scope.get("report_line_ranges", [])
        if not expected_ranges:
            errors.append(f"rule:{rule_id}: scope {scope_id} has no verifiable REPORT page ranges")
        for expected in expected_ranges:
            if not _ranges_cover(report_spans, expected["line_start"], expected["line_end"]):
                errors.append(
                    f"rule:{rule_id}: scope {scope_id} REPORT evidence does not cover lines "
                    f"{expected['line_start']}-{expected['line_end']}"
                )
        dispositions = resolution.get("material_dispositions", [])
        if not isinstance(dispositions, list):
            errors.append(f"rule:{rule_id}: scope {scope_id} material_dispositions must be a list")
            dispositions = []
        material_rows: dict[str, dict[str, Any]] = {}
        for material in dispositions:
            if not isinstance(material, dict) or not isinstance(material.get("reference_id"), str):
                errors.append(f"rule:{rule_id}: scope {scope_id} material disposition requires reference_id")
                continue
            ref = material["reference_id"]
            if ref in material_rows:
                errors.append(f"rule:{rule_id}: scope {scope_id} duplicate material disposition {ref}")
            material_rows[ref] = material
        expected_materials = set(scope.get("material_ids", []))
        for missing in expected_materials - material_rows.keys():
            errors.append(f"rule:{rule_id}: scope {scope_id} missing disposition for material {missing}")
        for extra in material_rows.keys() - expected_materials:
            errors.append(f"rule:{rule_id}: scope {scope_id} unexpected material {extra}")
        for ref in expected_materials & material_rows.keys():
            material = material_rows[ref]
            status = material.get("status")
            if status == "not_applicable":
                if not isinstance(material.get("reason"), str) or not material["reason"].strip():
                    errors.append(f"rule:{rule_id}: scope {scope_id} material {ref} requires a not_applicable reason")
                continue
            if status != "read":
                errors.append(f"rule:{rule_id}: scope {scope_id} material {ref} status must be read or not_applicable")
                continue
            evidence_ids = material.get("evidence_ids")
            if (not isinstance(evidence_ids, list) or not evidence_ids
                    or any(not isinstance(ref, str) for ref in evidence_ids)):
                errors.append(f"rule:{rule_id}: scope {scope_id} material {ref} read requires evidence_ids")
                continue
            for evidence_ref in evidence_ids:
                source = catalog.get(evidence_ref)
                if (source is None or source.get("scope") != "summary"
                        or source.get("reference_id") != ref):
                    errors.append(f"rule:{rule_id}: scope {scope_id} material {ref} cites an unreturned range")


def _ranges_cover(spans: list[dict[str, Any]], start: int, end: int) -> bool:
    """Accept continuous coverage provided by one or several retrieved ranges."""
    cursor = start
    intervals = sorted((span["line_start"], span["line_end"]) for span in spans
                       if type(span.get("line_start")) is int and type(span.get("line_end")) is int)
    for lower, upper in intervals:
        if upper < cursor:
            continue
        if lower > cursor:
            return False
        cursor = max(cursor, upper + 1)
        if cursor > end:
            return True
    return False


def _finding_source_mentions(markdown: str) -> dict[str, set[str]]:
    """Check explicit source claims in finding details, excluding quoted source content."""
    mentions: dict[str, set[str]] = {}
    finding_id = None
    source_field = False
    in_fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.lstrip().startswith(">"):
            continue
        heading = re.match(r"^#{1,3}\s+", line)
        if heading:
            match = _FID.search(line)
            finding_id = match.group(1) if match else None
            source_field = False
            continue
        if not finding_id:
            continue
        field = re.match(r"\s*-?\s*\*\*([^*]+)\*\*[：:]", line)
        if field:
            source_field = field.group(1) in {"判定依据", "对照依据", "依据", "来源", "引用来源", "资料来源"}
        explicit_claim = bool(re.search(r"(?:引用|依据|来源|资料|材料|\bcites?\b|\bsource\b|\breference\b).*?" + _SOURCE_TOKEN, line, re.I))
        if source_field or (not field and explicit_claim):
            refs = set(re.findall(_SOURCE_TOKEN, line))
            mentions.setdefault(finding_id, set()).update(refs)
    return mentions


def _canonical_outcome(value: str) -> str:
    normalized = value.strip().casefold().replace(" ", "_")
    if normalized in {"通过", "符合", "合格", "pass", "passed"}:
        return "pass"
    if normalized in {"不通过", "不符合", "不合格", "fail", "failed"}:
        return "fail"
    if normalized in {"不适用", "不适用（na）", "na", "n/a", "not_applicable", "not applicable"}:
        return "na"
    if normalized in {"待复核", "复核", "review", "needs_review", "pending"}:
        return "review"
    return normalized


def _canonical_disposition(value: str) -> str:
    normalized = value.strip().casefold().replace(" ", "_")
    if normalized in {"成立", "confirmed", "accepted", "confirm"}:
        return "confirmed"
    if normalized in {"待复核", "pending", "review", "needs_review"}:
        return "pending"
    if normalized in {"撤回", "withdrawn", "retracted", "rejected"}:
        return "withdrawn"
    return normalized


def _table_source_mentions(markdown: str, identity_headers: set[str],
                           evidence_headers: set[str]) -> dict[str, set[str]]:
    """Map report table IDs to explicit source reference tokens in their evidence cells."""
    mentions: dict[str, set[str]] = {}
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        table: list[str] = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            table.append(lines[index])
            index += 1
        if len(table) < 3:
            continue
        headers = [cell.strip().strip("`* ") for cell in table[0].strip().strip("|").split("|")]
        id_col = next((pos for pos, value in enumerate(headers) if value in identity_headers), None)
        evidence_col = next((pos for pos, value in enumerate(headers) if value in evidence_headers), None)
        if id_col is None or evidence_col is None:
            continue
        for line in table[2:]:
            cells = [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
            if max(id_col, evidence_col) >= len(cells):
                continue
            identifier = cells[id_col]
            if identifier in identity_headers:
                continue
            refs = set(re.findall(_SOURCE_TOKEN, cells[evidence_col]))
            if refs:
                mentions.setdefault(identifier, set()).update(refs)
    return mentions


def _rule_table_source_mentions(markdown: str, rule_ids: set[str],
                                evidence_headers: set[str]) -> dict[str, set[str]]:
    """Find dynamic rule IDs by value, since report templates label that column inconsistently."""
    mentions: dict[str, set[str]] = {}
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        table = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            table.append(lines[index])
            index += 1
        if len(table) < 3:
            continue
        headers = [cell.strip().strip("`* ") for cell in table[0].strip().strip("|").split("|")]
        evidence_col = next((pos for pos, value in enumerate(headers) if value in evidence_headers), None)
        if evidence_col is None:
            continue
        for line in table[2:]:
            cells = [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
            if evidence_col >= len(cells):
                continue
            identifier = next((cell for cell in cells if cell in rule_ids), None)
            if identifier is None:
                continue
            refs = set(re.findall(_SOURCE_TOKEN, cells[evidence_col]))
            if refs:
                mentions.setdefault(identifier, set()).update(refs)
    return mentions


def extract_final_finding_dispositions(markdown: str) -> dict[str, str]:
    """Extract final FID decisions from report tables without interpreting their meaning."""
    result: dict[str, str] = {}
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        table: list[str] = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            table.append(lines[index])
            index += 1
        if len(table) < 3:
            continue
        headers = [cell.strip().strip("`* ") for cell in table[0].strip().strip("|").split("|")]
        decision_col = next((pos for pos, value in enumerate(headers)
                             if value.startswith("复核结果") or value in {"最终处置", "处置"}), None)
        identity_col = next((pos for pos, value in enumerate(headers)
                             if value in {"最终问题编号", "最终FID", "序号/FID", "FID", "问题编号", "问题ID"}), None)
        if decision_col is None or identity_col is None:
            continue
        for line in table[2:]:
            cells = [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
            if max(decision_col, identity_col) >= len(cells):
                continue
            fid = _FID.search(cells[identity_col])
            decision = re.match(r"^(成立|待复核|撤回)", cells[decision_col])
            if fid and decision:
                previous = result.get(fid.group(1))
                if previous is not None and previous != decision.group(1):
                    raise ValueError(f"Conflicting final dispositions for {fid.group(1)}")
                result[fid.group(1)] = decision.group(1)
    return result
