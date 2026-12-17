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
    *,
    repairable_scope_ids: list[str] | None = None,
    scope_repair: tuple[str, list[str]] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse a planner response and validate references and declared coverage.

    Facts are namespaced as ``<escaped-project>::<escaped-fact>`` in groups and
    comparison scopes. Each rule/fact relationship must occur in a complete
    model-declared scope or have a rule-specific exclusion reason. Page coverage
    is checked independently from project-fact comparison scopes. On request,
    report which scopes can be repaired in isolation. A retry may supply just
    those edits or a complete replacement plan. Both undergo full validation.
    """
    errors: list[str] = []
    if repairable_scope_ids is not None:
        repairable_scope_ids.clear()
    if isinstance(raw_plan, str):
        parsed, parse_errors = _parse_json(raw_plan)
        errors.extend(parse_errors)
    elif isinstance(raw_plan, dict):
        parsed = raw_plan
    else:
        parsed = None
        errors.append("plan: response must be a JSON object or JSON text")
    if scope_repair and isinstance(parsed, dict) and "scope_updates" in parsed:
        parsed, errors = _apply_scope_updates(parsed, *scope_repair)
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
    unlinked_fact_scopes: list[str] = []
    scopes = _normalize_scopes(
        _list(parsed.get("comparison_scopes"), "comparison_scopes", errors),
        fact_index, known_projects, known_rules, known_pages, errors, unlinked_fact_scopes,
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
    if repairable_scope_ids is not None and len(unlinked_fact_scopes) == len(errors):
        repairable_scope_ids.extend(sorted(set(unlinked_fact_scopes)))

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


def _apply_scope_updates(
    response: dict[str, Any], original: str, scope_ids: list[str],
) -> tuple[dict[str, Any] | None, list[str]]:
    updates = response.get("scope_updates")
    if (set(response) != {"scope_updates"} or not isinstance(updates, dict)
            or not scope_ids or set(updates) != set(scope_ids)):
        return None, ["plan: scope_updates must contain exactly the requested scope IDs"]
    for scope_id, update in updates.items():
        if (not isinstance(update, dict) or not {"fact_ids", "reason"} <= update.keys()
                or update.keys() - {"fact_ids", "project_ids", "reason"}):
            return None, [f"scope:{scope_id}: update requires fact_ids and reason; project_ids is optional"]
    # Only the previously validated response with isolated link errors is eligible.
    plan, errors = _parse_json(original)
    if not isinstance(plan, dict) or errors:
        return None, ["plan: the original scope repair plan is unreadable"]
    for scope in plan["comparison_scopes"]:
        if scope["id"] in updates:
            scope.update(updates[scope["id"]])
    for group in plan["groups"]:
        if updates.keys() & set(group["scope_ids"]):
            # Both fields are exact unions. Recompute them from the revised scopes.
            group.pop("fact_ids", None)
            group.pop("project_ids", None)
    return plan, []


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
    known_rules: set[str], known_pages: set[int], errors: list[str], unlinked_fact_scopes: list[str],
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
                unlinked_fact_scopes.append(scope_id)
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
        required_projects = expected_projects | {
            facts[fact_id]["project_id"] for fact_id in expected_facts if fact_id in facts
        }
        if "fact_ids" in item:
            fact_ids = _string_list(item["fact_ids"], f"group:{group_id}.fact_ids", errors)
            if set(fact_ids) != expected_facts:
                errors.append(f"group:{group_id}: fact_ids must exactly cover its declared comparison scopes")
        if "project_ids" in item:
            projects = _string_list(item["project_ids"], f"group:{group_id}.project_ids", errors)
            for project_id in projects:
                if project_id not in known_projects:
                    errors.append(f"group:{group_id}: unknown project ID {project_id}")
            if set(projects) != required_projects:
                errors.append(f"group:{group_id}: project_ids must exactly cover its comparison scopes")
        if not expected_pages.issubset(set(pages)):
            errors.append(f"group:{group_id}: unassigned_pages omit pages represented by its comparison scopes")
        for page in pages:
            if page not in known_pages:
                errors.append(f"group:{group_id}: unknown unassigned page {page}")
        groups.append({
            "id": group_id, "rule_ids": sorted(set(rules)), "scope_ids": sorted(set(scope_ids)),
            "fact_ids": sorted(expected_facts), "project_ids": sorted(required_projects),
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


def build_single_project_fast_group_plan(
    project_ids: list[str],
    facts: list[dict[str, Any]],
    rule_ids: list[str],
    unassigned_pages: list[int],
    unavailable_project_scopes: list[dict[str, Any]] | None = None,
    *,
    max_rules_per_group: int = 12,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Build and validate a deterministic balanced parallel plan for short single-project reports.

    Avoids spending 1–2 LLM roundtrips on `cross-group-plan` when there is at most one
    project and <= 12 pages. Splits larger rule sets (>12 rules) evenly into parallel
    groups (e.g. 4 groups of ~12 rules for a 46-rule pack) so cross-review finishes in
    ~1/4 the wall-clock time without risking omitted rows from one oversized prompt.
    """
    unavailable = unavailable_project_scopes or []
    fact_ids_by_rule: dict[str, list[str]] = {rid: [] for rid in rule_ids}
    for fact in facts:
        pid = str(fact.get("project_id") or "")
        fid = str(fact.get("id") or "")
        if not pid or not fid:
            continue
        fkey = _fact_key(pid, fid)
        for rid in fact.get("rule_ids") or []:
            if rid in fact_ids_by_rule:
                fact_ids_by_rule[rid].append(fkey)

    scopes: list[dict[str, Any]] = []
    scope_by_rule: dict[str, str] = {}
    dispositions: list[dict[str, Any]] = []
    for idx, rid in enumerate(rule_ids, 1):
        rel_facts = list(dict.fromkeys(fact_ids_by_rule.get(rid, [])))
        if rel_facts or unassigned_pages:
            sid = f"S{idx}"
            scopes.append({
                "id": sid,
                "rule_id": rid,
                "fact_ids": rel_facts,
                "project_ids": list(project_ids) if rel_facts else [],
                "unassigned_pages": list(unassigned_pages),
                "reason": "单项目短报告直通均衡分组：覆盖未归属页与单项目关联事实。",
            })
            scope_by_rule[rid] = sid
            dispositions.append({
                "rule_id": rid,
                "disposition": "cross",
                "reason": "单项目短报告直通分组核查未归属页及全局规则。",
            })
        else:
            dispositions.append({
                "rule_id": rid,
                "disposition": "no_cross_relationship",
                "reason": "单项目短报告无未归属页与跨项目事实关系。",
            })

    groups: list[dict[str, Any]] = []
    active_rule_ids = [rid for rid in rule_ids if rid in scope_by_rule]
    if active_rule_ids or unassigned_pages:
        pool = list(rule_ids)
        chunk_size = max(1, int(max_rules_per_group))
        if len(pool) <= chunk_size:
            chunks = [pool]
        else:
            # Distribute evenly across ceil(len / chunk_size) groups (4 groups for 46 rules)
            group_count = (len(pool) + chunk_size - 1) // chunk_size
            base, rem = divmod(len(pool), group_count)
            chunks = []
            offset = 0
            for gi in range(group_count):
                sz = base + (1 if gi < rem else 0)
                chunks.append(pool[offset:offset + sz])
                offset += sz
        for gi, chunk in enumerate(chunks, 1):
            g_scope_ids = [scope_by_rule[rid] for rid in chunk if rid in scope_by_rule]
            g_facts = list(dict.fromkeys(
                fkey for rid in chunk for fkey in fact_ids_by_rule.get(rid, [])
            ))
            groups.append({
                "id": f"G{gi}",
                "rule_ids": chunk,
                "scope_ids": g_scope_ids,
                "fact_ids": g_facts,
                "project_ids": list(project_ids) if g_facts else [],
                "unassigned_pages": list(unassigned_pages),
            })

    ack = [
        {
            "project_id": str(item.get("project_id") or ""),
            "scope_id": str(item.get("scope_id") or f"project:{item.get('project_id')}"),
            "rule_ids": list(item.get("rule_ids") or []),
            "reason": "上游单项目未完成，直通分组已记录该不可用范围。",
        }
        for item in unavailable
        if isinstance(item, dict) and item.get("project_id")
    ]
    raw_plan = {
        "schema_version": 2,
        "rule_dispositions": dispositions,
        "comparison_scopes": scopes,
        "excluded_fact_rules": [],
        "groups": groups,
        "unavailable_project_acknowledgements": ack,
    }
    return parse_and_validate_group_plan(
        raw_plan, project_ids, facts, rule_ids, unassigned_pages, unavailable,
    )


_PUBLIC_PAGE_KEYWORDS = (
    "页码连续", "页码完整", "总页码", "目录", "章节号", "章节序号", "跳号",
    "报告编号", "样品数量", "分包声明", "认可状态", "oem认可",
    "中文语法", "英文语法", "中英文内容",
)
_CROSS_PROJECT_KEYWORDS = (
    "日期冲突", "顺序试验", "一天以上的重合", "重复使用", "重合的检测日期",
    "相同信息一致性", "重复出现的内容", "不同位置写法不一致", "检测标准的一致性",
    "不同页面", "复用", "误用", "结果评价验证", "目录部分的结果评价",
    "日期的逻辑性", "签发日期", "到样日期", "收样日期", "标准库",
)
_CROSS_ATTACHMENT_KEYWORDS = ("多份文档交叉", "委托单", "试验大纲", "测试计划", "原始记录")
_SINGLE_PROJECT_PRUNABLE_CROSS_KEYWORDS = (
    "顺序试验", "一天以上的重合", "重合的检测日期", "日期冲突", "不同检测项目",
)
_PUBLIC_OR_COVER_ANCHORS = ("目录", "封面", "签发", "到样", "收样", "标准库", "页眉", "页脚")
_PROJECT_ONLY_KEYWORDS = (
    "单项测试", "单项试验", "校准有效期", "覆盖到检测日期",
    "散发类", "生产日期大于15天", "要求时长", "时间的有效性",
    "时间戳", "时钟所示时间", "环境箱的时间",
    "设备台账", "设备遗漏",
    "照片比例", "ai生成", "照片内容与测试条件",
    "曲线", "检测环境", "温湿度", "温度、湿度",
    "常用单位书写", "结果单位验证", "相同检测项目的样品间",
    "结论与数据逻辑", "数据计算结果", "色差计算",
    "极限值", "结果判定验证", "评判要求", "结果的完整性",
)


def is_visual_cross_rule(rule_meta: dict[str, Any] | None) -> bool:
    """Return True when a rule requires page/photo/signature/stamp visual evidence."""
    if not isinstance(rule_meta, dict):
        return False
    if (rule_meta.get("check") or {}).get("type") == "visual" or "image" in (rule_meta.get("requires") or []):
        return True
    src_fields = rule_meta.get("source_fields") if isinstance(rule_meta.get("source_fields"), dict) else {}
    text = " ".join(
        str(x or "")
        for x in (
            src_fields.get("审核模块"),
            rule_meta.get("module"),
            rule_meta.get("source_title"),
            rule_meta.get("title"),
            rule_meta.get("item"),
            rule_meta.get("fail_when"),
            rule_meta.get("requirement"),
        )
    ).casefold()
    return any(
        kw in text
        for kw in (
            "照片", "图片", "图像", "签字", "签名", "印章", "公章", "水印", "曲线", "图注",
            "photo", "image", "signature", "stamp",
        )
    )


def classify_rule_cross_scope(
    rule_meta: dict[str, Any] | None,
    *,
    has_report_attachments: bool = False,
    has_standard_library: bool = True,
    project_count: int | None = None,
) -> tuple[str, str]:
    """Dynamically classify ANY rule into `project_only` | `public_page` | `cross`.

    Zero hardcoded rule IDs: inspects the uploaded rule's module/title/fail_when text.
    Ambiguous or novel custom rules fail-open to `cross` so no rule is ever silently dropped.
    """
    meta = rule_meta if isinstance(rule_meta, dict) else {}
    src_fields = meta.get("source_fields") if isinstance(meta.get("source_fields"), dict) else {}
    raw_text = " ".join(
        str(x or "")
        for x in (
            src_fields.get("审核模块"),
            meta.get("module"),
            meta.get("source_title"),
            meta.get("title"),
            meta.get("item"),
            meta.get("fail_when"),
            meta.get("requirement"),
        )
    )
    text = raw_text.casefold()

    # Multi-document attachment cross-check (e.g. R46): skip cross-review when no report attachments exist
    if any(k in text for k in _CROSS_ATTACHMENT_KEYWORDS):
        if has_report_attachments:
            return "cross", "已上传补充附件，需执行跨文档交叉核查"
        return "project_only", "未上传委托单/大纲等补充附件，已在分项审核内标记跳过，无需跨项目核查"

    # Standard-library check (e.g. R07): skip cross-review when no standard library was supplied
    if "标准库" in text and not has_standard_library:
        return "project_only", "未提供标准库参考资料，无需跨项目标准库比对"

    # Explicit single-project-only rules (R05, R11, R13-R16, R19, R21, R23, R26, R30-R31, R33-R34, R36-R37, R39-R45)
    # Check BEFORE generic cross keywords for rules that explicitly say 单项测试/单项试验/设备台账/校准有效期
    explicit_single_markers = (
        "单项测试", "单项试验", "设备台账", "覆盖到检测日期", "设备遗漏",
        "散发类", "生产日期大于15天", "要求时长", "时间的有效性",
        "时间戳", "时钟所示时间", "环境箱的时间",
        "照片比例", "ai生成", "照片内容与测试条件", "曲线",
        "检测环境", "温湿度", "温度、湿度",
        "常用单位书写", "结果单位验证", "相同检测项目的样品间",
        "结论与数据逻辑", "数据计算结果", "色差计算",
        "极限值", "结果判定验证", "结果的完整性",
    )
    if any(k in text for k in explicit_single_markers) and not any(
        c in text for c in ("日期冲突", "重合的检测日期", "重复使用", "复用", "误用", "目录部分的结果评价", "相同信息一致性")
    ):
        return "project_only", "单项检测内部规则，已在各分项审核内完整核查，公共页无需重复核验"

    if (
        project_count is not None
        and project_count <= 1
        and any(k in text for k in _SINGLE_PROJECT_PRUNABLE_CROSS_KEYWORDS)
        and not any(a in text for a in _PUBLIC_OR_COVER_ANCHORS)
    ):
        return "project_only", "报告仅含单个检测项目，无跨项目对比对象，已在分项审核内完整核查"

    if any(k in text for k in _CROSS_PROJECT_KEYWORDS):
        return "cross", "涉及跨项目对比或全文一致性，纳入跨项目一致性核查组"

    if any(k in text for k in _PUBLIC_PAGE_KEYWORDS):
        return "public_page", "涉及封面、目录、汇总页或签发页等公共页核查"

    if any(k in text for k in _PROJECT_ONLY_KEYWORDS):
        return "project_only", "单项检测内部规则，已在各分项审核内完整核查，公共页无需重复核验"

    # Unknown custom rule: fail-open into cross/public review so dynamic custom rules are never skipped
    return "cross", "自定义规则默认纳入公共页与跨项目核查以保障全覆盖"


def build_lean_cross_group_plan(
    project_ids: list[str],
    facts: list[dict[str, Any]],
    rule_ids: list[str],
    unassigned_pages: list[int],
    unavailable_project_scopes: list[dict[str, Any]] | None = None,
    *,
    rules_map: dict[str, dict[str, Any]] | None = None,
    has_report_attachments: bool = False,
    has_standard_library: bool = True,
    max_rules_per_group: int = 12,
) -> tuple[dict[str, Any], list[str]]:
    """Build a deterministic lean cross-group plan in 0.0s (no LLM planner call).

    Prunes pure single-project rules (`project_only`) from cross-review so they are
    NOT wasted on cover/TOC pages, and organizes only genuine `public_page` and
    `cross` rules into 1–2 focused parallel groups.
    """
    unavailable = unavailable_project_scopes or []
    rmap = rules_map or {}
    fact_by_key: dict[str, dict[str, Any]] = {}
    fact_ids_by_rule: dict[str, list[str]] = {rid: [] for rid in rule_ids}
    for fact in facts:
        pid = str(fact.get("project_id") or "")
        fid = str(fact.get("id") or "")
        if not pid or not fid:
            continue
        fkey = _fact_key(pid, fid)
        fact_by_key[fkey] = fact
        for rid in fact.get("rule_ids") or []:
            if rid in fact_ids_by_rule and fkey not in fact_ids_by_rule[rid]:
                fact_ids_by_rule[rid].append(fkey)

    public_rules: list[str] = []
    cross_rules: list[str] = []
    dispositions: list[dict[str, str]] = []
    scopes: list[dict[str, Any]] = []
    scope_by_rule: dict[str, str] = {}
    excluded_fact_rules: list[dict[str, str]] = []

    for idx, rid in enumerate(rule_ids, 1):
        bucket, reason = classify_rule_cross_scope(
            rmap.get(rid),
            has_report_attachments=has_report_attachments,
            has_standard_library=has_standard_library,
            project_count=len(project_ids),
        )
        rel_facts = list(fact_ids_by_rule.get(rid, []))
        if bucket == "project_only":
            dispositions.append({"rule_id": rid, "disposition": "project_only", "reason": reason})
            for fkey in rel_facts:
                fact = fact_by_key.get(fkey) or {}
                excluded_fact_rules.append({
                    "project_id": str(fact.get("project_id") or ""),
                    "fact_id": fkey,
                    "rule_id": rid,
                    "reason": reason,
                })
            continue

        if not rel_facts and not unassigned_pages:
            dispositions.append({
                "rule_id": rid,
                "disposition": "no_cross_relationship",
                "reason": "无未归属公共页且无跨项目关联事实",
            })
            continue

        sid = f"S{idx}"
        rel_projects = sorted({str(fact_by_key[fk].get("project_id") or "") for fk in rel_facts if fk in fact_by_key} - {""})
        scopes.append({
            "id": sid,
            "rule_id": rid,
            "fact_ids": sorted(rel_facts),
            "project_ids": rel_projects,
            "unassigned_pages": list(unassigned_pages),
            "reason": reason,
        })
        scope_by_rule[rid] = sid
        dispositions.append({"rule_id": rid, "disposition": "cross", "reason": reason})
        if bucket == "public_page":
            public_rules.append(rid)
        else:
            cross_rules.append(rid)

    def _split_chunks(items: list[str], limit: int) -> list[list[str]]:
        if not items:
            return []
        cap = max(1, int(limit))
        if len(items) <= cap:
            return [items]
        count = (len(items) + cap - 1) // cap
        base, rem = divmod(len(items), count)
        chunks: list[list[str]] = []
        pos = 0
        for gi in range(count):
            sz = base + (1 if gi < rem else 0)
            chunks.append(items[pos:pos + sz])
            pos += sz
        return chunks

    visual_cross_rules = [rid for rid in cross_rules if is_visual_cross_rule(rmap.get(rid))]
    text_cross_rules = [rid for rid in cross_rules if rid not in set(visual_cross_rules)]
    ordered_active = public_rules + text_cross_rules + visual_cross_rules
    needs_heavy_sharding = len(project_ids) >= 6 or len(facts) >= 24
    public_cap = min(max_rules_per_group, 6) if needs_heavy_sharding else max_rules_per_group
    cross_cap = min(max_rules_per_group, 5) if needs_heavy_sharding else max_rules_per_group
    if not ordered_active:
        rule_buckets: list[list[str]] = []
    elif not needs_heavy_sharding:
        # Small/medium reports (1–5 projects, <24 cross facts): pack into 1–2 balanced groups
        # of up to `max_rules_per_group` (12) instead of over-sharding into 5 contending LLM calls.
        rule_buckets = _split_chunks(ordered_active, max_rules_per_group)
    else:
        rule_buckets = (
            _split_chunks(public_rules, public_cap)
            + _split_chunks(text_cross_rules, cross_cap)
            + _split_chunks(visual_cross_rules, min(cross_cap, 4))
        )

    groups: list[dict[str, Any]] = []
    for gi, chunk in enumerate(rule_buckets, 1):
        g_scope_ids = [scope_by_rule[rid] for rid in chunk if rid in scope_by_rule]
        g_facts = sorted({fk for rid in chunk for fk in fact_ids_by_rule.get(rid, [])})
        g_projects = sorted({str(fact_by_key[fk].get("project_id") or "") for fk in g_facts if fk in fact_by_key} - {""})
        groups.append({
            "id": f"G{gi}",
            "rule_ids": sorted(chunk),
            "scope_ids": sorted(g_scope_ids),
            "fact_ids": g_facts,
            "project_ids": g_projects,
            "unassigned_pages": sorted(set(unassigned_pages)),
        })

    ack = [
        {
            "project_id": str(item.get("project_id") or ""),
            "reason": "上游项目未完成，精简分组规划已记录该不可用范围。",
        }
        for item in unavailable
        if isinstance(item, dict) and item.get("project_id")
    ]
    normalized_plan = {
        "schema_version": 2,
        "groups": groups,
        "comparison_scopes": sorted(scopes, key=lambda item: item["id"]),
        "rule_dispositions": sorted(dispositions, key=lambda item: item["rule_id"]),
        "excluded_fact_rules": sorted(excluded_fact_rules, key=lambda item: (item["fact_id"], item["rule_id"])),
        "unavailable_project_scopes": unavailable,
        "unavailable_project_acknowledgements": sorted(ack, key=lambda item: item["project_id"]),
    }
    return normalized_plan, []


def _fact_key(project_id: str, fact_id: str) -> str:
    """Encode components so the ``::`` separator cannot collide with source IDs."""
    escape = lambda part: part.replace("%", "%25").replace(":", "%3A")
    return f"{escape(project_id)}::{escape(fact_id)}"
