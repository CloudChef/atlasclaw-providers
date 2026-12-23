"""Export user-assembled reports into the authorized workspace."""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

INLINE_LIMIT = 24 * 1024
from _report_common import dumps, safe_cell, output_path, markdown_table, unique_path


def validate(report):
    if not isinstance(report, dict):
        raise ValueError('report must be an object')
    if len(dumps(report).encode('utf-8')) > 16*1024*1024:
        raise ValueError('Report exceeds 16 MiB')
    sheets = report.get('sheets')
    if not isinstance(sheets, list) or not 1 <= len(sheets) <= 10:
        raise ValueError('Expected 1..10 sheets')
    names = set()
    for sheet in sheets:
        name = sheet.get('name', '')
        if not isinstance(name,str) or not name or len(name)>31 or any(c in name for c in '[]:*?/\\') or name.lower() in names:
            raise ValueError('Invalid or duplicate sheet name')
        names.add(name.lower())
        columns, rows = sheet.get('columns'), sheet.get('rows')
        if not isinstance(columns,list) or not 1 <= len(columns) <= 50 or not all(isinstance(c,str) for c in columns) or len(set(columns)) != len(columns):
            raise ValueError('Expected 1..50 unique string columns')
        if not isinstance(rows,list) or len(rows)>10000:
            raise ValueError('Maximum 10000 rows per sheet')
        for row in rows:
            if not isinstance(row,(dict,list)) or (isinstance(row,list) and len(row)!=len(columns)) or (isinstance(row,dict) and set(row)-set(columns)):
                raise ValueError('Row must match declared columns')
    def check(value):
        if isinstance(value,str) and (len(value)>4000 or any(ord(c)<32 and c not in '\t\r\n' for c in value)):
            raise ValueError('Cell exceeds 4000 characters or contains control characters')
        if isinstance(value,dict):
            for k,v in value.items():
                check(k)
                check(v)
        elif isinstance(value,list):
            for v in value:
                check(v)
        elif value is not None and not isinstance(value,(str,int,float,bool)):
            raise ValueError('Unsupported cell value')
    check(report)
    return sheets


def cell_value(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and (len(value) > 4000 or any(ord(c) < 32 and c not in "\t\r\n" for c in value)):
        raise ValueError("Cell exceeds 4000 characters or contains control characters")
    return safe_cell(value)


def sheet_rows(sheet):
    return [[cell_value(row.get(c)) for c in sheet['columns']] if isinstance(row,dict) else [cell_value(v) for v in row] for row in sheet['rows']]


def information_rows(metadata, metrics):
    labels = dict(timeRange='统计范围', startTime='开始时间', endTime='结束时间',
                  timezone='时区', currency='币种', count='总计', total='总计',
                  critical='紧急扩容', warning='建议扩容', normal='正常', unknown='未知',
                  resourceCount='资源数', alertCount='告警数', recommendationCount='建议数',
                  monthlyCost='月成本', monthlySaving='月节省', knownTotalAmount='已知总费用',
                  unknownAmountCount='金额未知记录数', unattributedCost='未归属费用',
                  unattributedRecords='未归属记录数')
    def readable(value):
        if isinstance(value, dict):
            return '；'.join(f'{labels.get(k, k)}: {readable(v)}' for k, v in value.items())
        if isinstance(value, list):
            return '、'.join(readable(v) for v in value)
        return '未知' if value is None else str(value)
    rows = []
    scopes = dict(current='当前实时快照', last_month='上月', this_month='本月',
                  last_7_days='最近7天', last_30_days='最近30天', custom='指定日期范围')
    for key in ('timeRange', 'startTime', 'endTime', 'timezone', 'currency'):
        value = metadata.get(key)
        if value is not None:
            if key == 'timeRange':
                value = scopes.get(value, value)
            elif key in ('startTime', 'endTime') and isinstance(value, (int, float)):
                from datetime import datetime, timezone
                value = datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()
            rows.append([labels[key], readable(value)])
    if 'complete' in metadata or 'truncated' in metadata:
        if metadata.get('complete') is False or metadata.get('truncated'):
            reason = metadata.get('truncationReason') or '未提供原因'
            reason = {'time_budget_exceeded': '拉取超时', 'Page safety limit reached': '达到分页安全上限',
                      'output_budget_exceeded': '输出达到大小上限', 'Empty page before declared total': '分页返回空数据',
                      'Response shorter than declared total': '返回数据不足'}.get(reason, reason)
            value = f'部分结果（已截断：{reason}）'
        else:
            count = metadata.get('totalRecords')
            if count is None:
                count = metadata.get('fetchedRecords')
            value = f'完整（共 {count} 条）' if count is not None else '完整'
        rows.append(['数据完整性', value])
    if metrics:
        rows.append(['核心指标', readable(metrics)])
    return rows


def export(report, format='xlsx', output_filename=None, output_dir=None):
    sheets = validate(report)
    if format not in ('xlsx','csv','md'):
        raise ValueError('Unsupported format')
    if format == 'csv' and len(sheets)!=1:
        raise ValueError('CSV supports one sheet only; use xlsx for multiple sheets')
    target = output_path(output_dir or os.environ.get('ATLASCLAW_WORK_DIR'), output_filename, format)
    target, stream = unique_path(target)
    try:
        with stream:
            if format == 'xlsx':
                from openpyxl import Workbook
                from openpyxl.styles import Font, PatternFill
                from openpyxl.utils import get_column_letter
                book = Workbook()
                book.remove(book.active)
                for sheet in sheets:
                    ws = book.create_sheet(sheet['name'])
                    for key, label in (('title', '报表标题'), ('subtitle', '说明'), ('filters_summary', '筛选条件')):
                        value = report.get(key)
                        if isinstance(value, str) and value:
                            ws.append([label, cell_value(value)])
                    for label, value in information_rows(report.get('metadata') or {}, sheet.get('summary_metrics')):
                        ws.append([label, cell_value(value)])
                        if label == '数据完整性' and value.startswith('部分结果'):
                            ws.cell(ws.max_row, 2).font = Font(bold=True, color='C00000')
                    ws.append([safe_cell(c) for c in sheet['columns']])
                    header = ws.max_row
                    for cell in ws[header]:
                        cell.font = Font(bold=True, color='FFFFFF')
                        cell.fill = PatternFill('solid', fgColor='24476B')
                    for row in sheet_rows(sheet):
                        ws.append(row)
                    ws.freeze_panes = f'A{header+1}'
                    ws.auto_filter.ref = f'A{header}:{get_column_letter(len(sheet["columns"]))}{ws.max_row}'
                    for column in ws.columns:
                        ws.column_dimensions[column[0].column_letter].width = min(60,max(12,max(len(str(c.value or '')) for c in column)+2))
                        for cell in column:
                            if isinstance(cell.value,(int,float)) and not isinstance(cell.value,bool):
                                cell.number_format = '#,##0.00' if isinstance(cell.value,float) else '#,##0'
                book.save(stream)
            else:
                import io
                text = io.StringIO(newline='')
                if format == 'csv':
                    writer = csv.writer(text)
                    writer.writerow([safe_cell(c) for c in sheets[0]['columns']])
                    writer.writerows(sheet_rows(sheets[0]))
                else:
                    text.write('# '+str(report.get('title','Report'))+'\n\n')
                    for key in ('subtitle','filters_summary','metadata'):
                        if report.get(key) is not None:
                            text.write(key+': '+dumps(report[key])+'\n\n')
                    for sheet in sheets:
                        text.write('## '+sheet['name']+'\n\n'+dumps(sheet.get('summary_metrics',{}))+'\n\n')
                        text.write(markdown_table(sheet['columns'],sheet_rows(sheet))+'\n\n')
                stream.write(text.getvalue().encode('utf-8-sig' if format=='csv' else 'utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        if not target.is_file() or target.stat().st_size == 0:
            raise ValueError('Report was not written')
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return target


def main(argv=None):
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--report')
    source.add_argument('--report-file')
    parser.add_argument('--format', choices=('xlsx','csv','md'), default='xlsx')
    parser.add_argument('--output-filename')
    parser.add_argument('--output-dir')
    args = parser.parse_args(argv)
    try:
        if args.report is not None:
            if len(args.report.encode('utf-8')) > INLINE_LIMIT:
                raise ValueError('Inline --report exceeds 24 KiB; use --report-file for larger reports')
            payload = args.report
        else:
            with Path(args.report_file).open('rb') as stream:
                raw = stream.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError('Report exceeds 16 MiB')
            payload = raw.decode('utf-8-sig')
        report = json.loads(payload)
        path = export(report, args.format, args.output_filename, args.output_dir)
        formats = {'xlsx': 'Excel', 'csv': 'CSV', 'md': 'Markdown'}
        title = str(report.get('title') or '报表').replace('\n', ' ').replace('\r', '')
        count = sum(len(sheet['rows']) for sheet in report['sheets'])
        print(f"### 报表文件已生成\n\n- **报表标题**：{title}\n- **包含内容**：{len(report['sheets'])} 个工作表，共 {count} 条记录（格式：{formats[args.format]}）\n- **点击下载**：[{path.name}](workspace://{path.name})")
        print('##ARTIFACT_META_START##\n'+dumps({'download_path':path.name})+'\n##ARTIFACT_META_END##',file=sys.stderr)
        return 0
    except (ValueError,OSError,ImportError) as exc:
        print(str(exc),file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
