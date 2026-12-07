# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from rule_tables import find_rule_tables  # noqa: E402


def test_rule_table_discovery_uses_full_schema_without_heading_or_fixed_rule_count():
    report = (
        "## 结果概览\n"
        "| Result | Severity | Check item | Module | Evidence | Rule ID |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| Pass | B | First | Accounts | p.1 | X9 |\n"
        "| N/A | C | Second | Identity | no scope | Z104 |\n"
    )

    tables = find_rule_tables(report, {"X9", "Z104"}, full_report=True)

    assert len(tables) == 1
    assert tables[0].columns == {
        "rule_id": 5, "result": 0, "basis": 4, "module": 3, "item": 2, "severity": 1,
    }
    assert [row.cells[tables[0].columns["rule_id"]] for row in tables[0].rows] == ["X9", "Z104"]
    assert report[tables[0].start:tables[0].end].startswith("| Result")


def test_full_schema_discovery_ignores_fenced_quoted_and_three_column_tables():
    report = (
        "| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n| R7 | 通过 | project |\n\n"
        "> | # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "> | --- | --- | --- | --- | --- | --- |\n"
        "> | R7 | 不通过 | quoted |\n\n"
        "```markdown\n| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R7 | 不通过 | sample |\n```\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R7 | 资料 | A | B | 通过 | page 1 |\n"
    )

    tables = find_rule_tables(report, {"R7"}, full_report=True)

    assert len(tables) == 1
    assert len(tables[0].rows) == 1
    assert tables[0].rows[0].cells[0] == "R7"


def test_full_schema_stops_at_owned_appendix_and_returns_multiple_main_tables():
    report = (
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R7 | M | A | B | 通过 | p1 |\n\n"
        "| 规则号 | 模块 | 检查内容 | 级别 | 复核结果 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R7 | M | A | B | 不通过 | p2 |\n\n"
        "# 附录：分项目审核原文\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R7 | M | A | B | 待复核 | appendix |\n"
    )

    tables = find_rule_tables(report, {"R7"}, full_report=True)

    assert len(tables) == 2
    assert tables[0].rows[0].cells[4] == "通过"
    assert tables[1].rows[0].cells[4] == "不通过"


def test_short_rows_are_retained_and_smaller_fence_closer_does_not_end_fence():
    report = (
        "| # | Module | Check item | Severity | Result | Evidence |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R77 | M | A |\n"
        "```markdown\n"
        "| # | Module | Check item | Severity | Result | Evidence |\n"
        "| --- | --- | --- | --- | --- | --- |\n| R77 | M | A | B | Pass | example |\n"
        "``\n"
    )

    tables = find_rule_tables(report, {"R77"}, full_report=True)

    assert len(tables) == 1
    assert [row.cells for row in tables[0].rows] == [("R77", "M", "A")]
