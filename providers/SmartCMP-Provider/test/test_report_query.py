import sys
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/report/scripts'))
import query_statistics as q
from _report_common import period

@pytest.mark.parametrize('topic', q.TOPICS)
def test_readable_output(monkeypatch, capsys, topic):
    import json
    mock_data(monkeypatch, [])
    result = q.query(topic)
    q.emit(result)
    output = capsys.readouterr()
    assert output.out.startswith('## ')
    assert topic not in output.out
    assert 'sourceEndpoint' not in output.out and 'null' not in output.out
    assert '\n\n### 业务明细\n\n' in output.out
    assert json.loads(output.err.splitlines()[1]) == json.loads(q.dumps(result))

def test_storage_details(monkeypatch, capsys):
    mock_data(monkeypatch, [dict(id=str(i), name=f'资源池{i}', storageUsed=i, storageTotal=100) for i in range(85, 100)])
    result = q.query('storage_expansion')
    result.update(truncated=True, truncationReason='time_budget_exceeded')
    q.emit(result)
    out = capsys.readouterr().out
    assert '资源池99' in out and '99.0%' in out and '紧急扩容' in out
    assert '资源池89' not in out
    assert '数据未完全拉取（原因：拉取超时）' in out
    assert '\n\n### 业务明细\n\n| 资源池名称' in out

def test_fallback_config_from_injected_cookies(monkeypatch):
    import importlib.util
    import json

    for name in ('_common', '_alarm_common', '_cost_common', 'list_resources'):
        monkeypatch.setitem(sys.modules, name, None)
    for name in ('ATLASCLAW_PROVIDER_SSO_TOKEN', 'ATLASCLAW_PROVIDER_COOKIE_TOKEN',
                 'CMP_URL', 'CMP_API_TOKEN', 'CMP_COOKIE'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('ATLASCLAW_PROVIDER_CONFIG', json.dumps({
        'smartcmp': {'prod': {'base_url': 'https://cmp.example.com/'}}}))
    monkeypatch.setenv('ATLASCLAW_COOKIES', json.dumps({'CloudChef-Authenticate': 'session-token'}))
    monkeypatch.setattr(sys, 'path', sys.path.copy())
    spec = importlib.util.spec_from_file_location('query_statistics_fallback', q.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    base, token, headers, instance = module.require_config()
    assert base == 'https://cmp.example.com/platform-api'
    assert token == headers['CloudChef-Authenticate'] == 'session-token'
    assert headers['Cookie'] == 'CloudChef-Authenticate=session-token'
    assert instance == {'base_url': 'https://cmp.example.com/'}

@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setattr(q,'require_config',lambda:('https://cmp/api','token',{},{}))
    monkeypatch.setattr(q,'get_currency_symbol',lambda *a, **kw:'¥')


def mock_data(monkeypatch, data):
    monkeypatch.setattr(q,'fetch',lambda *a,**k:(data,dict(complete=True,fetchedRecords=len(data),totalRecords=len(data),truncated=False,truncationReason=None)))

@pytest.mark.parametrize('first,size,post',[(0,100,False),(1,100,False),(1,200,True)])
def test_pagination(monkeypatch, first,size,post):
    calls=[]
    class Response:
        def raise_for_status(self): pass
        def json(self,**kw): return dict(content=[{'id':len(calls)}],totalPages=2,totalElements=2)
    def request(method,url,**kw):
        calls.append((method,kw))
        return Response()
    monkeypatch.setattr(q.requests,'request',request)
    rows,meta=q.fetch('/test',{},first=first,size=size,post=post)
    assert len(rows)==2 and meta['complete']
    assert [x[1]['params']['page'] for x in calls]==[first,first+1]
    assert calls[0][1]['params']['size']==size
    if post: assert calls[0][1]['json']=={}

@pytest.mark.parametrize('failure',[True,False])
def test_partial(monkeypatch,failure):
    calls=[]
    class Response:
        def raise_for_status(self): pass
        def json(self,**kw): return dict(content=[{'id':1}],totalPages=3,totalElements=3)
    def request(*a,**k):
        calls.append(1)
        if failure and len(calls)>1: raise q.requests.ConnectionError('offline')
        return Response()
    monkeypatch.setattr(q.requests,'request',request)
    monkeypatch.setattr(q,'MAX_PAGES',2)
    rows,meta=q.fetch('/test',{})
    assert rows and not meta['complete'] and meta['truncated']


def test_top_cost(monkeypatch):
    mock_data(monkeypatch,[{'resourceId':'a','resourceName':'same','totalAmount':'0.1'},{'resourceId':'a','totalAmount':'0.2'},{'resourceId':'b','resourceName':'same','totalAmount':'0.4'},{'resourceName':'same','totalAmount':None}])
    result=q.query('top_cost_resources')
    assert result['summary']['knownTotalAmount']==Decimal('0.7')
    assert len(result['rows'])==2
    assert result['rows'][1]['totalAmount']==Decimal('0.3')
    assert result['summary']['unknownAmountCount']==1


def test_storage(monkeypatch):
    mock_data(monkeypatch,[{}, *[dict(id=str(i),storageTotal=t,storageUsed=u,storageUsedPercentage=p) for i,(t,u,p) in enumerate([(100,85,.01),(100,None,.95),(None,1,.9),(0,1,.8),(2147483647,1,.8)])]])
    result=q.query('storage_expansion')
    assert [r['storageUsedPercentage'] for r in result['rows']][:2]==[95,85]
    assert result['summary']=={'critical':1,'warning':1,'unknown':3}


def test_cost(monkeypatch):
    mock_data(monkeypatch,[dict(resourceId='a',monthlyCost='10',monthlySaving='.1'),dict(resourceId='a',monthlyCost='10',monthlySaving='.2'),dict(resourceId='b',monthlyCost=None,monthlySaving=None)])
    s=q.query('cost_optimization')['summary']
    assert s['resourceCount']==2 and s['recommendationCount']==3
    assert s['monthlyCost']==10 and s['monthlySaving']==Decimal('.3')
    assert s['unknownCostCount']==s['unknownSavingCount']==1


def test_alarm(monkeypatch):
    mock_data(monkeypatch,[dict(entityInstanceId=['a','b'],triggerCount=3,level=1,alarmPolicyName='p'),dict(entityInstanceId='a',triggerCount=4,level=3)])
    rows=q.query('alarm_resources')['rows']
    assert rows[0]['alertCount']==2 and rows[0]['totalTriggerCount']==7
    assert rows[0]['highestLevel']==3 and rows[0]['alarmPolicies']==['p']


def test_inventory(monkeypatch):
    mock_data(monkeypatch,[dict(type='vm',status='RUNNING',cloudEntryType='aws')])
    assert q.query('resource_inventory')['summary']['type']=={'vm':1}

@pytest.mark.parametrize('topic',set(q.TOPICS)-{'top_cost_resources'})
def test_snapshot_rejects(monkeypatch,topic):
    with pytest.raises(ValueError,match='快照'):
        q.query(topic,time_range='last_month')


def test_timezone(monkeypatch):
    monkeypatch.setenv('ATLASCLAW_TIMEZONE','invalid')
    r=period(now=datetime(2026,1,15,tzinfo=timezone.utc))
    assert r['timezone']=='UTC' and r['timezoneFallback']
    assert r['startTime']==int(datetime(2025,12,1,tzinfo=timezone.utc).timestamp()*1000)
    assert r['endTime']==int(datetime(2026,1,1,tzinfo=timezone.utc).timestamp()*1000)-1

@pytest.mark.parametrize('threshold',[0,101,float('nan')])
def test_threshold(threshold):
    with pytest.raises(ValueError): q.query('storage_expansion',threshold=threshold)

@pytest.mark.parametrize('topic,first', [('cost_optimization', 0), ('top_cost_resources', 1)])
def test_query_paginated_aggregation(monkeypatch, topic, first):
    pages = []
    class Response:
        def raise_for_status(self): pass
        def json(self, **kwargs):
            assert kwargs['parse_float'] is Decimal
            amount = ['0.1', '0.2'][len(pages)-1]
            return {'content': [{'resourceId': 'r', 'totalAmount': amount,
                                 'monthlyCost': '1.1', 'monthlySaving': amount}],
                    'totalPages': 2, 'totalElements': 2}
    def request(*args, **kwargs):
        pages.append(kwargs['params']['page'])
        return Response()
    monkeypatch.setattr(q.requests, 'request', request)
    result = q.query(topic)
    assert pages == [first, first+1]
    assert result['complete'] and result['fetchedRecords'] == 2
    assert len(result['rows']) == 1
    field = 'monthlySaving' if first == 0 else 'knownTotalAmount'
    assert result['summary'][field] == Decimal('0.3')

@pytest.mark.parametrize('topic', ['top_cost_resources', 'cost_optimization'])
def test_unattributed_bucket(monkeypatch, topic):
    mock_data(monkeypatch, [dict(resourceName=name, deploymentName='private-deployment', ownerName='private-owner', totalAmount='0.1', monthlySaving='0.1')
                            for name in ('same', 'same', 'different')])
    result = q.query(topic)
    if topic == 'top_cost_resources':
        assert result['rows'] == []
        assert result['summary']['unattributedCost'] == Decimal('0.3')
        assert result['summary']['unattributedRecords'] == 3
    else:
        row = result['rows'][0]
        assert row['resourceId'] is None and row['unattributed']
        assert row['deploymentName'] is None and row['ownerName'] is None
        assert 'private-deployment' not in q.dumps(row)
        assert 'private-owner' not in q.dumps(row)
        assert row['resourceName'] == 'Unattributed (no stable ID)'
        assert result['summary']['resourceCount'] == 0
        assert result['summary']['unattributedRecommendationCount'] == 3
        assert all('resourceName' not in r for r in row['recommendations'])

@pytest.mark.parametrize('topic', ['storage_expansion', 'resource_inventory'])
@pytest.mark.parametrize('options', [{'start_date': '2025-01-01'}, {'end_date': '2025-12-31'}])
def test_snapshot_dates_rejected(topic, options):
    with pytest.raises(ValueError, match='快照'):
        q.query(topic, **options)


def test_last_month_local_new_year(monkeypatch):
    from datetime import timedelta
    monkeypatch.setenv('ATLASCLAW_TIMEZONE', 'Asia/Shanghai')
    result = period(now=datetime(2025, 12, 31, 17, tzinfo=timezone.utc))
    local = timezone(timedelta(hours=8))
    assert not result['timezoneFallback']
    assert result['startTime'] == int(datetime(2025, 12, 1, tzinfo=local).timestamp()*1000)
    assert result['endTime'] == int(datetime(2026, 1, 1, tzinfo=local).timestamp()*1000)-1

@pytest.mark.parametrize('capacity', ['Infinity', '-Infinity', 0, 2147483647])
def test_unknown_storage_capacity(monkeypatch, capacity):
    mock_data(monkeypatch, [dict(id='r', storageTotal=capacity, storageUsedPercentage='0.95')])
    row = q.query('storage_expansion')['rows'][0]
    assert row['assessment'] == 'unknown' and row['storageUsedPercentage'] is None


def test_time_budget(monkeypatch):
    clock = [0]
    calls = []
    monkeypatch.setattr(q.time, 'monotonic', lambda: clock[0])
    class Response:
        def raise_for_status(self): pass
        def json(self, **kwargs):
            return dict(content=[{'id': 1}], totalPages=10, totalElements=10)
    def request(*args, **kwargs):
        calls.append(kwargs['timeout'])
        clock[0] += 28
        return Response()
    monkeypatch.setattr(q.requests, 'request', request)
    rows, meta = q.fetch('/test', {})
    assert calls == [30, 30, 19]
    assert len(rows) == 3
    assert meta['truncated'] and not meta['complete']
    assert meta['truncationReason'] == 'time_budget_exceeded'


@pytest.mark.parametrize('huge_summary', [False, True])
def test_combined_output_budget(capsys, huge_summary):
    import json
    result = dict(topic='resource_inventory', summary={'type': {str(i): 1 for i in range(200)}},
                  rows=[{'name': '中' * 1000}] * 600, complete=True, truncated=False)
    if huge_summary:
        result['summary']['large'] = '中' * 600000
    q.emit(result)
    captured = capsys.readouterr()
    assert len((captured.out + captured.err).encode('utf-8')) <= q.OUTPUT_BUDGET
    meta = json.loads(captured.err.splitlines()[1])
    assert meta['detailsOmitted'] and meta['summaryOmitted']
    assert len(meta['summary'].get('type', {})) <= q.GROUP_LIMIT


def load_query_path(monkeypatch, fallback):
    import importlib.util
    if fallback:
        monkeypatch.setitem(sys.modules, 'list_resources', None)
        monkeypatch.setitem(sys.modules, '_cost_common', None)
    spec = importlib.util.spec_from_file_location('query_contract', q.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('scope', ['all_resources', 'virtual_machines'])
def test_inventory_import_fallback_contract(monkeypatch, scope):
    from urllib.parse import urlsplit, parse_qsl
    normal = load_query_path(monkeypatch, False)
    fallback = load_query_path(monkeypatch, True)
    arguments = dict(scope=scope, query_value='中文 a&b', page=2, size=37)
    assert normal.build_url('https://cmp/api', **arguments) == fallback.build_url('https://cmp/api', **arguments)
    calls = []
    for module in (normal, fallback):
        monkeypatch.setattr(module, 'require_config', lambda: ('https://cmp/api', 'token', {}, {}))
        def fetch(endpoint, params, **kwargs):
            calls.append((endpoint, params))
            return [], dict(complete=True, truncated=False)
        monkeypatch.setattr(module, 'fetch', fetch)
        module.query('resource_inventory', scope=scope, query_value='中文 a&b')
    assert calls[0] == calls[1]
    assert calls[0][0] == 'https://cmp/api/nodes/search'
    assert calls[0][1]['sort'] == 'createdDate,desc'
    assert calls[0][1]['category'] == ('-1' if scope == 'all_resources' else 'iaas.machine.virtual_machine')


@pytest.mark.parametrize('fallback', [False, True])
def test_currency_contract(monkeypatch, fallback):
    module = load_query_path(monkeypatch, fallback)
    monkeypatch.delenv('CMP_CURRENCY', raising=False)
    clock = [0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    calls = []
    class Response:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {'currencyUnitType': 'USD'} if len(calls) == 1 else [{'code': 'USD', 'symbol': '$'}]
    def get(url, **kwargs):
        calls.append((url, kwargs))
        clock[0] += 2
        return Response()
    monkeypatch.setattr(module.requests, 'get', get)
    assert module.get_currency_symbol('https://cmp', 'cmp_tk_test', timeout=3, fallback='') == '$'
    assert [c[0] for c in calls] == ['https://cmp/tenants/current/setting', 'https://cmp/tenants/currencyUnits']
    assert [c[1]['timeout'] for c in calls] == [3, 1]
    assert calls[0][1]['headers'] == {'Authorization': 'Bearer cmp_tk_test'}
    monkeypatch.setenv('CMP_CURRENCY', 'EUR')
    assert module.get_currency_symbol('https://cmp', 'token', timeout=3, fallback='') == 'EUR'
    assert len(calls) == 2
    monkeypatch.delenv('CMP_CURRENCY')
    monkeypatch.setattr(Response, 'json', lambda self: [])
    assert module.get_currency_symbol('https://cmp', 'token', timeout=3, fallback='') == ''
    calls.clear()
    monkeypatch.setattr(Response, 'json', lambda self: {'currencyUnitType': 'USD'} if len(calls) == 1 else [])
    assert module.get_currency_symbol('https://cmp', 'token', timeout=3, fallback='') == ''
    monkeypatch.setattr(Response, 'status_code', 503)
    def raise_for_status(self):
        raise module.requests.HTTPError('503 Service Unavailable')
    monkeypatch.setattr(Response, 'raise_for_status', raise_for_status)
    assert module.get_currency_symbol('https://cmp', 'token', timeout=3, fallback='') == ''
    if not fallback:
        common = sys.modules['_cost_common']
        monkeypatch.setattr(common, '_CURRENCY_CACHE', {})
        assert module.get_currency_symbol('https://cmp', 'token') == '¥'
        assert module.get_currency_symbol('https://cmp', 'token', fallback='') == ''


@pytest.mark.parametrize('elapsed', [70, 73, 75])
def test_currency_remaining_budget(monkeypatch, elapsed):
    clock = [0]
    monkeypatch.setattr(q.time, 'monotonic', lambda: clock[0])
    def fetch(*args, **kwargs):
        assert kwargs['deadline'] == 75
        clock[0] = elapsed
        return [], dict(complete=False, truncated=True, truncationReason='time_budget_exceeded')
    monkeypatch.setattr(q, 'fetch', fetch)
    calls = []
    monkeypatch.setattr(q, 'get_currency_symbol', lambda *args, **kwargs: calls.append(kwargs['timeout']) or '$')
    result = q.query('cost_optimization')
    assert calls == ([5] if elapsed == 70 else [])
    assert result['truncated'] and not result['complete']
