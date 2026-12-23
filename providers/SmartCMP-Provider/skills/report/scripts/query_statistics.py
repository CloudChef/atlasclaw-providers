"""Deterministic, read-only SmartCMP statistics."""
import argparse
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for skill in ('shared', 'alarm', 'cost-optimization', 'resource'):
    sys.path.insert(0, str(ROOT / skill / 'scripts'))
try:
    from _common import require_config
except ImportError:
    import json
    import os
    from http.cookies import SimpleCookie
    from urllib.parse import urlsplit, urlunsplit

    def require_config():
        """Read injected credentials when standalone shared scripts are absent."""
        config = json.loads(os.environ.get('ATLASCLAW_PROVIDER_CONFIG', '{}'))
        cookies = json.loads(os.environ.get('ATLASCLAW_COOKIES', '{}'))
        instances = config.get('smartcmp', {})
        instance = instances.get('prod', next(iter(instances.values()), {}))
        base = (instance.get('base_url') or os.environ.get('CMP_URL', '')).strip()
        cookie = instance.get('cookie') or os.environ.get('CMP_COOKIE', '')
        parsed_cookie = SimpleCookie()
        parsed_cookie.load(cookie)
        cookie_token = parsed_cookie.get('CloudChef-Authenticate')
        token = (cookies.get('CloudChef-Authenticate')
                 or os.environ.get('ATLASCLAW_PROVIDER_SSO_TOKEN')
                 or os.environ.get('ATLASCLAW_PROVIDER_COOKIE_TOKEN')
                 or instance.get('user_token') or os.environ.get('CMP_API_TOKEN')
                 or (cookie_token.value if cookie_token else ''))
        if not base or not token or not token.strip():
            raise ValueError('SmartCMP base_url and valid authentication credentials are required')
        if not base.startswith(('http://', 'https://')):
            base = 'https://' + base
        parts = urlsplit(base)
        path = parts.path.rstrip('/')
        if not path.endswith('/platform-api'):
            path += '/platform-api'
        base = urlunsplit((parts.scheme, parts.netloc, path, '', ''))
        headers = {'Content-Type': 'application/json; charset=utf-8'}
        if token.startswith('cmp_tk_'):
            headers['Authorization'] = 'Bearer ' + token
        else:
            headers['CloudChef-Authenticate'] = token
            parsed_cookie['CloudChef-Authenticate'] = token
            headers['Cookie'] = parsed_cookie.output(header='', sep=';').strip()
        return base, token, headers, instance

try:
    from _alarm_common import build_list_params, normalize_timestamp
except ImportError:
    from datetime import datetime, timezone

    def build_list_params(page=1, size=20, sort='', statuses=None, days=None):
        params = dict(page=page, size=size)
        if sort:
            params['sort'] = sort
        if statuses:
            values = statuses.split(',') if isinstance(statuses, str) else statuses
            params['status'] = [str(v).strip() for v in values if str(v).strip()]
        if days is not None and int(days) > 0:
            end = int(time.time() * 1000)
            params.update(triggerAtMin=end-int(days)*86400000, triggerAtMax=end)
        return params

    def normalize_timestamp(value):
        if value in (None, ''):
            return ''
        if isinstance(value, str):
            value = value.strip()
            try:
                return normalize_timestamp(float(value))
            except ValueError:
                pass
            try:
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                return value
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
        elif isinstance(value, (int, float)):
            parsed = datetime.fromtimestamp(value / 1000 if abs(value) >= 1000000000000 else value, tz=timezone.utc)
        else:
            return str(value)
        return parsed.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

try:
    from _cost_common import get_currency_symbol
except ImportError:
    def get_currency_symbol(base_url, auth_token, timeout=10, fallback=''):
        import os
        override = os.environ.get('CMP_CURRENCY', '').strip()
        if override:
            return override
        deadline = time.monotonic() + timeout
        headers = ({'Authorization': 'Bearer ' + auth_token} if auth_token.startswith('cmp_tk_')
                   else {'CloudChef-Authenticate': auth_token})
        def read(path):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError('Currency time budget exhausted')
            response = requests.get(base_url + path, headers=headers, timeout=min(5, remaining), verify=False)
            response.raise_for_status()
            return response.json()
        try:
            code = read('/tenants/current/setting').get('currencyUnitType')
            if code:
                for unit in read('/tenants/currencyUnits'):
                    if unit.get('code') == code:
                        symbol = unit.get('symbol')
                        return symbol if isinstance(symbol, str) else fallback
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            pass
        return fallback

try:
    from list_resources import build_url, normalize_scope
except ImportError:
    from urllib.parse import quote

    def normalize_scope(scope):
        value = (scope or '').strip().lower()
        aliases = dict(all='all_resources', resources='all_resources', vm='virtual_machines',
                       vms='virtual_machines', virtual_machine='virtual_machines')
        value = aliases.get(value, value)
        if value not in ('all_resources', 'virtual_machines'):
            raise ValueError('scope must be one of: all_resources, virtual_machines')
        return value

    def build_url(base_url: str, *, scope: str, query_value: str, page: int, size: int) -> str:
        encoded_query_value = quote(query_value or "", safe="")
    
        if scope == "virtual_machines":
            return (
                f"{base_url}/nodes/search"
                f"?query&page={page}&size={size}&catalogGroupIds=&sort=createdDate%2Cdesc"
                f"&queryValue={encoded_query_value}&category=iaas.machine.virtual_machine"
                f"&componentType=&monitorEnabled=&cloudEntryType=&isAgentInstalled=&os="
                f"&groupIds=&isImported=&relation=AND&fullMatch=false"
            )
    
        return (
            f"{base_url}/nodes/search"
            f"?page={page}&size={size}&queryValue={encoded_query_value}"
            f"&sort=createdDate%2Cdesc&relation=AND&fullMatch=false&category=-1"
        )
from _report_common import dumps, money, period, markdown_table
import requests

TOPICS = ('alarm_resources', 'cost_optimization', 'storage_expansion', 'top_cost_resources', 'resource_inventory')
MAX_PAGES = 100
TIME_BUDGET = 75
OUTPUT_BUDGET = 1536 * 1024
GROUP_LIMIT = 100


def fetch(endpoint, params, first=1, size=100, post=False, snapshot=False, deadline=None):
    if deadline is None:
        deadline = time.monotonic() + TIME_BUDGET
    base, token, headers, _ = require_config()
    records, total, reason = [], None, None
    for offset in range(MAX_PAGES):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reason = "time_budget_exceeded"
            break
        try:
            url = endpoint if endpoint.startswith(('http://', 'https://')) else base + endpoint
            kwargs = dict(headers=headers, params=dict(params, page=first+offset, size=size), timeout=min(30, remaining), verify=False)
            if post:
                kwargs['json'] = {}
            response = requests.request('POST' if post else 'GET', url, **kwargs)
            response.raise_for_status()
            payload = response.json(parse_float=Decimal)
            if isinstance(payload, dict) and isinstance(payload.get('data'), dict):
                payload = payload['data']
            items = payload if isinstance(payload, list) else next((payload[k] for k in ('content', 'items', 'data', 'result') if isinstance(payload.get(k), list)), None)
            if items is None or not all(isinstance(x, dict) for x in items):
                raise ValueError('Unexpected response shape')
            records.extend(items)
            if isinstance(payload, dict):
                total = payload.get('totalElements', total)
                pages = payload.get('totalPages')
            else:
                pages = None
            if time.monotonic() >= deadline:
                reason = 'time_budget_exceeded'
                break
            if snapshot or (pages is not None and offset+1 >= pages) or (total is not None and len(records) >= total) or (pages is None and total is None and len(items) < size):
                break
            if not items:
                reason = 'Empty page before declared total'
                break
        except (requests.RequestException, ValueError, TypeError) as exc:
            reason = 'time_budget_exceeded' if time.monotonic() >= deadline else 'Page retrieval failed: ' + str(exc)
            break
    else:
        reason = 'Page safety limit reached'
    if total is not None and len(records) < total and not reason:
        reason = 'Response shorter than declared total'
    return records, dict(complete=reason is None, fetchedRecords=len(records), totalRecords=total,
                         truncated=reason is not None, truncationReason=reason)


def query(topic, **options):
    deadline = time.monotonic() + TIME_BUDGET
    if topic not in TOPICS:
        raise ValueError('Unsupported topic')
    historical = any(options.get(k) for k in ('time_range', 'start_date', 'end_date'))
    if topic != 'top_cost_resources' and historical:
        raise ValueError('快照为当前状态，不支持历史时间范围；告警可用 days 指定触发窗口。')
    threshold = float(options.get('threshold', 80))
    top_n = int(options.get('top_n', 10))
    if not 0 < threshold <= 100 or not 1 <= top_n <= 10000:
        raise ValueError('threshold must be (0,100]; top_n must be 1..10000')
    if options.get('days') is not None and options['days'] <= 0:
        raise ValueError('days must be positive')
    timing = period(options.get('time_range') or 'last_month', options.get('start_date'), options.get('end_date')) if topic == 'top_cost_resources' else dict(timeRange='current', timezone=None)
    params = {}
    if topic == 'alarm_resources':
        statuses = options.get('statuses')
        if statuses is None and options.get('days') is None:
            statuses = 'ACTIVE,OPEN,FIRING,TRIGGERED'
        params = build_list_params(statuses=None if statuses == 'all' else statuses, days=options.get('days'))
        endpoint = '/alarm-alert'
    elif topic == 'cost_optimization':
        endpoint = '/compliance-policies/violations/search'
    elif topic == 'storage_expansion':
        endpoint = '/stats/resource-bundles/usage'
    elif topic == 'top_cost_resources':
        endpoint = '/bills/aggregate/search'
        params = {k: timing[k] for k in ('startTime', 'endTime')}
        for key in ('businessGroupIds', 'cloudEntryIds'):
            if options.get(key):
                params[key] = options[key]
    else:
        base, _, _, _ = require_config()
        endpoint = build_url(base, scope=normalize_scope(options.get('scope') or 'all_resources'), query_value=options.get('query_value') or '', page=1, size=100)
        # Keep existing scope filters, with pagination supplied separately.
        from urllib.parse import urlsplit, parse_qsl
        parts = urlsplit(endpoint)
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        endpoint = parts.scheme + '://' + parts.netloc + parts.path
    if options.get('query_value'):
        params['queryValue'] = options['query_value']
    data, meta = fetch(endpoint, params, first=0 if topic == 'cost_optimization' else 1,
                       size=200 if topic == 'top_cost_resources' else 100,
                       post=topic == 'top_cost_resources', snapshot=topic == 'storage_expansion', deadline=deadline)
    meta.update(timing, currency=None, sourceEndpoint=endpoint.split('?')[0])
    summary, rows = {}, []
    if topic == 'storage_expansion':
        for item in data:
            if not item.get('id') and not item.get('name'):
                continue
            row = dict(item)
            used, total = money(item.get('storageUsed')), money(item.get('storageTotal'))
            pct = None
            if total is not None and 0 < total < 2147483647:
                pct = used / total * 100 if used is not None else money(item.get('storageUsedPercentage'))
                if used is None and pct is not None and 0 <= pct <= 1:
                    pct *= 100
            row['storageUsedPercentage'] = pct
            row['assessment'] = 'unknown' if pct is None else 'critical' if pct >= max(threshold,90) else 'warning' if pct >= threshold else 'normal'
            rows.append(row)
        rows.sort(key=lambda r: (r['storageUsedPercentage'] is not None, r['storageUsedPercentage'] or 0), reverse=True)
        summary = dict(Counter(r['assessment'] for r in rows))
    elif topic == 'top_cost_resources':
        groups = {}
        for item in data:
            key = ('id', item['resourceId']) if item.get('resourceId') else ('external', item['cloudEntryId'], item['externalId']) if item.get('cloudEntryId') and item.get('externalId') else ('unattributed',)
            row = groups.setdefault(key, dict({} if key == ('unattributed',) else item, totalAmount=Decimal(0), unknownAmountCount=0, attribution=list(key)))
            amount = money(item.get('totalAmount'))
            if amount is None:
                row['unknownAmountCount'] += 1
            else:
                row['totalAmount'] += amount
        summary = dict(knownTotalAmount=sum((r['totalAmount'] for r in groups.values()), Decimal(0)), unknownAmountCount=sum(r['unknownAmountCount'] for r in groups.values()))
        missing = groups.pop(('unattributed',), {})
        summary.update(unattributedCost=missing.get('totalAmount', Decimal(0)), unattributedRecords=sum(not r.get('resourceId') and not (r.get('cloudEntryId') and r.get('externalId')) for r in data))
        rows = sorted(groups.values(), key=lambda r:r['totalAmount'], reverse=True)[:top_n]
    elif topic == 'cost_optimization':
        groups = {}
        for i, item in enumerate(data):
            groups.setdefault(item.get('resourceId') or None, []).append(item)
        costs, savings = [], []
        for key, items in groups.items():
            known = {money(x.get('monthlyCost')) for x in items} - {None}
            cost = next(iter(known)) if len(known) == 1 else None
            costs.append(cost)
            rows.append(dict(resourceId=key, unattributed=key is None, deploymentName=None, ownerName=None, resourceName=items[0].get('resourceName') if key is not None else 'Unattributed (no stable ID)', monthlyCost=cost, recommendationCount=len(items), costConflict=len(known)>1, recommendations=items if key is not None else [{k: v for k, v in x.items() if k not in ('resourceId', 'resourceName', 'deploymentId', 'deploymentName', 'ownerId', 'ownerName', 'externalId', 'cloudEntryId')} for x in items]))
        savings = [money(x.get('monthlySaving')) for x in data]
        summary = dict(resourceCount=sum(k is not None for k in groups), unattributedRecommendationCount=len(groups.get(None, [])), recommendationCount=len(data), monthlyCost=sum((x for x in costs if x is not None), Decimal(0)), monthlySaving=sum((x for x in savings if x is not None), Decimal(0)), unknownCostCount=costs.count(None), unknownSavingCount=savings.count(None), unknownRecommendationCostCount=sum(money(x.get('monthlyCost')) is None for x in data))
    elif topic == 'alarm_resources':
        groups = {}
        for i, item in enumerate(data):
            ids = item.get('entityInstanceId') or item.get('nodeInstanceId') or item.get('resourceExternalId') or item.get('deploymentId') or 'unattributed'
            for key in dict.fromkeys(ids if isinstance(ids,list) else [ids]):
                row = groups.setdefault(key, dict(resourceId=key, alertCount=0, totalTriggerCount=0, highestLevel=None, alarmPolicies=[], lastTriggerAt=''))
                row['alertCount'] += 1
                row['totalTriggerCount'] += int(item.get('triggerCount') or 0)
                level = item.get('level')
                if level is not None:
                    row['highestLevel'] = max(level, row['highestLevel']) if row['highestLevel'] is not None else level
                policy = item.get('alarmPolicyName') or item.get('alarmPolicyId')
                if policy and policy not in row['alarmPolicies']:
                    row['alarmPolicies'].append(policy)
                row['lastTriggerAt'] = max(row['lastTriggerAt'], normalize_timestamp(item.get('lastTriggerAt') or item.get('triggerAt')))
        rows = list(groups.values())
        summary = dict(resourceCount=len(rows), alertCount=len(data))
    else:
        rows = data
        summary = {field:dict(Counter(str(r.get(field) or 'unknown') for r in rows)) for field in ('type','status','cloudEntryType')}
    if topic in ('top_cost_resources', 'cost_optimization'):
        base, token, _, _ = require_config()
        remaining = deadline - time.monotonic()
        meta['currency'] = get_currency_symbol(base, token, timeout=remaining, fallback='') if remaining >= 3 else ''
    if options.get('sort_by'):
        field = options['sort_by']
        rows.sort(key=lambda r:(r.get(field) is not None, r.get(field)), reverse=options.get('sort_order','desc') == 'desc')
    return dict(topic=topic, summary=summary, rows=rows, **meta)


def presentation(result):
    titles = dict(storage_expansion='资源池存储扩容评估', alarm_resources='告警云资源统计', cost_optimization='可降本云资源统计', top_cost_resources='周期高成本云资源排行', resource_inventory='云资源清单统计')
    topic, summary, rows = result['topic'], result['summary'], result['rows']
    def number(value):
        value = money(value)
        return '未知' if value is None else format(value, ',.2f')
    def percent(value):
        value = money(value)
        return '未知' if value is None else f'{value:.1f}%'
    def amount(value):
        return number(value) + (' ' + str(result['currency']) if result.get('currency') else '')
    def name(row):
        return row.get('resourceName') or row.get('name') or row.get('resourceId') or '名称未知'
    scope = {'current': '当前实时快照', 'last_month': '上月', 'this_month': '本月', 'last_7_days': '最近 7 天', 'last_30_days': '最近 30 天', 'custom': '指定日期范围'}.get(result.get('timeRange'), '当前实时快照')
    blocks = ['## ' + titles[topic], f'统计范围：{scope} ｜ 共分析 {result.get("fetchedRecords", len(rows))} 条记录']
    if topic == 'storage_expansion':
        blocks[1] = f'统计范围：{scope} ｜ 共分析 {len(rows)} 个资源池'
    if result.get('truncated'):
        reason = result.get('truncationReason') or ''
        reasons = {'time_budget_exceeded': '拉取超时', 'Page safety limit reached': '达到分页安全上限', 'Empty page before declared total': '分页返回空数据', 'Response shorter than declared total': '返回数据不足', 'output_budget_exceeded': '输出达到大小上限'}
        blocks.append('注：数据未完全拉取（原因：' + reasons.get(reason, '数据拉取失败') + '），当前为部分统计结果')
    metrics, columns, details = [], [], []
    if topic == 'storage_expansion':
        labels = {'critical': '紧急需扩容 (≥90%)', 'warning': '建议关注扩容', 'normal': '存储正常', 'unknown': '容量未知/无限'}
        metrics = [[label, summary.get(key, 0)] for key, label in labels.items()]
        states = dict(critical='紧急扩容', warning='建议扩容', normal='正常', unknown='容量未知')
        columns = ['资源池名称', '所属云平台', '存储使用率', '存储已用/总量', 'CPU 使用率', '内存使用率', '评估状态']
        ordered = sorted(rows, key=lambda r: (dict(critical=3, warning=2, normal=1).get(r.get('assessment'), 0), money(r.get('storageUsedPercentage')) or 0), reverse=True)
        details = [[r.get('name') or '名称未知', r.get('cloudEntryName') or '未知', percent(r.get('storageUsedPercentage')), number(r.get('storageUsed')) + ' / ' + number(r.get('storageTotal')), percent(r.get('cpuUsedPercentage')), percent(r.get('memoryUsedPercentage')), states.get(r.get('assessment'), '容量未知')] for r in ordered[:10]]
    elif topic == 'alarm_resources':
        metrics = [['告警云资源数', summary.get('resourceCount', 0)], ['告警总数', summary.get('alertCount', 0)]]
        columns = ['资源名称', '告警条数', '累计触发次数', '最高级别', '最近触发时间', '主要告警策略']
        details = [[name(r), r['alertCount'], r['totalTriggerCount'], r.get('highestLevel'), r.get('lastTriggerAt'), '、'.join(map(str, r['alarmPolicies']))] for r in sorted(rows, key=lambda r: r['alertCount'], reverse=True)[:10]]
    elif topic == 'cost_optimization':
        metrics = [['可优化资源数', summary.get('resourceCount', 0)], ['优化建议数', summary.get('recommendationCount', 0)], ['预估月可节省', amount(summary.get('monthlySaving'))]]
        def saving(r):
            values = [money(x.get('monthlySaving')) for x in r['recommendations']]
            return sum((v for v in values if v is not None), Decimal(0)) if any(v is not None for v in values) else None
        columns = ['资源名称', '建议条数', '当前月成本', '预估月节省', '优化建议']
        details = [[name(r), r['recommendationCount'], amount(r.get('monthlyCost')), amount(saving(r)), '；'.join(str(x.get('recommendation') or x.get('description') or x.get('policyName') or '建议内容未提供') for x in r['recommendations'])] for r in sorted((r for r in rows if not r.get('unattributed')), key=lambda r: (saving(r) is not None, saving(r) or 0), reverse=True)[:10]]
    elif topic == 'top_cost_resources':
        metrics = [['已知总费用', amount(summary.get('knownTotalAmount'))], ['金额未知记录数', summary.get('unknownAmountCount', 0)]]
        columns = ['排名', '资源名称', '业务组', '云平台', '总费用']
        details = [[i, name(r), r.get('businessGroupName') or '未知', r.get('cloudEntryName') or '未知', amount(r.get('totalAmount'))] for i, r in enumerate(sorted(rows, key=lambda r: r['totalAmount'], reverse=True), 1)]
        if summary.get('unattributedRecords'):
            blocks.append('未归属资源的费用：' + amount(summary.get('unattributedCost')) + '。')
    else:
        columns = ['统计维度', '分类', '资源数']
        labels = dict(vm='虚拟机', virtual_machine='虚拟机', RUNNING='运行中', STOPPED='已停止', unknown='未知')
        details = [[label, labels.get(key, key), value] for field, label in [('type', '资源类型'), ('status', '资源状态')] for key, value in summary.get(field, {}).items()]
    if metrics:
        blocks.extend(['### 核心指标概览', markdown_table(['指标', '数值'], metrics)])
    blocks.extend(['### 业务明细', markdown_table(columns, details) if details else '暂无可展示的明细。'])
    if result.get('detailsOmitted') or result.get('summaryOmitted'):
        blocks.append('注：输出大小受限，部分统计内容已省略。')
    return '\n\n'.join(blocks) + '\n'


def emit(result):
    result = dict(result, summary=dict(result['summary']))
    for key, value in result['summary'].items():
        if isinstance(value, dict) and len(value) > GROUP_LIMIT:
            result['summary'][key] = dict(list(value.items())[:GROUP_LIMIT])
            result['summaryOmitted'] = True
    def render():
        out = presentation(result)
        err = '##REPORT_STATS_META_START##\n'+dumps(result)+'\n##REPORT_STATS_META_END##\n'
        return out, err
    out, err = render()
    if len((out + err).encode('utf-8')) > OUTPUT_BUDGET:
        result.update(rows=[], detailsOmitted=True, detailsOmissionReason='Combined output byte limit')
        out, err = render()
    if len((out + err).encode('utf-8')) > OUTPUT_BUDGET:
        result.update(summary={}, summaryOmitted=True)
        out, err = render()
    if len((out + err).encode('utf-8')) > OUTPUT_BUDGET:
        result = {k: result[k] for k in ('topic', 'complete', 'truncated', 'fetchedRecords', 'totalRecords') if k in result}
        result.update(summary={}, rows=[], detailsOmitted=True, summaryOmitted=True, truncationReason='output_budget_exceeded')
        out, err = render()
    sys.stdout.write(out)
    sys.stderr.write(err)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--topic', required=True, choices=TOPICS)
    for name in ('time-range','start-date','end-date','statuses','scope','query-value','sort-by'):
        parser.add_argument('--'+name)
    parser.add_argument('--sort-order', choices=('asc','desc'), default='desc')
    parser.add_argument('--top-n', type=int, default=10)
    parser.add_argument('--threshold', type=float, default=80)
    parser.add_argument('--days', type=int)
    try:
        emit(query(**vars(parser.parse_args(argv))))
        return 0
    except (ValueError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
