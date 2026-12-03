from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

from audit_delivery import FINDING_RE  # noqa: E402
from audit_workflow import FINDING  # noqa: E402
from finding_ids import normalize_published_finding_ids  # noqa: E402


def test_published_ids_use_final_table_rule_and_rewrite_references() -> None:
    markdown = (
        "| 问题编号 | 规则号 |\n| --- | --- |\n| F-001-001 | R02 |\n"
        "\n### F-001-001 [B] Example（R01）\n"
        "- **规则号**：R01\n- **关联问题**：见 F-001-002\n"
        "\n### F-001-002 [C] Next（R02）\n- **规则号**：R02\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert not warnings
    assert "| F-R02-0001 | R02 |" in result
    assert "### F-R02-0001 [B]" in result
    assert "见 F-R02-0002" in result
    assert "### F-R02-0002 [C]" in result
    assert FINDING.search("### F-R02-0001 [B] Example")
    assert FINDING_RE.search("### F-R02-0001 [B] Example")


def test_missing_rule_keeps_original_id_and_reports_warning() -> None:
    markdown = "### F-001-001 [B] Example\nDetails.\n"
    result, warnings = normalize_published_finding_ids(markdown)
    assert result == markdown
    assert warnings == ["finding_id_rule_unassigned:F-001-001"]


def test_rule_fields_and_titles_accept_backticks_and_extended_rule_numbers() -> None:
    markdown = "### F-001-001 [B] Example（`R123`）\n- **规则号**：`R123`\n"
    result, warnings = normalize_published_finding_ids(markdown)
    assert result.startswith("### F-R123-0001 [B]")
    assert not warnings


def test_published_ids_are_stable_when_rendered_again() -> None:
    markdown = "### F-001-001 [B] Example（R01）\nDetails.\n"
    once, warnings = normalize_published_finding_ids(markdown)
    twice, second_warnings = normalize_published_finding_ids(once)
    assert once == twice == "### F-R01-0001 [B] Example（R01）\nDetails.\n"
    assert not warnings and not second_warnings


def test_main_table_order_reserves_existing_ids_and_rewrites_evidence_suffixes() -> None:
    markdown = (
        "| 问题编号 | 规则号 |\n| --- | --- |\n| F-001-002 | R01 |\n| F-R01-0001 | R01 |\n"
        "\n### F-001-001 [B] Earlier（R01）\n- **规则号**：`R01`\n"
        "![evidence](evidence/F-001-001-p19.png)\n"
        "\n### F-R01-0001 [B] Existing（R01）\n- **规则号**：`R01`\n"
        "\n### F-001-002 [B] Later（R01）\n- **规则号**：`R01`\n"
        "\n### F-001-001 [B] Appendix duplicate（R01）\n- **规则号**：`R01`\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert not warnings
    assert result.count("F-R01-0001") == 2
    assert "F-R01-0002" in result
    assert "F-R01-0003" in result
    assert "evidence/F-R01-0003-p19.png" in result
    twice, second_warnings = normalize_published_finding_ids(result)
    assert twice == result
    assert not second_warnings


def test_ambiguous_main_table_rule_is_reported_without_guessing() -> None:
    markdown = (
        "| 问题编号 | 规则号 |\n| --- | --- |\n| F-001-001 | R01 |\n| F-001-001 | R02 |\n"
        "\n### F-001-001 [B] Example（R01）\n- **规则号**：`R01`\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert result == markdown
    assert warnings == ["finding_id_rule_conflict:F-001-001"]


def test_multiple_final_rules_cannot_fall_back_to_a_single_draft_rule() -> None:
    markdown = (
        "| 问题编号 | 规则号 |\n| --- | --- |\n| F-001-001 | R01 / R02 |\n"
        "\n### F-001-001 [B] Example（R01）\n- **规则号**：`R01`\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert result == markdown
    assert warnings == ["finding_id_rule_conflict:F-001-001"]


def test_explicit_candidate_mapping_links_project_detail_to_final_id() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n| F-001-001 | F-000-001 |\n"
        "\n### F-000-001 [A] Final（R56）\n- **规则号**：R56\n"
        "\n### F-001-001 [A] Project（R56）\n- **规则号**：R56\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert not warnings
    assert "### F-R56-0001 [A] Final" in result
    assert "### F-R56-0001 [A] Project" in result
    twice, second_warnings = normalize_published_finding_ids(result)
    assert twice == result
    assert not second_warnings


def test_unmapped_and_conflicting_candidate_mappings_do_not_merge() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n"
        "| F-001-001 | F-000-001 |\n| F-001-001 | F-000-002 |\n"
        "\n### F-000-001 [A] Final one（R56）\n- **规则号**：R56\n"
        "\n### F-001-001 [A] Project（R56）\n- **规则号**：R56\n"
        "\n### F-000-003 [A] Unmapped（R56）\n- **规则号**：R56\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert warnings == ["finding_id_mapping_conflict:F-001-001"]
    assert "F-R56-0001" in result and "F-R56-0002" in result


@pytest.mark.parametrize("mapping_rows", [
    "| F-001-001 | F-000-999 |",
    "| F-001-001 | F-000-001 |",  # cross-rule target is rejected below
])
def test_invalid_explicit_mapping_never_merges_unknown_or_cross_rule_target(mapping_rows: str) -> None:
    target_rule = "R71" if "999" not in mapping_rows else "R56"
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n" + mapping_rows + "\n"
        f"\n### F-001-001 [A] Source（R56）\n- **规则号**：R56\n"
        f"\n### F-000-001 [A] Target（{target_rule}）\n- **规则号**：{target_rule}\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert "finding_id_mapping_invalid:F-001-001" in warnings
    assert "F-R56-0001" in result
    assert ("F-R56-0002" if target_rule == "R56" else "F-R71-0001") in result


def test_explicit_mapping_cycles_are_rejected() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n"
        "| F-001-001 | F-000-001 |\n| F-000-001 | F-001-001 |\n"
        "\n### F-001-001 [A] Source（R56）\n- **规则号**：R56\n"
        "\n### F-000-001 [A] Target（R56）\n- **规则号**：R56\n"
    )
    _result, warnings = normalize_published_finding_ids(markdown)
    assert "finding_id_mapping_invalid:F-001-001" in warnings
    assert "finding_id_mapping_invalid:F-000-001" in warnings


def test_explicit_mapping_chain_resolves_to_authoritative_final_table_id() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 | 规则号 |\n| --- | --- | --- |\n"
        "| F-001-001 | F-002-001 | R56 |\n| F-002-001 | F-000-001 | R56 |\n"
        "\n| 问题编号 | 规则号 |\n| --- | --- |\n| F-000-001 | R56 |\n"
        "\n### F-001-001 [A] Source（R56）\n- **规则号**：R56\n"
        "\n### F-002-001 [A] Intermediate（R56）\n- **规则号**：R56\n"
        "\n### F-000-001 [A] Final（R56）\n- **规则号**：R56\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert not warnings
    assert result.count("F-R56-0001") == 8


def test_mapping_rejects_authoritative_final_table_rule_conflict() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n| F-001-001 | F-000-001 |\n"
        "\n| 问题编号 | 规则号 |\n| --- | --- |\n| F-000-001 | R02 |\n"
        "\n### F-001-001 [A] Source（R01）\n- **规则号**：R01\n"
        "\n### F-000-001 [A] Final（R02）\n- **规则号**：R02\n"
    )
    result, warnings = normalize_published_finding_ids(markdown)
    assert "finding_id_mapping_invalid:F-001-001" in warnings
    assert "F-R01-0001" in result and "F-R02-0001" in result


def test_mapping_rejects_conflicted_intermediate_chain_node() -> None:
    markdown = (
        "| 原候选编号 | 最终问题编号 |\n| --- | --- |\n"
        "| F-001-001 | F-002-001 |\n| F-002-001 | F-000-001 |\n| F-002-001 | F-000-002 |\n"
        "\n### F-001-001 [A] Source（R56）\n- **规则号**：R56\n"
        "\n### F-002-001 [A] Intermediate（R56）\n- **规则号**：R56\n"
        "\n### F-000-001 [A] Final one（R56）\n- **规则号**：R56\n"
        "\n### F-000-002 [A] Final two（R56）\n- **规则号**：R56\n"
    )
    _result, warnings = normalize_published_finding_ids(markdown)
    assert "finding_id_mapping_conflict:F-002-001" in warnings
    assert "finding_id_mapping_invalid:F-001-001" in warnings
