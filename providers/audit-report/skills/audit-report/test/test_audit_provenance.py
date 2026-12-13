# -*- coding: utf-8 -*-
"""Tests for stage-scoped evidence exposure and audit contract validation."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from audit_evidence import EvidenceStore
from audit_provenance import StageEvidence


def test_stage_exposure_is_independent_of_retrieval_and_other_stages():
    store = EvidenceStore([{"reference_id": "M02", "content": "unrelated\nvalid evidence"}], "", 0)
    first = StageEvidence("project-A", store)
    second = StageEvidence("project-B", store)
    first.expose("M02", 2, 2, "eager")

    assert store.snapshot()["sources"][0]["retrieved_lines"] == []
    accepted, _, errors = first.validate_contract(
        _contract(rule_evidence=[{"reference_id": "M02", "line_start": 2, "line_end": 2}]),
        ["R1"], ["M02"], {"R1": "PASS"},
    )
    borrowed, _, borrowed_errors = second.validate_contract(
        _contract(rule_evidence=[{"reference_id": "M02", "line_start": 2, "line_end": 2}]),
        ["R1"], ["M02"], {"R1": "PASS"},
    )

    assert accepted.count("```audit_contract") == 0
    assert not errors
    assert first.snapshot()["contract_citations"]
    assert borrowed == ""
    assert any("not exposed to stage" in error for error in borrowed_errors)


def test_evidence_store_exposes_original_text_and_physical_page_ranges():
    source = "### Page 1\nfirst\n### Page 2\nsecond\nlast"
    store = EvidenceStore([], source, 2)

    assert store.source_text("REPORT") == source
    assert store.source_ranges("REPORT", [2]) == [{
        "reference_id": "REPORT", "line_start": 3, "line_end": 5,
        "content_sha256": store.catalog()[0]["content_sha256"],
        "range_sha256": store.validate_range("REPORT", 3, 5)["range_sha256"],
        "source_position": [{"page": 2}, {"page": 2}, {"page": 2}], "page": 2,
    }]


def test_name_only_material_mention_cannot_ground_fake_pass_and_no_match_is_not_exposure():
    store = EvidenceStore([{"reference_id": "M02", "content": "there is no matching row"}], "", 0)
    stage = StageEvidence("project-A", store)
    request = {"reference_id": "M02", "operation": "search", "terms": ["missing"]}
    response = store.resolve(request)
    response["request"] = request
    stage.record_resolution(response)
    markdown = "Rule R1 passes because M02 was considered.\n\n" + _contract()

    clean, _, errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "PASS"})

    assert "audit_contract" not in clean
    assert any("requires evidence" in error for error in errors)
    assert stage.snapshot()["resolutions"][0]["status"] == "no_match"
    assert stage.snapshot()["resolutions"][0]["request"] == request
    assert stage.catalog()["exposed_ranges"] == []


def test_failed_resolution_snapshot_keeps_actual_request_or_none_without_synthesis():
    store = EvidenceStore([{"reference_id": "M02", "content": "available text"}], "", 0)
    stage = StageEvidence("project-A", store)
    failed_request = {"reference_id": "M02", "operation": "read", "line_start": 3, "line_end": 4}
    failed = store.resolve(failed_request)
    failed["request"] = failed_request
    stage.record_resolution(failed)
    no_request = store.resolve({"reference_id": "UNKNOWN", "operation": "read"})
    stage.record_resolution(no_request)

    resolutions = stage.snapshot()["resolutions"]
    assert resolutions[0]["status"] == "error"
    assert resolutions[0]["request"] == failed_request
    assert resolutions[1]["status"] == "error"
    assert resolutions[1]["request"] is None


def test_unclosed_contract_is_removed_from_clean_markdown_but_not_accepted():
    store = EvidenceStore([], "", 0)
    stage = StageEvidence("project-A", store)
    raw = "Human report body.\n\n```audit_contract\n{\"schema_version\":1}"

    clean, contract, errors = stage.validate_contract(raw, [], [], {})

    assert clean == "Human report body."
    assert contract is None
    assert "audit_contract" in raw
    assert any("unclosed audit_contract block" in error for error in errors)


def test_exposed_citation_must_stay_inside_the_exact_multiline_excel_range():
    store = EvidenceStore([{
        "reference_id": "M02", "content": "## Sheet: Main\n[Main!A1:B1] Head\n[Main!A2:B2] Good\n[Main!A3:B3] Other",
    }], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 3, 3, "eager")

    _, _, accepted_errors = stage.validate_contract(
        _contract(rule_evidence=[{"reference_id": "M02", "line_start": 3, "line_end": 3}]),
        ["R1"], ["M02"], {"R1": "PASS"},
    )
    _, _, outside_errors = stage.validate_contract(
        _contract(rule_evidence=[{"reference_id": "M02", "line_start": 2, "line_end": 3}]),
        ["R1"], ["M02"], {"R1": "PASS"},
    )

    assert not accepted_errors
    assert any("not exposed to stage" in error for error in outside_errors)


def test_adjacent_exposures_combine_for_citations():
    store = EvidenceStore([{"reference_id": "M02", "content": "a\nb\nc\nd\ne"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 3, "eager")
    stage.expose("M02", 4, 5, "read")
    citation = [{"reference_id": "M02", "line_start": 2, "line_end": 5}]

    _, _, errors = stage.validate_contract(_contract(rule_evidence=citation),
                                          ["R1"], ["M02"], {"R1": "PASS"})

    assert not errors


def test_used_material_can_cover_separate_ranges_for_different_linked_rules():
    store = EvidenceStore([{"reference_id": "M02", "content": "rule one evidence\nrule two evidence"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 2, "eager")
    data = {
        "schema_version": 1,
        "rules": [
            {"rule_id": "R1", "evidence": [_citation("M02", 1, 1)], "reason": "R1 evidence."},
            {"rule_id": "R2", "evidence": [_citation("M02", 2, 2)], "reason": "R2 evidence."},
        ],
        "materials": [{"reference_id": "M02", "status": "used", "rule_ids": ["R1", "R2"],
                       "reason": "Used by both rules.", "evidence": [_citation("M02", 1, 2)]}],
        "facts": [{"id": "F1", "rule_ids": ["R1"], "group_key": "g", "value": "v",
                   "evidence": [_citation("M02", 1, 1)]}],
    }

    _, _, errors = stage.validate_contract(_markdown(data), ["R1", "R2"], ["M02"],
                                          {"R1": "PASS", "R2": "PASS"})

    assert not errors


def test_rule_citation_alone_declares_used_material_link():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(rule_evidence=[_citation("M02", 1, 1)])
    data["materials"][0]["rule_ids"] = []
    data["facts"] = []
    data["facts_reason"] = "No facts are added."

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "PASS"})

    assert not errors


def test_valid_fact_citation_declares_material_link_for_its_rules():
    store = EvidenceStore([{"reference_id": "M02", "content": "fact evidence"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(
        rule_evidence=[],
        material_evidence=[_citation("M02", 1, 1)],
        fact_evidence=[_citation("M02", 1, 1)],
    )
    data["materials"][0]["rule_ids"] = []

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

    assert not errors


def test_invalid_fact_citation_does_not_declare_material_link():
    store = EvidenceStore([{"reference_id": "M02", "content": "fact evidence"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(
        rule_evidence=[],
        material_evidence=[_citation("M02", 1, 1)],
        fact_evidence=[],
    )
    data["materials"][0]["rule_ids"] = []

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

    assert "fact:F1: requires evidence" in errors
    assert "material:M02: used requires linked rule IDs" in errors


def test_unexposed_fact_citation_does_not_declare_material_link():
    store = EvidenceStore([{"reference_id": "M02", "content": "exposed\nhidden"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(
        rule_evidence=[],
        material_evidence=[_citation("M02", 1, 1)],
        fact_evidence=[_citation("M02", 2, 2)],
    )
    data["materials"][0]["rule_ids"] = []

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

    assert any("not exposed to stage" in error for error in errors)
    assert "material:M02: used requires linked rule IDs" in errors


def test_chinese_pass_and_fail_verdicts_require_rule_evidence():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    markdown = _contract(rule_evidence=[], material_status="not_applicable", material_evidence=[])

    _, _, pass_errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "通过"})
    _, _, fail_errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "不通过"})

    assert any("rule:R1: PASS requires evidence" == error for error in pass_errors)
    assert any("rule:R1: FAIL requires evidence" == error for error in fail_errors)


def test_facts_need_evidence_and_used_material_evidence_must_match_its_rule():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "report proof", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    stage.expose("REPORT", 1, 1, "read")
    rule_ref = [{"reference_id": "M02", "line_start": 1, "line_end": 1}]
    mismatched_material = [{"reference_id": "REPORT", "line_start": 1, "line_end": 1}]
    markdown = _contract(rule_evidence=rule_ref, material_evidence=mismatched_material, fact_evidence=[])

    _, _, errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "PASS"})

    assert any("fact:F1: requires evidence" in error for error in errors)
    assert any("material:M02: used evidence must cite M02" in error for error in errors)

    only_report_in_rule = _contract(
        rule_evidence=[{"reference_id": "REPORT", "line_start": 1, "line_end": 1}],
        material_evidence=rule_ref,
    )
    _, _, linkage_errors = stage.validate_contract(only_report_in_rule, ["R1"], ["M02"], {"R1": "PASS"})
    assert not linkage_errors


def test_upstream_no_match_trace_supports_unavailable_without_exposing_source():
    store = EvidenceStore([{"reference_id": "M02", "content": "no matching row"}], "", 0)
    stage = StageEvidence("cross-group-1", store)
    request = {"reference_id": "M02", "operation": "search", "terms": ["missing"]}
    response = store.resolve(request)
    response["request"] = request

    stage.record_upstream_resolution("project-review:P1", response)
    markdown = _contract(rule_evidence=[], material_status="unavailable", material_evidence=[],
                         facts=[], facts_reason="The project-stage lookup returned no match.")

    _, _, errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "REVIEW"})

    assert not errors
    snapshot = stage.snapshot()
    assert snapshot["upstream_resolutions"][0]["source_stage"] == "project-review:P1"
    assert snapshot["upstream_resolutions"][0]["request"] == request
    assert snapshot["upstream_resolutions"][0]["content_sha256"] == store.catalog()[0]["content_sha256"]
    assert not snapshot["exposed_ranges"]
    assert not snapshot["resolutions"]


def test_upstream_no_match_neither_grounds_pass_nor_grants_citation_rights():
    store = EvidenceStore([{"reference_id": "M02", "content": "source line"}], "", 0)
    stage = StageEvidence("cross-group-1", store)
    request = {"reference_id": "M02", "operation": "search", "terms": ["missing"]}
    response = store.resolve(request)
    response["request"] = request
    stage.record_upstream_resolution("project-review:P1", response)

    no_evidence = _contract(rule_evidence=[], material_status="unavailable", material_evidence=[],
                            facts=[], facts_reason="The upstream search returned no match.")
    _, _, pass_errors = stage.validate_contract(no_evidence, ["R1"], ["M02"], {"R1": "PASS"})
    hidden_citation = _contract(
        rule_evidence=[_citation("M02", 1, 1)], material_status="unavailable",
        material_evidence=[], facts=[], facts_reason="The upstream search returned no match.",
    )
    _, _, citation_errors = stage.validate_contract(
        hidden_citation, ["R1"], ["M02"], {"R1": "REVIEW"},
    )

    assert "rule:R1: PASS requires evidence" in pass_errors
    assert any("not exposed to stage" in error for error in citation_errors)
    assert any("evidence is used by a rule/fact but disposition is not used" in error
               for error in citation_errors)
    assert not stage.snapshot()["exposed_ranges"]


@pytest.mark.parametrize("invalid_field", ["source_hash", "request"])
def test_upstream_resolution_requires_matching_source_hash_and_actual_request(invalid_field: str):
    store = EvidenceStore([{"reference_id": "M02", "content": "source line"}], "", 0)
    stage = StageEvidence("cross-group-1", store)
    request = {"reference_id": "M02", "operation": "search", "terms": ["missing"]}
    response = store.resolve(request)
    response["request"] = request
    if invalid_field == "source_hash":
        response["content_sha256"] = "0" * 64
    else:
        response["request"] = None

    with pytest.raises(ValueError, match="upstream resolution"):
        stage.record_upstream_resolution("project-review:P1", response)

    assert not stage.snapshot()["upstream_resolutions"]
    assert not stage.snapshot()["exposed_ranges"]


def test_upstream_successful_read_metadata_cannot_support_unavailable_without_body():
    store = EvidenceStore([{"reference_id": "M02", "content": "source line"}], "", 0)
    stage = StageEvidence("cross-group-1", store)
    request = {"reference_id": "M02", "operation": "read", "line_start": 1, "line_end": 1}
    response = store.resolve(request)
    response["request"] = request

    with pytest.raises(ValueError, match="upstream resolution status"):
        stage.record_upstream_resolution("project-review:P1", response)

    assert not stage.snapshot()["upstream_resolutions"]
    assert not stage.snapshot()["exposed_ranges"]


def test_rule_references_prevent_inconsistent_material_exclusion_but_na_may_cite_evidence():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "read")
    citation = [{"reference_id": "M02", "line_start": 1, "line_end": 1}]
    excluded = _contract(rule_evidence=citation, material_status="not_applicable",
                         material_evidence=citation, fact_evidence=citation)

    _, _, excluded_errors = stage.validate_contract(excluded, ["R1"], ["M02"], {"R1": "NA"})
    _, _, na_errors = stage.validate_contract(
        _contract(rule_evidence=citation, material_evidence=citation, fact_evidence=citation),
        ["R1"], ["M02"], {"R1": "NA"},
    )

    assert any("material:M02: evidence is used by a rule/fact but disposition is not used" in error
               for error in excluded_errors)
    assert not any("NA outcome must not claim evidence" in error for error in na_errors)


def test_unused_unavailable_or_omitted_material_does_not_block_while_used_stays_strict():
    store = EvidenceStore([{"reference_id": "M02", "content": "no matching line"}], "", 0)
    stage = StageEvidence("project-A", store)

    # Unused/unavailable material without retrieval trace must not block the stage.
    untraced_unavailable = _contract(
        rule_evidence=[], material_status="unavailable", material_evidence=[],
        facts=[], facts_reason="No facts apply.",
    )
    _, _, untraced_errors = stage.validate_contract(untraced_unavailable, ["R1"], ["M02"], {"R1": "REVIEW"})
    assert not untraced_errors

    # Omitting an unused material from `materials` must not block the stage either.
    omitted_data = _contract_data(rule_evidence=[], facts=[], facts_reason="No facts apply.")
    omitted_data["materials"] = []
    _, _, omitted_errors = stage.validate_contract(_markdown(omitted_data), ["R1"], ["M02"], {"R1": "N/A"})
    assert not omitted_errors

    # Claiming `used` without exposed line ranges must still fail strictly.
    fake_used = _contract(
        rule_evidence=[], material_status="used", material_evidence=[],
        facts=[], facts_reason="No facts apply.",
    )
    _, _, used_errors = stage.validate_contract(fake_used, ["R1"], ["M02"], {"R1": "REVIEW"})
    assert any("material:M02: used requires exposed evidence" in error for error in used_errors)

    # Omitting a material that IS cited by a rule must still fail strictly.
    stage.expose("M02", 1, 1, "read")
    cited_omitted = _contract_data(
        rule_evidence=[_citation("M02", 1, 1)], facts=[], facts_reason="No facts apply.",
    )
    cited_omitted["materials"] = []
    _, _, cited_omitted_errors = stage.validate_contract(_markdown(cited_omitted), ["R1"], ["M02"], {"R1": "PASS"})
    assert any(
        "material:M02: evidence is used by a rule/fact but disposition is not used" in error
        for error in cited_omitted_errors
    )

    # Traced search no_match continues to pass cleanly as well.
    traced_stage = StageEvidence("project-B", store)
    traced_stage.record_resolution(store.resolve({"reference_id": "M02", "operation": "search", "terms": ["missing"]}))
    _, _, traceable_errors = traced_stage.validate_contract(untraced_unavailable, ["R1"], ["M02"], {"R1": "REVIEW"})
    assert not traceable_errors


def test_unavailable_material_can_be_supported_by_a_partial_successful_read():
    store = EvidenceStore([{"reference_id": "M02", "content": "first\nsecond\nthird"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.record_resolution(store.resolve({
        "reference_id": "M02", "operation": "read", "line_start": 1, "line_end": 2,
    }))
    partial = [{"reference_id": "M02", "line_start": 1, "line_end": 2}]
    markdown = _contract(rule_evidence=[], material_status="unavailable", material_evidence=partial,
                         facts=[], facts_reason="No cross-project facts apply.")

    _, _, errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "REVIEW"})

    assert not any("unavailable requires" in error for error in errors)


def test_unavailable_material_can_follow_a_complete_read_with_specific_reason():
    store = EvidenceStore([{"reference_id": "M02", "content": "available text\nwithout required fields"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.record_resolution(store.resolve({
        "reference_id": "M02", "operation": "read", "line_start": 1, "line_end": 2,
    }))
    citation = [_citation("M02", 1, 2)]
    data = _contract_data(rule_evidence=[], material_status="unavailable", material_evidence=citation,
                          facts=[], facts_reason="No cross-project facts apply.")
    data["materials"][0]["reason"] = "The required fields are absent from the complete source."

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

    assert not any("unavailable requires" in error for error in errors)


def test_unavailable_material_can_follow_eager_stage_exposure():
    store = EvidenceStore([{"reference_id": "M02", "content": "required fields are absent"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(rule_evidence=[], material_status="unavailable", material_evidence=[],
                          facts=[], facts_reason="No cross-project facts apply.")
    data["materials"][0]["reason"] = "The required fields are absent from the exposed content."

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

    assert not any("unavailable requires" in error for error in errors)


def test_schema_version_rejects_boolean_one():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    data = _contract_data(rule_evidence=[], material_status="not_applicable", material_evidence=[], facts=[])
    data["facts_reason"] = "No facts apply."
    data["schema_version"] = True

    _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "N/A"})

    assert "contract: schema_version must be 1" in errors


def test_unhashable_status_and_reference_values_return_errors_instead_of_raising():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    for status, reference_id in (([], []), ({}, {})):
        data = _contract_data(rule_evidence=[], material_status=status, material_evidence=[], facts=[])
        data["facts_reason"] = "No facts apply."
        data["rules"][0]["evidence"] = [_citation(reference_id, 1, 1)]

        _, _, errors = stage.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})

        assert any("material:M02: invalid status" in error for error in errors)
        assert any("invalid or unknown evidence range" in error for error in errors)


def test_invalid_expected_id_inputs_are_reported_without_raising():
    store = EvidenceStore([], "", 0)
    stage = StageEvidence("project-A", store)
    data = {"schema_version": 1, "rules": [], "materials": [], "facts": [],
            "facts_reason": "No facts apply."}

    _, _, errors = stage.validate_contract(_markdown(data), None, {"M02": True}, {})  # type: ignore[arg-type]

    assert any("expected rule IDs must be a list" in error for error in errors)
    assert any("expected material IDs must be a list" in error for error in errors)


def test_contract_coverage_and_duplicate_unknown_fact_and_material_ids_are_errors():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    data = _contract_data(rule_evidence=[{"reference_id": "M02", "line_start": 1, "line_end": 1}])
    data["rules"].append({"rule_id": "R1", "evidence": [], "reason": "Duplicate."})
    data["materials"].append({"reference_id": "M02", "status": "not_applicable", "rule_ids": [],
                               "reason": "Duplicate.", "evidence": []})
    data["facts"].append({"id": "F1", "rule_ids": ["R1"], "group_key": "g", "value": "v", "evidence": []})

    _, _, errors = stage.validate_contract(_markdown(data), ["R1", "R2"], ["M02"],
                                          {"R1": "PASS", "R2": "REVIEW"})

    assert any("missing rule" in error.lower() for error in errors)
    assert any("duplicate material" in error.lower() for error in errors)
    assert any("duplicate fact" in error.lower() for error in errors)


def test_successful_search_exposes_exact_spans_and_na_requires_matching_explicit_outcome():
    store = EvidenceStore([{"reference_id": "M02", "content": "header\nproof\nother"}], "", 0)
    stage = StageEvidence("project-A", store)
    response = store.resolve({"reference_id": "M02", "operation": "search", "terms": ["proof"]})
    stage.record_resolution(response)
    assert stage.catalog()["exposed_ranges"]

    data = _contract_data(rule_evidence=[], material_status="not_applicable", material_evidence=[], facts=[])
    data["facts_reason"] = "No cross-project facts apply."
    na = _markdown(data)

    _, _, without_na_errors = stage.validate_contract(na, ["R1"], ["M02"], {"R1": "PASS"})
    _, _, with_na_errors = stage.validate_contract(na, ["R1"], ["M02"], {"R1": "N/A"})

    assert any("requires evidence" in error for error in without_na_errors)
    assert not with_na_errors


def test_unknown_and_out_of_source_citations_are_scoped_errors():
    store = EvidenceStore([{"reference_id": "M02", "content": "proof"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M02", 1, 1, "eager")
    markdown = _contract(rule_evidence=[
        {"reference_id": "M02", "line_start": 1, "line_end": 2},
        {"reference_id": "UNKNOWN", "line_start": 1, "line_end": 1},
    ])

    _, _, errors = stage.validate_contract(markdown, ["R1"], ["M02"], {"R1": "PASS"})

    assert any(error.startswith("rule:R1:") and "invalid or unknown" in error for error in errors)


def _contract(
    rule_evidence: list[dict[str, object]] | None = None,
    material_status: str = "used",
    material_evidence: list[dict[str, object]] | None = None,
    fact_evidence: list[dict[str, object]] | None = None,
    facts: list[dict[str, object]] | None = None,
    facts_reason: str | None = None,
) -> str:
    return _markdown(_contract_data(rule_evidence, material_status, material_evidence,
                                    fact_evidence, facts=facts, facts_reason=facts_reason))


def _markdown(data: dict[str, object]) -> str:
    import json

    return "```audit_contract\n" + json.dumps(data) + "\n```"


def _citation(reference_id: str, line_start: int, line_end: int) -> dict[str, object]:
    return {"reference_id": reference_id, "line_start": line_start, "line_end": line_end}


def _contract_data(
    rule_evidence: list[dict[str, object]] | None = None,
    material_status: str = "used",
    material_evidence: list[dict[str, object]] | None = None,
    fact_evidence: list[dict[str, object]] | None = None,
    facts: list[dict[str, object]] | None = None,
    facts_reason: str | None = None,
) -> dict[str, object]:
    rule_evidence = [] if rule_evidence is None else rule_evidence
    material_evidence = rule_evidence if material_evidence is None else material_evidence
    fact_evidence = rule_evidence if fact_evidence is None else fact_evidence
    data = {
        "schema_version": 1,
        "rules": [{"rule_id": "R1", "evidence": rule_evidence, "reason": "Evaluated."}],
        "materials": [{"reference_id": "M02", "status": material_status, "rule_ids": ["R1"],
                       "reason": "Disposition recorded.", "evidence": material_evidence}],
        "facts": ([{"id": "F1", "rule_ids": ["R1"], "group_key": "g", "value": "v",
                    "evidence": fact_evidence}] if facts is None else facts),
    }
    if facts_reason is not None:
        data["facts_reason"] = facts_reason
    return data


def test_material_unavailable_aliases_do_not_block_unused_while_used_still_requires_evidence():
    store = EvidenceStore([{"reference_id": "M02", "content": "source text"}], "", 0)
    untraced = StageEvidence("project-A", store)
    for alias in ("no_match", "no_matches", "read_failure", "unreadable"):
        data = _contract_data(rule_evidence=[], material_status=alias, material_evidence=[], facts=[], facts_reason="No facts.")
        del data["materials"][0]["evidence"]
        _, _, errors = untraced.validate_contract(_markdown(data), ["R1"], ["M02"], {"R1": "REVIEW"})
        assert not errors

    # Citing an unexposed line under an unavailable alias must still be rejected.
    bad_citation = _contract_data(
        rule_evidence=[], material_status="no_match", material_evidence=[_citation("M02", 1, 1)],
        facts=[], facts_reason="No facts.",
    )
    _, _, unexposed_errors = untraced.validate_contract(_markdown(bad_citation), ["R1"], ["M02"], {"R1": "REVIEW"})
    assert any("not exposed to stage" in err for err in unexposed_errors)

    traced = StageEvidence("project-B", store)
    traced.record_resolution(store.resolve({"reference_id": "M02", "operation": "search", "terms": ["absent"]}))
    used_missing_ev = _contract_data(rule_evidence=[], material_status="used", facts=[], facts_reason="No facts.")
    del used_missing_ev["materials"][0]["evidence"]
    _, _, used_errors = traced.validate_contract(_markdown(used_missing_ev), ["R1"], ["M02"], {"R1": "REVIEW"})
    assert any("material:M02: evidence must be a list" in err for err in used_errors)


def test_review_rule_may_cite_exposed_unavailable_material_but_pass_cannot():
    store = EvidenceStore([{"reference_id": "M06", "content": "visual review incomplete"}], "", 0)
    stage = StageEvidence("project-A", store)
    stage.expose("M06", 1, 1, "read")
    data = {
        "schema_version": 1,
        "rules": [{"rule_id": "R1", "evidence": [_citation("M06", 1, 1)], "reason": "Visual stage failed."}],
        "materials": [{"reference_id": "M06", "status": "unavailable", "rule_ids": ["R1"],
                       "reason": "Visual placeholder only.", "evidence": [_citation("M06", 1, 1)]}],
        "facts": [],
        "facts_reason": "No visual facts produced.",
    }
    _, _, review_errors = stage.validate_contract(_markdown(data), ["R1"], ["M06"], {"R1": "REVIEW"})
    assert not review_errors

    _, _, pass_errors = stage.validate_contract(_markdown(data), ["R1"], ["M06"], {"R1": "PASS"})
    assert any("material:M06: evidence is used by a rule/fact but disposition is not used" in err for err in pass_errors)


def test_ledger_lookup_operator_only_audits_when_ledger_and_matched_code_exist():
    from audit_operators import _op_excel_ledger_lookup

    pages_with_code = {12: [(100, "设备编号：DTS-SM-001 校准有效期：2026-12-31")]}
    pages_without_code = {12: [(100, "高温运行试验，未列出具体设备编号")]}
    ledger = {
        "reference_id": "M03",
        "kind": "ledger",
        "filename": "ledger.xlsx",
        "content": "[计量设备SM!A2:E2] A2=DTS-SM-999 | B2=烘箱 | C2=X1 | D2=2027-01-01 | E2=正常\n",
    }

    no_ledger = _op_excel_ledger_lookup(pages_with_code, [])
    assert no_ledger["matches"] == []
    assert "未提供设备台账" in no_ledger["summary"]

    no_code = _op_excel_ledger_lookup(pages_without_code, [ledger])
    assert no_code["matches"] == []
    assert "跳过台账比对" in no_code["summary"]

    unmatched = _op_excel_ledger_lookup(pages_with_code, [ledger])
    assert unmatched["matches"] == []
    assert "跳过台账比对" in unmatched["summary"]

    matched_ledger = dict(
        ledger,
        content="[计量设备SM!A2:E2] A2=DTS-SM-001 | B2=烘箱 | C2=X1 | D2=2027-06-30 | E2=正常\n",
    )
    matched = _op_excel_ledger_lookup(pages_with_code, [matched_ledger])
    assert len(matched["matches"]) == 1
    assert matched["matches"][0]["device_code"] == "DTS-SM-001"

