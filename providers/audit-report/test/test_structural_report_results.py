from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/audit-report/scripts'
sys.path.insert(0, str(SCRIPTS))
from run_document_audit import normalize_publishable_report, validate_markdown, _coverage_rows, _report_completeness_warnings

HEADER = '| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n'
ROW = '| R07 | 标准 | 版本核对 | B | 通过 | 第 2 页 |'


def normalize(report, ids=('R07',)):
    return normalize_publishable_report(report, list(ids), ruleset=SimpleNamespace(rules={}))


@pytest.mark.parametrize('heading', ['', '## Arbitrary results', '### 任意名称', '## 9. 检测规范核查'])
def test_titles_do_not_control_complete_results(heading):
    report = '# 审核报告\n**总评：通过**\n\n' + heading + '\n\n' + HEADER + ROW
    result = normalize(report)
    assert _coverage_rows(result, ['R07']) == {'R07': [ROW]}
    assert '模型未提供此规则结论' not in result
    assert _report_completeness_warnings(result, ['R07']) == []
    validate_markdown(result, ['R07'])


def test_reordered_columns_preserve_extra_fields_and_add_missing_rule():
    report = ('# 审核报告\n**总评：通过**\n'
              '| 备注 | 结果 | 规则号 | 等级 | 证据位置/说明 | 模块 | 检查项 |\n'
              '| --- | --- | --- | --- | --- | --- | --- |\n'
              '| 保留备注 | 通过 | R07 | B | 第 2 页，A\\|B | 标准 | 版本核对 |\n'
              '\n后续说明不得删除。')
    result = normalize(report, ['R07', 'R88'])
    assert '| 保留备注 | 通过 | R07 | B | 第 2 页，A\\|B | 标准 | 版本核对 |' in result
    assert '后续说明不得删除。' in result
    assert len(_coverage_rows(result, ['R88'])['R88']) == 1
    validate_markdown(result, ['R07', 'R88'])


def test_duplicate_across_full_tables_is_not_silently_selected():
    report = '# 审核报告\n**总评：通过**\n\n' + HEADER + ROW + '\n\n## 中间说明\n不得遗漏\n\n' + HEADER + ROW.replace('通过', '不通过')
    with pytest.raises(ValueError, match='R07'):
        validate_markdown(report, ['R07'])
    result = normalize(report)
    assert '中间说明\n不得遗漏' in result
    rows = _coverage_rows(result, ['R07'])['R07']
    assert len(rows) == 1
    assert '待复核' in rows[0] and '模型原始覆盖记录' in rows[0]
    validate_markdown(result, ['R07'])


def test_examples_and_project_tables_cannot_fill_main_report_missing_rules():
    report = ('# 审核报告\n**总评：通过**\n\n' + HEADER + ROW +
              '\n\n```markdown\n' + HEADER + ROW.replace('R07','R88') + '\n```\n\n'
              '# 附录：分项目审核原文\n| 规则号 | 结果 | 依据 |\n| --- | --- | --- |\n| R88 | 通过 | 附录项目 |\n')
    result = normalize(report, ['R07', 'R88'])
    rows = _coverage_rows(result, ['R88'])['R88']
    assert len(rows) == 1 and '待复核' in rows[0]
    assert '| R88 | 通过 | 附录项目 |' in result
    validate_markdown(result, ['R07','R88'])

def test_missing_main_table_is_created_before_project_appendix():
    report = ('# 审核报告\n**总评：待复核**\n\n# 附录：分项目审核原文\n' + HEADER + ROW)
    result = normalize(report)
    assert '待复核' in _coverage_rows(result, ['R07'])['R07'][0]
    assert result.index('模型未提供此规则结论') < result.index('# 附录：分项目审核原文')
    validate_markdown(result, ['R07'])


def test_authorized_rules_are_not_assumed_to_be_46_or_r_prefixed():
    report = '# 审核报告\n**总评：通过**\n' + HEADER + ROW.replace('R07','X9')
    result = normalize(report, ['X9'])
    assert _coverage_rows(result, ['X9'])['X9']
    assert '| R01 |' not in result and '| R46 |' not in result
    validate_markdown(result, ['X9'])


@pytest.mark.parametrize('row', [
    '| R07 | 标准 | 版本核对 | B | 通过 |',
    '| R07 | 标准 | 版本核对 | B | 通过 | 第2页 | 无表头的多余列 |',
])
def test_malformed_column_count_is_explicitly_pending(row):
    report = '# 审核报告\n**总评：通过**\n' + HEADER + row
    with pytest.raises(ValueError, match='R07'):
        validate_markdown(report, ['R07'])
    result = normalize(report)
    assert '待复核' in _coverage_rows(result,['R07'])['R07'][0]
    if '无表头的多余列' in row:
        assert '无表头的多余列' in result
    validate_markdown(result, ['R07'])
