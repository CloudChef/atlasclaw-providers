# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_workflow  # noqa: E402

_ORIGINAL_CANDIDATE = "\u539f\u5019\u9009\u7f16\u53f7"
_FINAL_ID = "\u6700\u7ec8\u95ee\u9898\u7f16\u53f7"
_DECISION = "\u590d\u6838\u7ed3\u679c"
_GRADE = "\u6700\u7ec8\u7b49\u7ea7"
_REASON = "\u7406\u7531/\u4f9d\u636e"
_ISSUE_ID = "\u95ee\u9898\u7f16\u53f7"
_RULE_ID = "\u89c4\u5219\u53f7"
_SUMMARY = "\u95ee\u9898\u6458\u8981"
_ESTABLISHED = "\u6210\u7acb"
_WITHDRAWN = "\u64a4\u56de"


def _check(markdown: str, monkeypatch: pytest.MonkeyPatch,
           project_ids: set[str] | None = None) -> str:
    monkeypatch.setattr(
        "run_document_audit.normalize_publishable_report",
        lambda value, **_kwargs: value,
        raising=False,
    )
    return audit_workflow._check_global(
        markdown, [], project_finding_ids=project_ids if project_ids is not None else {"F-001-001"}
    )


def _tables(candidate_decision: str = _ESTABLISHED, candidate_grade: str = "A",
            summary_decision: str = _ESTABLISHED, summary_grade: str = "A") -> str:
    return (
        "# Summary\n\n"
        "### F-001-001 [A] Finding detail\nEvidence.\n\n"
        "**Candidate dispositions**\n\n"
        f"| {_ORIGINAL_CANDIDATE} | {_FINAL_ID} | {_DECISION} | {_GRADE} | {_REASON} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-001-001 | F-001-001 | {candidate_decision} | {candidate_grade} | direct evidence |\n\n"
        "**Issue summary**\n\n"
        f"| {_ISSUE_ID} | {_RULE_ID} | {_DECISION} | {_GRADE} | {_SUMMARY} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-001-001 | R43 | {summary_decision} | {summary_grade} | Same finding |\n"
    )


def test_consistent_references_to_same_finding_across_purpose_tables_are_allowed(monkeypatch):
    result = _check(_tables(), monkeypatch)

    assert "F-001-001 | F-001-001 |" in result
    assert "F-001-001 | R43 |" in result


def test_duplicate_finding_rows_inside_one_candidate_table_still_fail(monkeypatch):
    markdown = _tables().replace(
        "| F-001-001 | F-001-001 | " + _ESTABLISHED + " | A | direct evidence |\n\n**Issue summary**",
        "| F-001-001 | F-001-001 | " + _ESTABLISHED + " | A | direct evidence |\n"
        "| F-001-001 | F-001-001 | " + _ESTABLISHED + " | A | duplicate row |\n\n**Issue summary**",
    )

    with pytest.raises(ValueError, match="Duplicate final disposition: F-001-001"):
        _check(markdown, monkeypatch)


@pytest.mark.parametrize(
    ("decision", "grade", "message"),
    [
        (_WITHDRAWN, "A", "Conflicting final dispositions across tables"),
        (_ESTABLISHED, "B", "Conflicting final grades across tables"),
    ],
)
def test_conflicting_decision_or_grade_across_tables_fails(monkeypatch, decision, grade, message):
    markdown = _tables(summary_decision=decision, summary_grade=grade)

    with pytest.raises(ValueError, match=message + ": F-001-001"):
        _check(markdown, monkeypatch)


def test_global_finding_disposition_only_in_issue_summary_remains_valid(monkeypatch):
    markdown = (
        "# Summary\n\n"
        "### F-001-001 [A] Project finding\nEvidence.\n\n"
        "### F-000-001 [B] New global finding\nEvidence.\n\n"
        "**Candidate dispositions**\n\n"
        f"| {_ORIGINAL_CANDIDATE} | {_FINAL_ID} | {_DECISION} | {_GRADE} | {_REASON} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-001-001 | F-001-001 | {_ESTABLISHED} | A | project finding |\n\n"
        "**Issue summary**\n\n"
        f"| {_ISSUE_ID} | {_RULE_ID} | {_DECISION} | {_GRADE} | {_SUMMARY} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-000-001 | R43 | {_ESTABLISHED} | B | global finding |\n"
    )
    result = _check(markdown, monkeypatch)

    assert "F-000-001 | R43 |" in result


def _many_to_one_table(second_decision: str = _ESTABLISHED, second_grade: str = "A") -> str:
    return (
        "# Summary\n\n"
        "### F-000-001 [A] Merged finding\nEvidence.\n\n"
        "**Candidate dispositions**\n\n"
        f"| {_ORIGINAL_CANDIDATE} | {_FINAL_ID} | {_DECISION} | {_GRADE} | {_REASON} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-001-001 | F-000-001 | {_ESTABLISHED} | A | source one |\n"
        f"| F-002-001 | F-000-001 | {second_decision} | {second_grade} | source two |\n\n"
        "**Issue summary**\n\n"
        f"| {_ISSUE_ID} | {_RULE_ID} | {_DECISION} | {_GRADE} | {_SUMMARY} |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-000-001 | R43 | {_ESTABLISHED} | A | merged finding |\n"
    )


def test_distinct_project_candidates_may_merge_to_one_consistent_final_finding(monkeypatch):
    result = _check(_many_to_one_table(), monkeypatch, {"F-001-001", "F-002-001"})

    assert "F-001-001 | F-000-001 |" in result
    assert "F-002-001 | F-000-001 |" in result
    assert "F-000-001 | R43 |" in result


def test_duplicate_original_candidate_in_mapping_table_still_fails(monkeypatch):
    markdown = _many_to_one_table().replace(
        "| F-002-001 | F-000-001 | " + _ESTABLISHED + " | A | source two |",
        "| F-001-001 | F-000-001 | " + _ESTABLISHED + " | A | duplicate source |",
    )

    with pytest.raises(ValueError, match="Duplicate final disposition: F-001-001"):
        _check(markdown, monkeypatch, {"F-001-001", "F-002-001"})


def test_conflicting_original_candidate_mapping_across_tables_fails(monkeypatch):
    markdown = (
        "# Summary\n\n"
        "### F-001-001 [A] Source finding\nEvidence.\n\n"
        "### F-000-001 [A] Final finding one\nEvidence.\n\n"
        "### F-000-002 [A] Final finding two\nEvidence.\n\n"
        "**Candidate mapping one**\n\n"
        f"| {_ORIGINAL_CANDIDATE} | {_FINAL_ID} | {_DECISION} | {_GRADE} |\n"
        "| --- | --- | --- | --- |\n"
        f"| F-001-001 | F-000-001 | {_ESTABLISHED} | A |\n\n"
        "**Candidate mapping two**\n\n"
        f"| {_ORIGINAL_CANDIDATE} | {_FINAL_ID} | {_DECISION} | {_GRADE} |\n"
        "| --- | --- | --- | --- |\n"
        f"| F-001-001 | F-000-002 | {_ESTABLISHED} | A |\n"
    )

    with pytest.raises(ValueError, match="Conflicting candidate mappings: F-001-001"):
        _check(markdown, monkeypatch)


@pytest.mark.parametrize(
    ("decision", "grade", "message"),
    [
        (_WITHDRAWN, "A", "Conflicting final dispositions for merged candidates"),
        (_ESTABLISHED, "B", "Conflicting final grades for merged candidates"),
    ],
)
def test_inconsistent_decisions_or_grades_for_merged_candidates_fail(
    monkeypatch, decision, grade, message,
):
    with pytest.raises(ValueError, match=message + ": F-000-001"):
        _check(_many_to_one_table(decision, grade), monkeypatch, {"F-001-001", "F-002-001"})
