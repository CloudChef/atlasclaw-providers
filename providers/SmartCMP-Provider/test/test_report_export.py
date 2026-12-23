import sys
import json
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/report/scripts'))
import export_report as e

@pytest.fixture
def report():
    return dict(title='Report',metadata={'complete':True},sheets=[dict(name='Data',columns=['name','amount'],rows=[['=SUM(A1)',2.5],['+cmd',1],['-1+1',2],['@SUM',3],['\tbad',4],['\rbad',5]],summary_metrics={'count':6})])


def test_xlsx(tmp_path,report):
    from openpyxl import load_workbook
    report['sheets'].append(dict(name='Second',columns=['a'],rows=[['中文']]))
    p=e.export(report,output_dir=str(tmp_path))
    book=load_workbook(p)
    assert book.sheetnames==['Data','Second']
    ws=book['Data']
    assert ws.freeze_panes=='A5' and ws['A4'].font.bold
    assert ws.auto_filter.ref=='A4:B10'
    assert ws['A5'].value=="'=SUM(A1)" and ws['A5'].data_type=='s'
    assert ws['B5'].number_format=='#,##0.00'
    assert ws['A1'].value == '报表标题'
    assert 'metadata' not in str(list(ws.values))
    assert 'summary_metrics' not in str(list(ws.values))


def test_csv(tmp_path,report):
    p=e.export(report,'csv',output_dir=str(tmp_path))
    assert p.read_bytes().startswith(b'\xef\xbb\xbf')
    text=p.read_text(encoding='utf-8-sig')
    for value in ['=SUM(A1)','+cmd','-1+1','@SUM','\tbad','\rbad']:
        assert "'"+value in text or value=='\rbad'
    report['sheets'].append(dict(name='Other',columns=['a'],rows=[]))
    with pytest.raises(ValueError,match='xlsx'): e.export(report,'csv',output_dir=str(tmp_path))


def test_md_unique(tmp_path,report):
    a=e.export(report,'md','report',str(tmp_path))
    b=e.export(report,'md','report',str(tmp_path))
    assert a!=b and '# Report' in a.read_text(encoding='utf-8')
    assert a.name == 'report.md' and b.name == 'report_2.md'
    assert e.export(report, 'md', 'report', str(tmp_path)).name == 'report_3.md'


def test_missing_dir(monkeypatch,report):
    monkeypatch.delenv('ATLASCLAW_WORK_DIR',raising=False)
    with pytest.raises(ValueError,match='ATLASCLAW_WORK_DIR'): e.export(report)

@pytest.mark.parametrize('name',['../bad','a/b','a\\b','C:bad'])
def test_traversal(tmp_path,report,name):
    with pytest.raises(ValueError): e.export(report,'md',name,str(tmp_path))


def test_symlink(tmp_path,report):
    link=tmp_path/'link'
    try: link.symlink_to(tmp_path,target_is_directory=True)
    except OSError: pytest.skip('Host cannot create symlinks')
    with pytest.raises(ValueError,match='links'): e.export(report,'md',output_dir=str(link))


def test_protocol(tmp_path,report,capsys):
    assert e.main(['--report',json.dumps(report),'--format','md','--output-dir',str(tmp_path)])==0
    out=capsys.readouterr()
    assert 'workspace://report.md' in out.out
    assert '### 报表文件已生成\n\n' in out.out
    assert '1 个工作表，共 6 条记录' in out.out
    assert out.err.splitlines()==['##ARTIFACT_META_START##','{"download_path": "report.md"}','##ARTIFACT_META_END##']

@pytest.mark.parametrize('change',[lambda r:r.update(sheets=[]),lambda r:r['sheets'][0].update(rows=[['x'*4001,0]]),lambda r:r['sheets'][0].update(rows=[['x',0]]*10001),lambda r:r['sheets'][0].update(columns=['a']*51)])
def test_limits(report,change):
    change(report)
    with pytest.raises(ValueError): e.validate(report)

@pytest.mark.parametrize('format', ['xlsx', 'csv'])
def test_formula_cells_roundtrip(tmp_path, format):
    import csv
    values = ['=SUM(A1)', '+cmd', '-1+1', '@SUM', '\tcmd']
    payload = {'sheets': [{'name': 'Data', 'columns': ['value'], 'rows': [[v] for v in values]}]}
    path = e.export(payload, format, output_dir=str(tmp_path))
    if format == 'xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path)
        try:
            cells = list(book.active.iter_rows(min_row=2))
            actual = [row[0].value for row in cells]
            assert all(row[0].data_type == 's' for row in cells)
        finally:
            book.close()
    else:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            actual = [row[0] for row in list(csv.reader(stream))[1:]]
    assert actual == ["'" + value for value in values]


def test_file_symlink_rejected(tmp_path, report):
    outside = tmp_path / 'original.md'
    outside.write_text('original', encoding='utf-8')
    link = tmp_path / 'report.md'
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip('Host cannot create symlinks')
    with pytest.raises(ValueError, match='links'):
        e.export(report, 'md', 'report', str(tmp_path))
    assert outside.read_text(encoding='utf-8') == 'original'


def test_markdown_content(tmp_path):
    payload = {'title': 'Title', 'sheets': [
        {'name': 'First', 'columns': ['a'], 'rows': [['x|y\nz']]},
        {'name': 'Second', 'columns': ['b'], 'rows': [['中文']]}]}
    path = e.export(payload, 'md', output_dir=str(tmp_path))
    text = path.read_text(encoding='utf-8')
    assert '## First' in text and '## Second' in text
    assert 'x\\|y<br>z' in text and '中文' in text


@pytest.mark.parametrize('format', ['xlsx', 'csv', 'md'])
def test_nested_cells(tmp_path, format):
    values = [{'name': '=formula', 'nested': [1, 2]}, ['中文', {'x': 1}]]
    payload = {'sheets': [{'name': 'Data', 'columns': ['a', 'b'], 'rows': [values, dict(zip(['a', 'b'], values))]}]}
    path = e.export(payload, format, output_dir=str(tmp_path))
    expected = [json.dumps(v, ensure_ascii=False, separators=(',', ':')) for v in values]
    if format == 'xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path)
        assert list(book.active.values)[1:] == [tuple(expected), tuple(expected)]
        book.close()
    elif format == 'csv':
        import csv
        with path.open(encoding='utf-8-sig', newline='') as stream:
            assert list(csv.reader(stream))[1:] == [expected, expected]
    else:
        text = path.read_text(encoding='utf-8')
        assert all(value in text for value in expected)


def test_nested_cell_length(tmp_path):
    payload = {'sheets': [{'name': 'Data', 'columns': ['a'], 'rows': [[['x' * 2000] * 2]]}]}
    with pytest.raises(ValueError, match='4000'):
        e.export(payload, output_dir=str(tmp_path))


def test_inline_limit_and_file(tmp_path, capsys):
    payload = {'sheets': [{'name': 'Data', 'columns': ['a'], 'rows': [['中文' * 500]] * 20}]}
    raw = json.dumps(payload, ensure_ascii=False)
    assert len(raw.encode('utf-8')) > e.INLINE_LIMIT
    assert e.main(['--report', raw]) == 1
    assert '--report-file' in capsys.readouterr().err
    source = tmp_path / 'input.json'
    source.write_text(raw, encoding='utf-8')
    assert e.main(['--report-file', str(source), '--format', 'md', '--output-dir', str(tmp_path)]) == 0


@pytest.mark.parametrize('partial', [False, True])
def test_readable_metadata(tmp_path, report, partial):
    from openpyxl import load_workbook
    report['metadata'] = dict(timeRange='last_month', timezone='Asia/Shanghai', currency='¥',
                              complete=not partial, truncated=partial, totalRecords=25,
                              truncationReason='time_budget_exceeded')
    report['sheets'][0]['summary_metrics'] = dict(total=25, critical=1, normal=3)
    book = load_workbook(e.export(report, output_dir=str(tmp_path)))
    try:
        text = str(list(book.active.values))
        assert '统计范围' in text and '上月' in text and '时区' in text and '币种' in text
        assert ('部分结果（已截断：拉取超时）' if partial else '完整（共 25 条）') in text
        assert '核心指标' in text and '总计: 25；紧急扩容: 1；正常: 3' in text
        assert all(key not in text for key in ('complete', 'truncated', 'timeRange', 'critical', '{'))
    finally:
        book.close()
