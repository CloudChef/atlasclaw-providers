# -*- coding: utf-8 -*-
"""Stage-local exposure and structural audit contract validation."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from audit_evidence import EvidenceStore


_CONTRACT_BLOCK = re.compile(r"```audit_contract\s*\n(.*?)\n```", re.DOTALL)
_CONTRACT_OPENING = re.compile(r"```audit_contract[ \t]*(?:\r?\n|$)")
_NA_VALUES = {"na", "n/a", "not_applicable", "not applicable", "不适用"}
_UNAVAILABLE_STATUS_ALIASES = frozenset({"no_match", "no_matches", "read_failure", "unreadable"})


class StageEvidence:
    """Track evidence exposed and resolutions recorded for one model stage."""

    def __init__(self, stage_id: str, store: EvidenceStore):
        """Create an isolated stage ledger over a shared authorized source store."""
        self.stage_id = stage_id
        self.store = store
        self._exposures: dict[str, list[dict[str, Any]]] = {}
        self._resolutions: list[dict[str, Any]] = []
        self._upstream_resolutions: list[dict[str, Any]] = []
        self._contract_citations: list[dict[str, Any]] = []
        self._contract_errors: list[str] = []

    def expose(self, reference_id: str, line_start: int, line_end: int, mode: str) -> dict[str, Any]:
        """Record an exact range made available to this stage without retrieving it."""
        if not isinstance(mode, str) or not mode.strip():
            raise ValueError("exposure mode must be a non-empty string")
        span = self.store.validate_range(reference_id, line_start, line_end)
        exposure = {**span, "mode": mode}
        self._exposures.setdefault(reference_id, []).append(exposure)
        return dict(exposure)

    def record_resolution(self, response: dict[str, Any]) -> None:
        """Record a source resolution, exposing only successful returned ranges."""
        ref = str(response.get("reference_id") or "")
        status = str(response.get("status") or "error")
        resolution = {
            "reference_id": ref, "operation": response.get("operation"), "status": status,
            "request": copy.deepcopy(response.get("request")),
            "error": response.get("error"),
            "content_sha256": response.get("content_sha256"),
            "locations": response.get("locations", []),
            "matched_locations": response.get("matched_locations", []),
            "context_status": response.get("context_status"),
        }
        self._resolutions.append(resolution)
        if status != "ok" or not isinstance(response.get("content"), str) or not response["content"]:
            return
        locations = response.get("locations")
        if not isinstance(locations, list):
            return
        for location in locations:
            if not isinstance(location, dict):
                continue
            start, end = location.get("line_start"), location.get("line_end")
            try:
                self.expose(ref, start, end, str(response.get("operation") or "resolution"))
            except (KeyError, ValueError):
                # A malformed caller-supplied response is recorded but grants no citation rights.
                continue

    def record_upstream_resolution(self, source_stage: str, response: dict[str, Any]) -> None:
        """Record a verified prior-stage source outcome without granting citation rights.

        The upstream response must identify the exact current source text by its content hash,
        retain the actual request, and refer to the same source and operation in both fields.
        No response body is copied, and successful ranges are deliberately not exposed here.
        """
        if not isinstance(source_stage, str) or not source_stage.strip():
            raise ValueError("upstream resolution requires a source stage")
        if not isinstance(response, dict):
            raise ValueError("upstream resolution must be an object")

        reference_id = response.get("reference_id")
        operation = response.get("operation")
        request = response.get("request")
        status = response.get("status")
        source_hash = response.get("content_sha256")
        source = next((item for item in self.store.catalog()
                       if item.get("reference_id") == reference_id), None)
        if source is None:
            raise ValueError("upstream resolution references an unknown source")
        if (not isinstance(source_hash, str) or not source_hash
                or source_hash != source.get("content_sha256")):
            raise ValueError("upstream resolution source hash does not match this source")
        if (not isinstance(request, dict)
                or request.get("reference_id") != reference_id
                or request.get("operation") != operation
                or not isinstance(operation, str)
                or operation not in {"search", "read"}):
            raise ValueError("upstream resolution requires the actual matching request")
        if not isinstance(status, str) or status not in {"no_match", "error", "unreadable"}:
            raise ValueError("upstream resolution status must record a failure or no-match")

        if status == "no_match":
            terms = request.get("terms")
            if (operation != "search" or not isinstance(terms, list) or not terms
                    or not all(isinstance(term, str) for term in terms)
                    or not any(term.strip() for term in terms)
                    or response.get("error") != "no_matches"):
                raise ValueError("upstream resolution no_match requires a search request")
        else:
            if not isinstance(response.get("error"), str) or not response["error"].strip():
                raise ValueError("upstream resolution failure requires its recorded error")
            if status == "unreadable" and source.get("read_error") != response["error"]:
                raise ValueError("upstream resolution unreadable status does not match this source")

        self._upstream_resolutions.append({
            "source_stage": source_stage.strip(),
            "reference_id": reference_id,
            "operation": operation,
            "status": status,
            "request": copy.deepcopy(request),
            "error": response.get("error"),
            "content_sha256": source_hash,
            "locations": copy.deepcopy(response.get("locations", [])),
            "matched_locations": copy.deepcopy(response.get("matched_locations", [])),
            "context_status": response.get("context_status"),
        })

    def catalog(self) -> dict[str, Any]:
        """Return stage exposure ranges and resolutions without source bodies."""
        return {"stage_id": self.stage_id,
                "exposed_ranges": [dict(item) for ranges in self._exposures.values() for item in ranges],
                "resolutions": copy.deepcopy(self._resolutions),
                "upstream_resolutions": copy.deepcopy(self._upstream_resolutions),
                "contract_citations": [dict(item) for item in self._contract_citations],
                "contract_errors": list(self._contract_errors)}

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable provenance snapshot with source hashes."""
        return self.catalog()

    def validate_contract(
        self,
        markdown: str,
        rule_ids: list[str],
        material_ids: list[str],
        rule_results: dict[str, Any],
    ) -> tuple[str, dict[str, Any] | None, list[str]]:
        """Strip and validate a stage response's fenced audit contract.

        Returns:
            Clean Markdown, parsed contract if available, and scope-prefixed errors.
        """
        if not isinstance(markdown, str):
            errors = ["contract: Markdown response must be text"]
            self._contract_errors = errors
            self._contract_citations = []
            return "", None, errors
        matches = list(_CONTRACT_BLOCK.finditer(markdown))
        matched_starts = {match.start() for match in matches}
        unclosed = [opening.start() for opening in _CONTRACT_OPENING.finditer(markdown)
                    if opening.start() not in matched_starts]
        clean_source = markdown[:min(unclosed)] if unclosed else markdown
        clean = _CONTRACT_BLOCK.sub("", clean_source).strip()
        errors: list[str] = []
        self._contract_citations = []
        if len(matches) != 1 or unclosed:
            if unclosed:
                errors.append(
                    f"contract: expected exactly one closed audit_contract block; found "
                    f"{len(matches)} complete and {len(unclosed)} unclosed; "
                    "unclosed audit_contract block is invalid"
                )
            else:
                errors.append(f"contract: expected exactly one audit_contract block; found {len(matches)}")
            self._contract_errors = list(errors)
            return clean, None, errors
        try:
            contract = json.loads(matches[0].group(1))
        except json.JSONDecodeError as exc:
            errors.append(f"contract: invalid JSON at line {exc.lineno}, column {exc.colno}")
            self._contract_errors = list(errors)
            return clean, None, errors
        if not isinstance(contract, dict):
            errors.append("contract: top-level JSON value must be an object")
            self._contract_errors = list(errors)
            return clean, None, errors
        if type(contract.get("schema_version")) is not int or contract.get("schema_version") != 1:
            errors.append("contract: schema_version must be 1")

        known_rules = self._expected_ids(rule_ids, "rule", errors)
        known_materials = self._expected_ids(material_ids, "material", errors)
        if not isinstance(rule_results, dict):
            errors.append("contract: rule_results must be an object")
            rule_results = {}
        rules = self._list(contract, "rules", errors)
        materials = self._list(contract, "materials", errors)
        facts = self._list(contract, "facts", errors)
        rules_by_id = self._index_entries(rules, "rule_id", "rule", errors)
        materials_by_id = self._index_entries(materials, "reference_id", "material", errors)
        facts_by_id = self._index_entries(facts, "id", "fact", errors)
        material_rule_links: dict[str, set[str]] = {material_id: set() for material_id in materials_by_id}
        rule_material_links: dict[str, set[str]] = {material_id: set() for material_id in materials_by_id}
        material_declarations: dict[str, set[str]] = {material_id: set() for material_id in materials_by_id}
        material_declarations_valid: dict[str, bool] = {}

        def unique_entry_ids(entries: list[Any], key: str) -> set[str]:
            counts: dict[str, int] = {}
            for item in entries:
                if isinstance(item, dict) and isinstance(item.get(key), str):
                    identifier = item[key]
                    counts[identifier] = counts.get(identifier, 0) + 1
            return {identifier for identifier, count in counts.items() if count == 1}

        unique_rule_ids = unique_entry_ids(rules, "rule_id")
        unique_material_ids = unique_entry_ids(materials, "reference_id")
        unique_fact_ids = unique_entry_ids(facts, "id")
        for material_id, entry in materials_by_id.items():
            declaration_error_start = len(errors)
            linked = self._string_id_list(
                entry.get("rule_ids"), f"material:{material_id}.rule_ids", errors,
            )
            for rule_id in linked:
                if rule_id not in known_rules:
                    errors.append(f"material:{material_id}: unknown linked rule ID {rule_id}")
                else:
                    material_declarations[material_id].add(rule_id)
            material_declarations_valid[material_id] = len(errors) == declaration_error_start
        for scope, entries in (("rule", rules_by_id),
                               ("material", materials_by_id),
                               ("fact", facts_by_id)):
            for identifier, entry in entries.items():
                citations = entry.get("evidence")
                if not isinstance(citations, list):
                    continue
                for citation in citations:
                    if isinstance(citation, dict):
                        self._contract_citations.append({
                            "scope": scope, "id": identifier,
                            "reference_id": citation.get("reference_id"),
                            "line_start": citation.get("line_start"),
                            "line_end": citation.get("line_end"),
                        })
        self._check_coverage(rules_by_id, known_rules, "rule", errors)
        for identifier in sorted(materials_by_id.keys() - known_materials):
            errors.append(f"material:{identifier}: unexpected material ID")
        if not facts and not self._reason(contract.get("facts_reason")):
            errors.append("contract: facts=[] requires an explicit facts_reason")

        for rule_id, entry in rules_by_id.items():
            row_error_start = len(errors)
            if rule_id not in known_rules:
                errors.append(f"rule:{rule_id}: unknown rule ID")
            evidence = self._evidence_list(entry, f"rule:{rule_id}", errors)
            reason = entry.get("reason")
            if not self._reason(reason):
                errors.append(f"rule:{rule_id}: reason must be non-empty")
            outcome = self._outcome(rule_results.get(rule_id))
            if outcome in {"PASS", "FAIL"} and not evidence:
                errors.append(f"rule:{rule_id}: {outcome} requires evidence")
            if outcome in _NA_VALUES:
                if not self._reason(reason):
                    errors.append(f"rule:{rule_id}: NA requires an explicit reason")
            self._validate_evidence(evidence, f"rule:{rule_id}", errors)
            if (rule_id in known_rules and rule_id in unique_rule_ids
                    and len(errors) == row_error_start):
                for citation in evidence:
                    if isinstance(citation, dict):
                        reference_id = citation.get("reference_id")
                        if isinstance(reference_id, str) and reference_id in rule_material_links:
                            rule_material_links[reference_id].add(rule_id)

        for material_id, entry in materials_by_id.items():
            row_error_start = len(errors)
            if material_id not in known_materials:
                errors.append(f"material:{material_id}: unknown material ID")
            raw_status = entry.get("status")
            status = "unavailable" if isinstance(raw_status, str) and raw_status in _UNAVAILABLE_STATUS_ALIASES else raw_status
            if not isinstance(status, str) or status not in {"used", "not_applicable", "unavailable"}:
                errors.append(f"material:{material_id}: invalid status {raw_status!r}")
            if not self._reason(entry.get("reason")):
                errors.append(f"material:{material_id}: reason must explain disposition")
            linked = material_rule_links.get(material_id, set())
            if isinstance(status, str) and status in {"not_applicable", "unavailable"} and entry.get("evidence") is None:
                evidence = []
            else:
                evidence = self._evidence_list(entry, f"material:{material_id}", errors)
            if status == "used":
                used_spans: list[tuple[int, int]] = []
                for citation in evidence:
                    if isinstance(citation, dict) and citation.get("reference_id") != material_id:
                        errors.append(f"material:{material_id}: used evidence must cite {material_id}")
                    if (isinstance(citation, dict) and citation.get("reference_id") == material_id
                            and type(citation.get("line_start")) is int
                            and type(citation.get("line_end")) is int):
                        used_spans.append((citation["line_start"], citation["line_end"]))
                if not used_spans:
                    errors.append(f"material:{material_id}: used requires exposed evidence")
            self._validate_evidence(evidence, f"material:{material_id}", errors)
            if (status == "used" and material_id in unique_material_ids
                    and material_declarations_valid.get(material_id)
                    and len(errors) == row_error_start):
                material_rule_links[material_id].update(material_declarations[material_id])
                material_rule_links[material_id].update(rule_material_links[material_id])

        for fact_id, entry in facts_by_id.items():
            row_error_start = len(errors)
            linked = self._string_id_list(entry.get("rule_ids"), f"fact:{fact_id}.rule_ids", errors)
            if not linked:
                errors.append(f"fact:{fact_id}: requires linked rule IDs")
            for rule_id in linked:
                if rule_id not in known_rules:
                    errors.append(f"fact:{fact_id}: unknown linked rule ID {rule_id}")
            if not isinstance(entry.get("group_key"), str) or not entry["group_key"].strip():
                errors.append(f"fact:{fact_id}: group_key must be non-empty text")
            if not isinstance(entry.get("value"), str) or not entry["value"].strip():
                errors.append(f"fact:{fact_id}: value must be non-empty text")
            evidence = self._evidence_list(entry, f"fact:{fact_id}", errors)
            if not evidence:
                errors.append(f"fact:{fact_id}: requires evidence")
            self._validate_evidence(evidence, f"fact:{fact_id}", errors)
            if (fact_id in unique_fact_ids and linked
                    and all(rule_id in known_rules for rule_id in linked)
                    and len(errors) == row_error_start):
                for citation in evidence:
                    if isinstance(citation, dict):
                        reference_id = citation.get("reference_id")
                        if (isinstance(reference_id, str) and reference_id in material_rule_links
                                and materials_by_id.get(reference_id, {}).get("status") == "used"):
                            material_rule_links[reference_id].update(linked)

        for material_id, entry in materials_by_id.items():
            if entry.get("status") == "used" and not material_rule_links.get(material_id):
                errors.append(f"material:{material_id}: used requires linked rule IDs")

        dispositions = {
            material_id: (
                "unavailable"
                if isinstance(entry.get("status"), str) and entry.get("status") in _UNAVAILABLE_STATUS_ALIASES
                else entry.get("status")
            )
            for material_id, entry in materials_by_id.items()
        }
        for scope, entries in (("rule", rules_by_id), ("fact", facts_by_id)):
            for identifier, entry in entries.items():
                citations = entry.get("evidence", [])
                if not isinstance(citations, list):
                    continue
                for citation in citations:
                    if not isinstance(citation, dict):
                        continue
                    reference_id = citation.get("reference_id")
                    if isinstance(reference_id, str) and reference_id in known_materials:
                        disposition = dispositions.get(reference_id)
                        if disposition != "used":
                            start, end = citation.get("line_start"), citation.get("line_end")
                            rule_outcome = self._outcome(rule_results.get(identifier)) if scope == "rule" else ""
                            allow_unavailable_ref = (
                                scope == "rule"
                                and disposition == "unavailable"
                                and rule_outcome not in {"PASS", "FAIL"}
                                and type(start) is int
                                and type(end) is int
                                and self._is_exposed(reference_id, start, end)
                                and self._has_unavailable_trace(reference_id)
                            )
                            if not allow_unavailable_ref:
                                errors.append(f"material:{reference_id}: evidence is used by a rule/fact but disposition is not used")
                        elif scope == "fact":
                            linked_rules = entry.get("rule_ids", [])
                            material_rules = material_rule_links.get(reference_id, set())
                            if isinstance(linked_rules, list):
                                for rule_id in linked_rules:
                                    if rule_id not in material_rules:
                                        errors.append(f"material:{reference_id}: fact {identifier} links unlisted rule {rule_id}")
        self._contract_errors = list(errors)
        return clean, contract, errors

    def _validate_evidence(self, evidence: list[Any], scope: str, errors: list[str]) -> None:
        for citation in evidence:
            if not isinstance(citation, dict):
                errors.append(f"{scope}: evidence item must be an object")
                continue
            ref = citation.get("reference_id")
            start, end = citation.get("line_start"), citation.get("line_end")
            try:
                span = self.store.validate_range(ref, start, end)
            except (KeyError, ValueError, TypeError):
                errors.append(f"{scope}: invalid or unknown evidence range {ref!r}:{start}-{end}")
                continue
            if not self._is_exposed(ref, start, end):
                errors.append(f"{scope}: evidence range {ref}:{start}-{end} not exposed to stage {self.stage_id}")
            claimed_hash = citation.get("content_sha256")
            if claimed_hash is not None and claimed_hash != span["content_sha256"]:
                errors.append(f"{scope}: source content hash mismatch for {ref}")

    def _is_exposed(self, reference_id: str, start: int, end: int) -> bool:
        cursor = start
        for span in sorted(self._exposures.get(reference_id, []), key=lambda item: item["line_start"]):
            if span["line_end"] < cursor:
                continue
            if span["line_start"] > cursor:
                if (
                    cursor > start
                    and span["line_start"] <= end
                    and self._is_blank_gap(reference_id, cursor, span["line_start"] - 1)
                ):
                    cursor = span["line_start"]
                else:
                    return False
            cursor = max(cursor, span["line_end"] + 1)
            if cursor > end:
                return True
        return False

    def _is_blank_gap(self, reference_id: str, gap_start: int, gap_end: int) -> bool:
        """Return True only when every canonical line in [gap_start, gap_end] is whitespace-only."""
        if gap_start > gap_end:
            return True
        try:
            lines = self.store.source_text(reference_id).splitlines()
        except KeyError:
            return False
        if gap_start < 1 or gap_end > len(lines):
            return False
        return all(not line.strip() for line in lines[gap_start - 1:gap_end])

    def _has_unavailable_trace(self, reference_id: str) -> bool:
        if self._exposures.get(reference_id):
            return True
        local_outcomes = [entry for entry in self._resolutions
                          if entry["reference_id"] == reference_id]
        upstream_outcomes = [entry for entry in self._upstream_resolutions
                             if entry["reference_id"] == reference_id]
        failed_statuses = {"no_match", "error", "unreadable"}
        if any(entry["status"] in failed_statuses
               for entry in local_outcomes + upstream_outcomes):
            return True
        source = next((item for item in self.store.catalog()
                       if item.get("reference_id") == reference_id), None)
        if source and source.get("read_error"):
            return True
        return any(entry["status"] == "ok" and entry["locations"] for entry in local_outcomes)

    @staticmethod
    def _list(contract: dict[str, Any], key: str, errors: list[str]) -> list[Any]:
        value = contract.get(key)
        if not isinstance(value, list):
            errors.append(f"contract: {key} must be a list")
            return []
        return value

    @staticmethod
    def _index_entries(entries: list[Any], key: str, scope: str, errors: list[str]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get(key), str) or not entry[key].strip():
                errors.append(f"{scope}: each entry requires a non-empty {key}")
                continue
            identifier = entry[key]
            if identifier in result:
                errors.append(f"{scope}:{identifier}: duplicate {scope} ID")
            else:
                result[identifier] = entry
        return result

    @staticmethod
    def _check_coverage(actual: dict[str, Any], expected: set[str], scope: str, errors: list[str]) -> None:
        for identifier in sorted(expected - actual.keys()):
            errors.append(f"{scope}:{identifier}: missing {scope} coverage")
        for identifier in sorted(actual.keys() - expected):
            errors.append(f"{scope}:{identifier}: unexpected {scope} ID")

    @staticmethod
    def _expected_ids(value: Any, scope: str, errors: list[str]) -> set[str]:
        if not isinstance(value, list) or any(not isinstance(identifier, str) for identifier in value):
            errors.append(f"contract: expected {scope} IDs must be a list of strings")
            return set()
        return set(value)

    @staticmethod
    def _evidence_list(entry: dict[str, Any], scope: str, errors: list[str]) -> list[Any]:
        evidence = entry.get("evidence")
        if not isinstance(evidence, list):
            errors.append(f"{scope}: evidence must be a list")
            return []
        return evidence

    @staticmethod
    def _string_id_list(value: Any, scope: str, errors: list[str]) -> list[str]:
        if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
            errors.append(f"{scope} must be a list of non-empty IDs")
            return []
        if len(value) != len(set(value)):
            errors.append(f"{scope} contains duplicate IDs")
        return value

    @staticmethod
    def _reason(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    @staticmethod
    def _outcome(result: Any) -> str:
        if isinstance(result, dict):
            result = result.get("result", result.get("status", ""))
        value = str(result or "").strip()
        if value.upper() in {"PASS", "FAIL", "REVIEW"}:
            return value.upper()
        if value in {"通过", "符合", "合格"}:
            return "PASS"
        if value in {"不通过", "不符合", "不合格"}:
            return "FAIL"
        return value.casefold()
