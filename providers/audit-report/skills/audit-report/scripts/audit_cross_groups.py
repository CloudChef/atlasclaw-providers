# -*- coding: utf-8 -*-
"""Parse and structurally validate model-planned cross-project review groups."""
from __future__ import annotations

import json
import re
from typing import Any


_GROUP_PLAN_BLOCK = re.compile(r"```audit_group_plan\s*\n(.*?)\n```", re.DOTALL)


def parse_and_validate_group_plan(
    raw_plan: str | dict[str, Any] | None,
    project_ids: list[str],
    facts: list[dict[str, Any]],
    rule_ids: list[str],
    unassigned_pages: list[int],
    unavailable_project_scopes: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse a planner response and validate references and declared coverage.

    Facts are namespaced as ``<escaped-project>::<escaped-fact>`` in groups and
    comparison scopes. Each rule/fact relationship must occur in a complete
    model-declared scope or have a rule-specific exclusion reason. Page coverage
    is checked independently from project-fact comparison scopes.
    """
    errors: list[str] = []
    if isinstance(raw_plan, str):
        parsed, parse_errors = _parse_json(raw_plan)
        errors.extend(parse_errors)
    elif isinstance(raw_plan, dict):
        parsed = raw_plan
    else:
        parsed = None
        errors.append("plan: response must be a JSON object or JSON text")
    if not isinstance(parsed, dict):
        if parsed is not None:
            errors.append("plan: top-level value must be an object")
        return None, errors

    known_projects = _expected_strings(project_ids, "project", errors)
    known_rules = _expected_strings(rule_ids, "rule", errors)
    known_pages = _expected_pages(unassigned_pages, errors)
    fact_index = _expected_facts(facts, known_projects, known_rules, errors)
    unavailable = _validate_unavailable_scopes(
        unavailable_project_scopes or [], known_projects, known_rules, errors,
    )
    if type(parsed.get("schema_version")) is not int or parsed.get("schema_version") != 2:
        errors.append("plan: schema_version must be 2")
    if "excluded_pages" in parsed:
        errors.append("plan: excluded_pages is unsupported; every unassigned page must be grouped")

    dispositions = _normalize_dispositions(
        _list(parsed.get("rule_dispositions"), "rule_dispositions", errors), known_rules, errors,
    )
    scopes = _normalize_scopes(
        _list(parsed.get("comparison_scopes"), "comparison_scopes", errors),
        fact_index, known_projects, known_rules, known_pages, errors,
    )
    exclusions = _normalize_fact_rule_exclusions(
        _list(parsed.get("excluded_fact_rules"), "excluded_fact_rules", errors),
        fact_index, known_rules, errors,
    )
    groups = _normalize_groups(
        _list(parsed.get("groups"), "groups", errors), known_projects, fact_index,
        scopes, known_rules, known_pages, errors,
    )
    unavailable_acknowledgements = _normalize_unavailable_acknowledgements(
        _list(parsed.get("unavailable_project_acknowledgements"), "unavailable_project_acknowledgements", errors),
        unavailable, errors,
    )

    group_ids = [group["id"] for group in groups if group["id"]]
    if len(group_ids) != len(set(group_ids)):
        duplicates = sorted({group_id for group_id in group_ids if group_ids.count(group_id) > 1})
        errors.extend(f"group:{group_id}: duplicate group ID {group_id}" for group_id in duplicates)

    _check_relationship_coverage(groups, scopes, exclusions, fact_index, dispositions, errors)
    _check_page_coverage(groups, known_pages, errors)
    _check_rule_page_coverage(groups, known_rules, known_pages, errors)

    normalized = {
        "schema_version": 2,
        "groups": sorted(groups, key=lambda group: group["id"]),
        "comparison_scopes": sorted(scopes, key=lambda item: item["id"]),
        "rule_dispositions": sorted(dispositions, key=lambda item: item["rule_id"]),
        "excluded_fact_rules": sorted(exclusions, key=lambda item: (item["fact_id"], item["rule_id"])),
        "unavailable_project_scopes": unavailable,
        "unavailable_project_acknowledgements": sorted(
            unavailable_acknowledgements, key=lambda item: item["project_id"],
        ),
    }
    return normalized, errors


def _parse_json(raw: str) -> tuple[Any, list[str]]:
    blocks = list(_GROUP_PLAN_BLOCK.finditer(raw))
    if blocks:
        if len(blocks) != 1:
            return None, [f"plan: expected one audit_group_plan block; found {len(blocks)}"]
        raw = blocks[0].group(1)
    try:
        return json.loads(raw), []
    except json.JSONDecodeError as exc:
        return None, [f"plan: invalid JSON at line {exc.lineno}, column {exc.colno}"]


def _expected_strings(value: Any, scope: str, errors: list[str]) -> set[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        errors.append(f"plan: expected {scope} IDs must be a list of non-empty strings")
        return set()
    if len(value) != len(set(value)):
        errors.append(f"plan: expected {scope} IDs contain duplicates")
    return set(value)


def _expected_pages(value: Any, errors: list[str]) -> set[int]:
    if not isinstance(value, list) or any(type(page) is not int or page < 1 for page in value):
        errors.append("plan: expected unassigned pages must be a list of positive integers")
        return set()
    if len(value) != len(set(value)):
        errors.append("plan: expected unassigned pages contain duplicates")
    return set(value)


def _expected_facts(
    facts: Any, known_projects: set[str], known_rules: set[str], errors: list[str],
) -> dict[str, dict[str, Any]]:
    if not isinstance(facts, list):
        errors.append("plan: expected facts must be a list")
        return {}
    result: dict[str, dict[str, Any]] = {}
    for index, fact in enumerate(facts):
        if not isinstance(fact, dict):
            errors.append(f"fact[{index}]: expected fact must be an object")
            continue
        project_id, fact_id = fact.get("project_id"), fact.get("id")
        if not isinstance(project_id, str) or not project_id.strip():
            errors.append(f"fact[{index}]: project_id must be non-empty text")
            continue
        if not isinstance(fact_id, str) or not fact_id.strip():
            errors.append(f"fact[{index}]: id must be non-empty text")
            continue
        key = _fact_key(project_id, fact_id)
        if project_id not in known_projects:
            errors.append(f"fact:{key}: unknown project ID {project_id}")
        if key in result:
            errors.append(f"fact:{key}: duplicate expected fact")
            continue
        linked = _string_list(fact.get("rule_ids"), f"fact:{key}.rule_ids", errors)
        for rule_id in linked:
            if rule_id not in known_rules:
                errors.append(f"fact:{key}: unknown linked rule ID {rule_id}")
        result[key] = {"project_id": project_id, "id": fact_id, "rule_ids": linked}
    return result


def _normalize_dispositions(
    items: list[Any], known_rules: set[str], errors: list[str],
) -> list[dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"rule_dispositions[{index}]: entry must be an object")
            continue
        rule_id = item.get("rule_id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            errors.append(f"rule_dispositions[{index}]: rule_id must be non-empty text")
            continue
        if rule_id in result:
            errors.append(f"rule:{rule_id}: duplicate rule disposition")
            continue
        disposition = item.get("disposition")
        if not isinstance(disposition, str) or disposition not in {"cross", "project_only"}:
            errors.append(f"rule:{rule_id}: disposition must be cross or project_only")
            disposition = "project_only"
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"rule:{rule_id}: disposition reason must be non-empty")
            reason = ""
        if rule_id not in known_rules:
            errors.append(f"rule:{rule_id}: unknown rule ID {rule_id}")
        result[rule_id] = {"rule_id": rule_id, "disposition": disposition, "reason": reason}
    for rule_id in sorted(known_rules - result.keys()):
        errors.append(f"rule:{rule_id}: missing rule disposition")
    for rule_id in sorted(result.keys() - known_rules):
        errors.append(f"rule:{rule_id}: unexpected rule disposition")
    return list(result.values())


def _normalize_scopes(
    items: list[Any], facts: dict[str, dict[str, Any]], known_projects: set[str],
    known_rules: set[str], known_pages: set[int], errors: list[str],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"comparison_scopes[{index}]: entry must be an object")
            continue
        scope_id, rule_id = item.get("id"), item.get("rule_id")
        if not isinstance(scope_id, str) or not scope_id.strip():
            errors.append(f"comparison_scopes[{index}]: id must be non-empty text")
            continue
        if scope_id in ids:
            errors.append(f"scope:{scope_id}: duplicate scope ID")
        ids.add(scope_id)
        if not isinstance(rule_id, str) or not rule_id.strip():
            errors.append(f"scope:{scope_id}: rule_id must be non-empty text")
            continue
        if rule_id not in known_rules:
            errors.append(f"scope:{scope_id}: unknown rule ID {rule_id}")
        fact_ids = _string_list(item.get("fact_ids", []), f"scope:{scope_id}.fact_ids", errors)
        project_ids = _string_list(item.get("project_ids", []), f"scope:{scope_id}.project_ids", errors)
        pages = _integer_list(item.get("unassigned_pages", []), f"scope:{scope_id}.unassigned_pages", errors)
        if not fact_ids and not project_ids and not pages:
            errors.append(f"scope:{scope_id}: requires facts, projects, or unassigned pages")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"scope:{scope_id}: reason must describe the required comparison relationship")
            reason = ""
        for fact_id in fact_ids:
            fact = facts.get(fact_id)
            if fact is None:
                errors.append(f"scope:{scope_id}: unknown fact ID {fact_id}")
            elif rule_id not in fact["rule_ids"]:
                errors.append(f"scope:{scope_id}: fact {fact_id} is not linked to rule {rule_id}")
        for project_id in project_ids:
            if project_id not in known_projects:
                errors.append(f"scope:{scope_id}: unknown project ID {project_id}")
        for page in pages:
            if page not in known_pages:
                errors.append(f"scope:{scope_id}: unknown unassigned page {page}")
        result.append({"id": scope_id, "rule_id": rule_id, "fact_ids": sorted(set(fact_ids)),
                       "project_ids": sorted(set(project_ids)), "unassigned_pages": sorted(set(pages)),
                       "reason": reason})
    return result


def _normalize_fact_rule_exclusions(
    items: list[Any], facts: dict[str, dict[str, Any]], known_rules: set[str], errors: list[str],
) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"excluded_fact_rules[{index}]: entry must be an object")
            continue
        project_id, local_id, rule_id = item.get("project_id"), item.get("fact_id"), item.get("rule_id")
        if not isinstance(project_id, str) or not project_id.strip():
            errors.append(f"excluded_fact_rules[{index}]: project_id must be non-empty text")
            continue
        if not isinstance(local_id, str) or not local_id.strip():
            errors.append(f"excluded_fact_rules[{index}]: fact_id must be non-empty text")
            continue
        if not isinstance(rule_id, str) or not rule_id.strip():
            errors.append(f"excluded_fact_rules[{index}]: rule_id must be non-empty text")
            continue
        key = _fact_key(project_id, local_id)
        pair = (key, rule_id)
        if pair in seen:
            errors.append(f"fact:{key}: duplicate exclusion for rule {rule_id}")
            continue
        seen.add(pair)
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"fact:{key}: exclusion reason for rule {rule_id} must be non-empty")
            reason = ""
        if key not in facts:
            errors.append(f"fact:{key}: unknown fact ID {key}")
        elif rule_id not in facts[key]["rule_ids"]:
            errors.append(f"fact:{key}: not linked to excluded rule {rule_id}")
        if rule_id not in known_rules:
            errors.append(f"fact:{key}: unknown excluded rule ID {rule_id}")
        result.append({"project_id": project_id, "fact_id": key, "rule_id": rule_id, "reason": reason})
    return result


def _normalize_groups(
    items: list[Any], known_projects: set[str], facts: dict[str, dict[str, Any]],
    scopes: list[dict[str, Any]], known_rules: set[str], known_pages: set[int], errors: list[str],
) -> list[dict[str, Any]]:
    scope_index = {scope["id"]: scope for scope in scopes}
    groups: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"groups[{index}]: entry must be an object")
            continue
        group_id = item.get("id")
        if not isinstance(group_id, str) or not group_id.strip():
            errors.append(f"groups[{index}]: id must be non-empty text")
            group_id = f"invalid-{index}"
        rules = _string_list(item.get("rule_ids"), f"group:{group_id}.rule_ids", errors)
        if not rules:
            errors.append(f"group:{group_id}: rule_ids must contain at least one rule")
        scope_ids = _string_list(item.get("scope_ids"), f"group:{group_id}.scope_ids", errors)
        fact_ids = _string_list(item.get("fact_ids"), f"group:{group_id}.fact_ids", errors)
        projects = _string_list(item.get("project_ids"), f"group:{group_id}.project_ids", errors)
        pages = _integer_list(item.get("unassigned_pages"), f"group:{group_id}.unassigned_pages", errors)
        expected_facts: set[str] = set()
        expected_rules: set[str] = set()
        expected_pages: set[int] = set()
        expected_projects: set[str] = set()
        for scope_id in scope_ids:
            scope = scope_index.get(scope_id)
            if scope is None:
                errors.append(f"group:{group_id}: unknown comparison scope ID {scope_id}")
                continue
            expected_rules.add(scope["rule_id"])
            expected_facts.update(scope["fact_ids"])
            expected_pages.update(scope["unassigned_pages"])
            expected_projects.update(scope["project_ids"])
        for rule_id in rules:
            if rule_id not in known_rules:
                errors.append(f"group:{group_id}: unknown rule ID {rule_id}")
        if not expected_rules.issubset(set(rules)):
            errors.append(f"group:{group_id}: missing scope rule IDs {sorted(expected_rules - set(rules))}")
        if not pages and set(rules) != expected_rules:
            errors.append(f"group:{group_id}: rule_ids must exactly cover its declared comparison scopes")
        if set(fact_ids) != expected_facts:
            errors.append(f"group:{group_id}: fact_ids must exactly cover its declared comparison scopes")
        for project_id in projects:
            if project_id not in known_projects:
                errors.append(f"group:{group_id}: unknown project ID {project_id}")
        required_projects = expected_projects | {
            facts[fact_id]["project_id"] for fact_id in expected_facts if fact_id in facts
        }
        if set(projects) != required_projects:
            errors.append(f"group:{group_id}: project_ids must exactly cover its comparison scopes")
        if not expected_pages.issubset(set(pages)):
            errors.append(f"group:{group_id}: unassigned_pages omit pages represented by its comparison scopes")
        for page in pages:
            if page not in known_pages:
                errors.append(f"group:{group_id}: unknown unassigned page {page}")
        groups.append({
            "id": group_id, "rule_ids": sorted(set(rules)), "scope_ids": sorted(set(scope_ids)),
            "fact_ids": sorted(set(fact_ids)), "project_ids": sorted(set(projects)),
            "unassigned_pages": sorted(set(pages)),
        })
    return groups


def _check_relationship_coverage(
    groups: list[dict[str, Any]], scopes: list[dict[str, Any]],
    exclusions: list[dict[str, str]], facts: dict[str, dict[str, Any]],
    dispositions: list[dict[str, str]], errors: list[str],
) -> None:
    assigned_scopes = [scope_id for group in groups for scope_id in group["scope_ids"]]
    for scope_id in sorted(set(assigned_scopes) - {scope["id"] for scope in scopes}):
        errors.append(f"scope:{scope_id}: assigned scope is not declared")
    for scope_id in sorted({scope_id for scope_id in assigned_scopes if assigned_scopes.count(scope_id) > 1}):
        errors.append(f"scope:{scope_id}: comparison scope is assigned to multiple groups")
    assigned = set(assigned_scopes)
    for scope in scopes:
        if scope["id"] not in assigned:
            errors.append(f"scope:{scope['id']}: comparison scope is not assigned to a group")

    scoped_pairs = {
        (fact_id, scope["rule_id"])
        for scope in scopes for fact_id in scope["fact_ids"]
    }
    excluded_pairs = {(item["fact_id"], item["rule_id"]) for item in exclusions}
    for pair in sorted(scoped_pairs & excluded_pairs):
        errors.append(f"fact:{pair[0]}: rule {pair[1]} cannot be both scoped and excluded")
    for fact_id, fact in facts.items():
        for rule_id in fact["rule_ids"]:
            pair = (fact_id, rule_id)
            if pair not in scoped_pairs and pair not in excluded_pairs:
                errors.append(f"fact:{fact_id}: rule relationship {rule_id} is not scoped or explicitly excluded")
    disposition_by_rule = {item["rule_id"]: item["disposition"] for item in dispositions}
    scopes_by_rule = {scope["rule_id"] for scope in scopes}
    for rule_id, disposition in disposition_by_rule.items():
        if disposition == "cross" and rule_id not in scopes_by_rule:
            errors.append(f"rule:{rule_id}: cross disposition has no declared comparison scope")
        if disposition == "project_only" and rule_id in scopes_by_rule:
            errors.append(f"rule:{rule_id}: project-only rule has a project-fact comparison scope")


def _check_page_coverage(groups: list[dict[str, Any]], known_pages: set[int], errors: list[str]) -> None:
    grouped = {page for group in groups for page in group["unassigned_pages"]}
    for page in sorted(known_pages - grouped):
        errors.append(f"unassigned page {page} is not assigned to a group")


def _check_rule_page_coverage(
    groups: list[dict[str, Any]], known_rules: set[str], known_pages: set[int], errors: list[str],
) -> None:
    """Require every enabled rule to cover every unassigned page, independent of facts."""
    for rule_id in sorted(known_rules):
        covered = {
            page for group in groups if rule_id in group["rule_ids"]
            for page in group["unassigned_pages"]
        }
        for page in sorted(known_pages - covered):
            errors.append(f"rule:{rule_id}: unassigned page {page} is not covered by a group")


def _validate_unavailable_scopes(
    scopes: list[dict[str, Any]], known_projects: set[str], known_rules: set[str], errors: list[str],
) -> list[dict[str, Any]]:
    result = []
    for index, scope in enumerate(scopes):
        if not isinstance(scope, dict):
            errors.append(f"unavailable_project_scopes[{index}]: entry must be an object")
            continue
        project_id = scope.get("project_id")
        if not isinstance(project_id, str) or not project_id.strip() or project_id not in known_projects:
            errors.append(f"unavailable_project_scopes[{index}]: unknown or invalid project_id")
            continue
        rules = _string_list(scope.get("rule_ids"), f"unavailable:{project_id}.rule_ids", errors)
        if set(rules) != known_rules:
            errors.append(f"unavailable:{project_id}: failed scope must preserve every enabled rule")
        page_ranges = scope.get("page_ranges")
        if not isinstance(page_ranges, list) or any(
            not isinstance(pair, list) or len(pair) != 2 or any(type(page) is not int or page < 1 for page in pair)
            or pair[0] > pair[1] for pair in page_ranges
        ):
            errors.append(f"unavailable:{project_id}: page_ranges must contain positive [start, end] pairs")
            page_ranges = []
        result.append({key: scope[key] for key in (
            "scope_id", "project_id", "title", "page_ranges", "rule_ids", "material_ids", "request_sequences",
            "status", "error_type", "reason",
        ) if key in scope})
    return result


def _normalize_unavailable_acknowledgements(
    items: list[Any], unavailable: list[dict[str, Any]], errors: list[str],
) -> list[dict[str, str]]:
    required = {item["project_id"] for item in unavailable}
    result: dict[str, dict[str, str]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(f"unavailable_project_acknowledgements[{index}]: entry must be an object")
            continue
        project_id, reason = item.get("project_id"), item.get("reason")
        if not isinstance(project_id, str) or project_id not in required:
            errors.append(f"unavailable_project_acknowledgements[{index}]: unknown project ID")
            continue
        if project_id in result:
            errors.append(f"unavailable:{project_id}: duplicate failed-scope acknowledgement")
            continue
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"unavailable:{project_id}: acknowledgement reason must be non-empty")
            reason = ""
        result[project_id] = {"project_id": project_id, "reason": reason}
    for project_id in sorted(required - result.keys()):
        errors.append(f"unavailable:{project_id}: failed project scope is not acknowledged by the plan")
    return list(result.values())


def _list(value: Any, name: str, errors: list[str]) -> list[Any]:
    if not isinstance(value, list):
        errors.append(f"plan: {name} must be a list")
        return []
    return value


def _string_list(value: Any, scope: str, errors: list[str]) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        errors.append(f"{scope} must be a list of non-empty strings")
        return []
    if len(value) != len(set(value)):
        errors.append(f"{scope} contains duplicate IDs")
    return value


def _integer_list(value: Any, scope: str, errors: list[str]) -> list[int]:
    if not isinstance(value, list) or any(type(item) is not int or item < 1 for item in value):
        errors.append(f"{scope} must be a list of positive integers")
        return []
    if len(value) != len(set(value)):
        errors.append(f"{scope} contains duplicate pages")
    return value


def _fact_key(project_id: str, fact_id: str) -> str:
    """Encode components so the ``::`` separator cannot collide with source IDs."""
    escape = lambda part: part.replace("%", "%25").replace(":", "%3A")
    return f"{escape(project_id)}::{escape(fact_id)}"
