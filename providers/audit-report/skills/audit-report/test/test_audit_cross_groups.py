# -*- coding: utf-8 -*-
"""Tests for model-declared comparison scope validation."""

from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from audit_cross_groups import parse_and_validate_group_plan


def test_independent_objects_under_same_rule_can_use_separate_groups():
    facts = _facts([("P1", "DeviceA", ["R1"]), ("P2", "DeviceA", ["R1"]),
                    ("P3", "DeviceB", ["R1"]), ("P4", "DeviceB", ["R1"])])
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::DeviceA", "P2::DeviceA"], "Compare DeviceA records."),
                _scope("S2", "R1", ["P3::DeviceB", "P4::DeviceB"], "Compare DeviceB records.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::DeviceA", "P2::DeviceA"], ["P1", "P2"]),
                _group("G2", ["R1"], ["S2"], ["P3::DeviceB", "P4::DeviceB"], ["P3", "P4"])],
        dispositions=[_disposition("R1", "cross", "Compare two independent device relationships.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2", "P3", "P4"], facts, ["R1"], [])

    assert not errors
    assert [group["scope_ids"] for group in normalized["groups"]] == [["S1"], ["S2"]]


def test_linked_comparison_scope_cannot_be_split_across_groups():
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1", "P2::F1"], "These records are linked by the same relation.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::F1"], ["P1"]),
                _group("G2", ["R1"], [], ["P2::F1"], ["P2"])],
        dispositions=[_disposition("R1", "cross", "Compare linked records.")],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], _facts(), ["R1"], [])

    assert any("fact_ids must exactly cover its declared comparison scopes" in error for error in errors)


def test_page_only_rule_groups_do_not_force_project_facts_into_every_group():
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1", "P2::F1"], "Compare related records.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::F1", "P2::F1"], ["P1", "P2"]),
                _group("PAGES", ["R1"], [], [], [], [9, 10])],
        dispositions=[_disposition("R1", "cross", "Compare records and separately inspect report pages.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], _facts(), ["R1"], [9, 10])

    assert not errors
    assert normalized["groups"][1]["fact_ids"] == []
    assert normalized["groups"][1]["scope_ids"] == []


def test_group_cannot_add_unrelated_projects_or_rules_without_page_work():
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1"], "Compare the P1 fact under R1.")],
        groups=[_group("G1", ["R1", "R2"], ["S1"], ["P1::F1"], ["P1", "P2"])],
        dispositions=[_disposition("R1", "cross", "Compare P1."),
                      _disposition("R2", "project_only", "No comparison.")],
    )

    _, errors = parse_and_validate_group_plan(
        plan, ["P1", "P2"], _facts([("P1", "F1", ["R1"])]), ["R1", "R2"], [],
    )

    assert "group:G1: rule_ids must exactly cover its declared comparison scopes" in errors
    assert "group:G1: project_ids must exactly cover its comparison scopes" in errors


def test_page_work_may_add_rules_to_a_scoped_group():
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1"], "Compare the P1 fact under R1.")],
        groups=[_group("G1", ["R1", "R2"], ["S1"], ["P1::F1"], ["P1"], [8])],
        dispositions=[_disposition("R1", "cross", "Compare P1."),
                      _disposition("R2", "project_only", "No project-fact comparison remains.")],
    )

    normalized, errors = parse_and_validate_group_plan(
        plan, ["P1"], _facts([("P1", "F1", ["R1"])]), ["R1", "R2"], [8],
    )

    assert not errors
    assert normalized["groups"][0]["rule_ids"] == ["R1", "R2"]


def test_every_rule_must_cover_each_unassigned_page_even_when_project_only():
    plan = _plan(
        groups=[_group("PAGES", ["R1"], [], [], [], [9])],
        dispositions=[_disposition("R1", "project_only", "No project-fact comparison remains.")],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1"], [], ["R1", "R2"], [9])

    assert "rule:R2: unassigned page 9 is not covered by a group" in errors
    assert not any("project-only rule" in error for error in errors)


def test_multiple_rule_fact_can_be_compared_for_one_rule_and_excluded_for_another():
    facts = _facts([("P1", "F1", ["R1", "R2"]), ("P2", "F1", ["R1"])])
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1", "P2::F1"], "These records share a required R1 relationship.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::F1", "P2::F1"], ["P1", "P2"])],
        dispositions=[_disposition("R1", "cross", "Compare the linked records."),
                      _disposition("R2", "project_only", "No cross-project R2 comparison remains.")],
        excluded=[{"project_id": "P1", "fact_id": "F1", "rule_id": "R2",
                   "reason": "R2 concerns a completed local check only."}],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], facts, ["R1", "R2"], [])

    assert not errors
    assert normalized["groups"][0]["rule_ids"] == ["R1"]
    assert normalized["excluded_fact_rules"][0]["rule_id"] == "R2"


def test_true_global_comparison_scope_can_keep_all_records_together():
    facts = _facts([("P1", "F1", ["R1"]), ("P2", "F1", ["R1"]), ("P3", "F1", ["R1"])])
    all_facts = ["P1::F1", "P2::F1", "P3::F1"]
    plan = _plan(
        scopes=[_scope("GLOBAL", "R1", all_facts, "The rule requires comparing the records as one global set.")],
        groups=[_group("G1", ["R1"], ["GLOBAL"], all_facts, ["P1", "P2", "P3"])],
        dispositions=[_disposition("R1", "cross", "The rule requires a global comparison.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2", "P3"], facts, ["R1"], [])

    assert not errors
    assert normalized["comparison_scopes"][0]["fact_ids"] == all_facts


def test_global_page_comparison_can_be_declared_without_project_facts():
    plan = _plan(
        scopes=[{"id": "PAGE-GLOBAL", "rule_id": "R1", "fact_ids": [], "project_ids": [],
                 "unassigned_pages": [8, 9], "reason": "The rule requires comparing these pages together."}],
        groups=[_group("G1", ["R1"], ["PAGE-GLOBAL"], [], [], [8, 9])],
        dispositions=[_disposition("R1", "cross", "Compare report-level records on unassigned pages.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, [], [], ["R1"], [8, 9])

    assert not errors
    assert normalized["comparison_scopes"][0]["unassigned_pages"] == [8, 9]


def test_project_result_comparison_can_be_declared_without_fact_records():
    plan = _plan(
        scopes=[{"id": "RESULTS", "rule_id": "R1", "fact_ids": [],
                 "project_ids": ["P1", "P2"], "reason": "Compare completed project outcomes under this rule."}],
        groups=[_group("G1", ["R1"], ["RESULTS"], [], ["P1", "P2"])],
        dispositions=[_disposition("R1", "cross", "The rule requires comparing project outcomes.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], [], ["R1"], [])

    assert not errors
    assert normalized["comparison_scopes"][0]["project_ids"] == ["P1", "P2"]


def test_orphan_fact_rule_relationship_scope_and_unassigned_page_are_rejected():
    facts = _facts([("P1", "F1", ["R1"]), ("P2", "F2", ["R1"])])
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1"], "Compare the first record only.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::F1"], ["P1"], [8])],
        dispositions=[_disposition("R1", "cross", "Compare records.")],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], facts, ["R1"], [8])

    assert "fact:P2::F2: rule relationship R1 is not scoped or explicitly excluded" in errors


def test_unassigned_page_rule_coverage_can_be_union_of_groups():
    plan = _plan(
        groups=[_group("G1", ["R1", "R2"], [], [], [], [8]),
                _group("G2", ["R1", "R2"], [], [], [], [9])],
        dispositions=[_disposition("R1", "project_only", "No fact comparison."),
                      _disposition("R2", "project_only", "No fact comparison.")],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1"], [], ["R1", "R2"], [8, 9])

    assert not errors


def test_fact_must_not_be_both_scoped_and_excluded_for_same_rule():
    plan = _plan(
        scopes=[_scope("S1", "R1", ["P1::F1"], "Compare the fact under R1.")],
        groups=[_group("G1", ["R1"], ["S1"], ["P1::F1"], ["P1"])],
        dispositions=[_disposition("R1", "cross", "Compare the fact under R1.")],
        excluded=[{"project_id": "P1", "fact_id": "F1", "rule_id": "R1", "reason": "Not relevant."}],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1"], _facts([("P1", "F1", ["R1"])]), ["R1"], [])

    assert "fact:P1::F1: rule R1 cannot be both scoped and excluded" in errors


def test_failed_project_scope_must_be_acknowledged_without_treating_it_as_absence():
    unavailable = [{
        "project_id": "P2", "title": "Project 2", "page_ranges": [[5, 7]], "rule_ids": ["R1"],
        "material_ids": ["M1"], "request_sequences": ["project-review:P2:1"],
        "status": "failed", "reason": "Source read failed.",
    }]
    plan = _plan(
        groups=[], scopes=[],
        dispositions=[_disposition("R1", "project_only", "No additional facts were returned.")],
        acknowledgements=[],
    )

    _, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], [], ["R1"], [], unavailable)

    assert "unavailable:P2: failed project scope is not acknowledged by the plan" in errors


def test_acknowledged_failed_project_stays_explicit_in_normalized_plan():
    unavailable = [{
        "scope_id": "project:P2", "project_id": "P2", "title": "Project 2",
        "page_ranges": [[5, 7]], "rule_ids": ["R1"],
        "material_ids": ["M1"], "request_sequences": ["project-review:P2:1"],
        "status": "failed", "reason": "Source read failed.",
    }]
    plan = _plan(
        groups=[], scopes=[],
        dispositions=[_disposition("R1", "project_only", "No comparison can be completed from returned facts.")],
        acknowledgements=[{"project_id": "P2", "reason": "Project 2 source failed; its facts remain unknown."}],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P1", "P2"], [], ["R1"], [], unavailable)

    assert not errors
    assert normalized["unavailable_project_scopes"][0]["page_ranges"] == [[5, 7]]
    assert normalized["unavailable_project_scopes"][0]["scope_id"] == "project:P2"
    assert "remain unknown" in normalized["unavailable_project_acknowledgements"][0]["reason"]


def test_namespaced_fact_ids_escape_delimiters_and_percent_signs():
    facts = _facts([("P::A%", "F1::B%", ["R1"]), ("P", "A%::F1::B%", ["R1"])])
    first, second = "P%3A%3AA%25::F1%3A%3AB%25", "P::A%25%3A%3AF1%3A%3AB%25"
    plan = _plan(
        scopes=[_scope("S1", "R1", [first, second], "These records require one comparison relationship.")],
        groups=[_group("G1", ["R1"], ["S1"], [first, second], ["P::A%", "P"])],
        dispositions=[_disposition("R1", "cross", "Compare both records.")],
    )

    normalized, errors = parse_and_validate_group_plan(plan, ["P::A%", "P"], facts, ["R1"], [])

    assert not errors
    assert normalized["groups"][0]["fact_ids"] == [first, second]


def test_malformed_references_and_legacy_schema_are_rejected_for_planner_retry():
    plan = _plan(
        scopes=[], groups=[_group("G1", ["RX"], ["SX"], ["P9::F9"], ["P9"], [99])],
        dispositions=[_disposition("R1", "project_only", "No comparison.")],
    )
    plan["schema_version"] = 1

    _, errors = parse_and_validate_group_plan(plan, ["P1"], [], ["R1"], [8])

    assert "plan: schema_version must be 2" in errors
    assert any("unknown rule ID RX" in error for error in errors)
    assert any("unknown comparison scope ID SX" in error for error in errors)
    assert any("unknown project ID P9" in error for error in errors)
    assert any("unassigned page 99" in error for error in errors)
    assert any("unassigned page 8 is not assigned to a group" in error for error in errors)


def _plan(scopes=None, groups=None, dispositions=None, excluded=None, acknowledgements=None):
    return {
        "schema_version": 2,
        "comparison_scopes": list(scopes or []),
        "groups": list(groups or []),
        "rule_dispositions": list(dispositions or []),
        "excluded_fact_rules": list(excluded or []),
        "unavailable_project_acknowledgements": list(acknowledgements or []),
    }


def _scope(scope_id, rule_id, fact_ids, reason):
    return {"id": scope_id, "rule_id": rule_id, "fact_ids": list(fact_ids), "reason": reason}


def _group(group_id, rules, scopes, facts, projects, pages=None):
    return {"id": group_id, "rule_ids": list(rules), "scope_ids": list(scopes),
            "fact_ids": list(facts), "project_ids": list(projects), "unassigned_pages": list(pages or [])}


def _disposition(rule_id, disposition, reason):
    return {"rule_id": rule_id, "disposition": disposition, "reason": reason}


def _facts(rows=None):
    rows = rows if rows is not None else [("P1", "F1", ["R1"]), ("P2", "F1", ["R1"])]
    return [{"project_id": project_id, "id": fact_id, "rule_ids": rule_ids}
            for project_id, fact_id, rule_ids in rows]
