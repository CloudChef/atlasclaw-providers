"""Shared report boundaries, exact amounts and calendar periods."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def money(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def dumps(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def period(kind='last_month', start_date=None, end_date=None, now=None):
    requested = os.environ.get('ATLASCLAW_TIMEZONE', '')
    try:
        tz = ZoneInfo(requested)
        fallback = False
    except (ValueError, ZoneInfoNotFoundError):
        tz = timezone.utc
        fallback = True
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if kind == 'last_month':
        end = today.replace(day=1)
        start = (end - timedelta(days=1)).replace(day=1)
    elif kind == 'this_month':
        start, end = today.replace(day=1), now
    elif kind in ('last_7_days', 'last_30_days'):
        start, end = now - timedelta(days=7 if kind == 'last_7_days' else 30), now
    elif kind == 'custom':
        if not all(isinstance(v, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', v) for v in (start_date, end_date)):
            raise ValueError('custom requires YYYY-MM-DD start_date and end_date')
        start = datetime.strptime(start_date, '%Y-%m-%d').replace(tzinfo=tz)
        end = datetime.strptime(end_date, '%Y-%m-%d').replace(tzinfo=tz) + timedelta(days=1)
        if start >= end:
            raise ValueError('start_date must not follow end_date')
    else:
        raise ValueError('unsupported time_range')
    return {'startTime': int(start.timestamp()*1000), 'endTime': int(end.timestamp()*1000)-1,
            'timezone': str(tz), 'timezoneFallback': fallback, 'timeRange': kind}


def safe_cell(value):
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + value
    return value


def output_path(directory, filename, extension):
    if not directory:
        raise ValueError('ATLASCLAW_WORK_DIR is required (CLI: --output-dir)')
    root = Path(directory).absolute()
    if any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in (root, *root.parents)):
        raise ValueError('Symbolic links are forbidden')
    if not root.is_dir():
        raise ValueError('Output directory must exist')
    name = filename or 'report'
    if '/' in name or '\\' in name or '..' in name or ':' in name:
        raise ValueError('Unsafe output filename')
    name = re.sub(r'[^\w. -]', '_', name).strip(' .') or 'report'
    name = Path(name).stem[:100] + '.' + extension
    if name.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *('COM'+str(i) for i in range(1,10)), *('LPT'+str(i) for i in range(1,10))}:
        name = '_' + name
    target = root / name
    if target.is_symlink():
        raise ValueError('Symbolic links are forbidden')
    if target.resolve().parent != root.resolve():
        raise ValueError('Output outside workspace')
    return target


def markdown_table(columns, rows):
    def cell(v):
        return str('' if v is None else v).replace('|', '\\|').replace('\n', '<br>').replace('\r', '')
    return '\n'.join(['| ' + ' | '.join(map(cell, columns)) + ' |',
                      '| ' + ' | '.join('---' for _ in columns) + ' |'] +
                     ['| ' + ' | '.join(cell(v) for v in row) + ' |' for row in rows])


def unique_path(target):
    """Reserve a readable filename atomically and return its open stream."""
    original = target
    index = 1
    while True:
        if target.is_symlink():
            raise ValueError('Symbolic links are forbidden')
        try:
            return target, target.open('xb')
        except FileExistsError:
            index += 1
            target = original.with_name(f'{original.stem}_{index}{original.suffix}')
