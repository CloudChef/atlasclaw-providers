"""Billing request contracts, stable grouping, exact totals, and lookup degradation."""

import asyncio
import csv
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from smartcmp_provider.domain.billing import DIMENSIONS, billing_request, normalize_billing_items
from smartcmp_provider.errors import SmartCmpAuthenticationError, SmartCmpPermissionError, SmartCmpUpstreamError
from smartcmp_provider.models.billing import BillingQuery
from smartcmp_provider.models.cost import CurrencyEvidenceResult
from smartcmp_provider.operations.billing import lookup_billing_names
from smartcmp_provider.services.billing import query_billing_analysis
from smartcmp_provider.services.dataset_store import DatasetScope, DatasetStore
from smartcmp_provider.services.reports import compose_report, export_custom_report


def test_default_and_custom_request_body():
    """Use the native POST field names and inclusive UTC dates across a year boundary."""
    body = billing_request(BillingQuery(), now=datetime(2026, 1, 15, tzinfo=timezone.utc))
    assert body["billChartCategory"] == "COST_AGGREGATE"
    assert body["groupField"] == "externalId"
    assert body["topNumber"] == 10
    assert body["requestStartTime"] == 1764547200000
    assert body["requestEndTime"] == 1767225599999
    query = BillingQuery(start_date="2026-01-01", end_date="2026-01-01", business_group_ids=["bg"],
                         project_ids=["project"], cloud_entry_ids=["cloud"], owner_ids=["owner"])
    body = billing_request(query)
    assert body["requestEndTime"] - body["requestStartTime"] == 86400000 - 1
    assert body["billChartFilterItem"] == {"businessGroupId": ["bg"], "projectId": ["project"], "cloudEntryId": ["cloud"], "ownerId": ["owner"]}


@pytest.mark.parametrize("params", [
    {"top_number": 101}, {"top_number": 0}, {"group_field": "name"}, {"category": "OTHER"},
    {"period": "custom"}, {"start_date": "2026-01-02", "end_date": "2026-01-01"},
    {"start_date": "2026-1-1", "end_date": "2026-01-03"},
    {"start_date": "2026-02-30", "end_date": "2026-03-03"},
    {"period": "last_month", "start_date": "2026-01-01", "end_date": "2026-01-31"},
])
def test_invalid_billing_inputs(params):
    """Reject unsupported dimensions, bounds, and contradictory date selections."""
    with pytest.raises(ValueError):
        billing_request(BillingQuery(**params))


def test_names_never_merge_identities_and_unresolved_cost_survives():
    """Shared display names cannot merge owners; ambiguous/missing names retain all amounts."""
    names = [{"id": "a", "name": "Same"}, {"id": "b", "name": "Same"},
             {"id": "c", "name": "First"}, {"id": "c", "name": "Second"}]
    rows = normalize_billing_items([
        {"legend": "a", "totalAmount": "0.1"}, {"legend": "a", "totalAmount": "0.2"},
        {"legend": "b", "totalAmount": "2"}, {"legend": "c", "totalAmount": "3"},
        {"legend": "missing", "totalAmount": "4"}, {"legend": None, "totalAmount": "5"},
    ], BillingQuery(group_field="ownerId"), names)
    by_key = {row["group_key"]: row for row in rows}
    assert len(rows) == 5 and by_key["a"]["totalAmount"] == Decimal("0.3")
    assert by_key["a"]["display_name"] == by_key["b"]["display_name"] == "Same"
    assert by_key["c"]["name_status"] == "ambiguous"
    assert by_key["missing"]["name_status"] == "unresolved"
    assert sum(row["totalAmount"] for row in rows) == Decimal("14.3")


def test_trend_keeps_date_buckets_and_registry_is_explicit():
    """Keep separate trend dates within dimension identity, covering every exposed dimension."""
    query = BillingQuery(category="COST_TREND", group_field="ownerId")
    rows = normalize_billing_items([
        {"legend": "a", "date": "2026-01-01", "totalAmount": 1},
        {"legend": "a", "date": "2026-01-02", "totalAmount": 2},
    ], query, [])
    assert len(rows) == 2 and [row["date"] for row in rows] == ["2026-01-01", "2026-01-02"]
    assert len(DIMENSIONS) == 8


@pytest.mark.asyncio
async def test_direct_chart_exact_total_and_permission_scoped_lookup():
    """Read the direct endpoint, preserve server total independently of rows, and degrade safely."""
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "123.456789", "currency": "USD", "billChartItems": [{"legend": "owner", "totalAmount": "0.1"}]},
        SmartCmpPermissionError("Directory access denied."),
    ]))
    result = await query_billing_analysis(client, BillingQuery(group_field="ownerId"))
    assert result.summary["totalAmount"] == "123.456789"
    assert result.rows[0]["group_key"] == "owner" and result.rows[0]["name_status"] == "unresolved"
    assert result.coverage.complete and result.coverage.total == 1
    assert result.column_types == {"totalAmount": "decimal"}
    calls = client.request_json.await_args_list
    assert calls[0].args == ("POST", "/bills/analysis-chart-data")
    assert calls[0].kwargs["json_body"]["analysisType"] == "User"
    assert calls[1].args == ("GET", "/stats/reports/queryUsers")


@pytest.mark.asyncio
@pytest.mark.parametrize("group_field", ["externalId", "resourceId"])
async def test_top_spend_slices_sorted_groups_before_resource_lookup(group_field, tmp_path):
    """Limit grouped rows before enrichment, preserving exact totals and distinct identities."""
    match_field = "externalId" if group_field == "externalId" else "id"
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "987.654321", "currency": "USD", "billChartItems": [
            {"legend": "discarded", "totalAmount": "0.1"},
            {"legend": "a", "totalAmount": "1.1"},
            {"legend": "b", "totalAmount": "3"},
            {"legend": "a", "totalAmount": "2.2"},
        ]},
        {"content": [{match_field: "a", "name": "Shared"},
                     {match_field: "a-prefix", "name": "Wrong"}]},
        {"content": [{match_field: "b", "name": "Shared"}]},
    ]))
    result = await query_billing_analysis(client, BillingQuery(category="TOP_SPEND", group_field=group_field, top_number=2))
    assert [row["group_key"] for row in result.rows] == ["a", "b"]
    assert [row["totalAmount"] for row in result.rows] == [Decimal("3.3"), Decimal("3")]
    assert [row["display_name"] for row in result.rows] == ["Shared", "Shared"]
    assert all(row["name_status"] == "resolved" for row in result.rows)
    assert result.summary == {"totalAmount": "987.654321", "category": "TOP_SPEND",
                              "group_field": group_field, "grouped_item_count": 2, "total_grouped_items": 3}
    assert result.coverage.fetched == 2 and not result.coverage.complete
    calls = client.request_json.await_args_list[1:]
    assert [call.kwargs["params"]["queryValue"] for call in calls] == ["a", "b"]
    assert all(call.args == ("GET", "/nodes/search") for call in calls)
    store = DatasetStore(tmp_path, DatasetScope("user", "tenant", "instance", "session"))
    ref = store.save(result)
    spec = compose_report("Billing", [ref], [], store)
    exported = export_custom_report(spec, tmp_path, format="csv")
    with Path(exported.path).open(encoding="utf-8-sig", newline="") as stream:
        exported_rows = list(csv.DictReader(stream))
    assert exported.row_count == 2
    # Two distinct group_keys share display_name="Shared", so default export keeps group_key to preserve identity.
    assert list(exported_rows[0]) == ["group_key", "display_name", "totalAmount"]
    assert [row["group_key"] for row in exported_rows] == ["a", "b"]
    assert [row["display_name"] for row in exported_rows] == ["Shared", "Shared"]
    assert [Decimal(row["totalAmount"]) for row in exported_rows] == [Decimal("3.3"), Decimal("3")]


@pytest.mark.asyncio
async def test_cloud_entry_names_preserve_ambiguity_and_missing_amounts():
    """Resolve cloud directory IDs without merging names or discarding unresolved costs."""
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "10", "currency": "USD", "billChartItems": [
            {"legend": key, "totalAmount": amount} for key, amount in
            [("a", "1"), ("b", "2"), ("c", "3"), (None, "4")]
        ]},
        [{"id": "a", "name": "Cloud"}, {"id": "b", "name": "First"},
         {"id": "b", "name": "Second"}],
    ]))
    result = await query_billing_analysis(client, BillingQuery(group_field="cloudEntryId"))
    rows = {row["group_key"]: row for row in result.rows}
    assert rows["a"]["display_name"] == "Cloud" and rows["a"]["name_status"] == "resolved"
    assert rows["b"]["display_name"] == "b" and rows["b"]["name_status"] == "ambiguous"
    assert rows["c"]["name_status"] == rows[None]["name_status"] == "unresolved"
    assert sum(row["totalAmount"] for row in result.rows) == Decimal("10")
    assert client.request_json.await_args_list[1].args == ("GET", "/cloudentries")


@pytest.mark.asyncio
@pytest.mark.parametrize("group_field", ["externalId", "resourceId"])
async def test_resource_lookup_exact_identity_ambiguity_and_partial_failure(group_field):
    """Keep conflicting exact names ambiguous and continue after optional lookup failures."""
    match_field = "externalId" if group_field == "externalId" else "id"
    other_field = "id" if group_field == "externalId" else "externalId"
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        SmartCmpPermissionError("Denied."),
        [{match_field: "b", "name": "First"}, {match_field: "b", "name": "Second"},
         {other_field: "b", match_field: "other", "name": "Wrong"}],
        [{match_field: "c-suffix", "name": "Wrong"}],
    ]))
    names = await lookup_billing_names(client, group_field, [None, "", "a", "b", "b", "c"])
    rows = normalize_billing_items([{"legend": key, "totalAmount": "1"} for key in "abc"],
                                   BillingQuery(group_field=group_field), names)
    assert [row["name_status"] for row in rows] == ["unresolved", "ambiguous", "unresolved"]
    assert sum(row["totalAmount"] for row in rows) == Decimal("3")
    assert client.request_json.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("group_field", ["externalId", "resourceId"])
@pytest.mark.parametrize("pagination", [{"totalElements": 2}, {"totalPages": 2}, {"last": False}])
async def test_truncated_resource_lookup_leaves_key_unresolved(group_field, pagination):
    """Skip names from incomplete pages while resolving subsequent complete lookups."""
    match_field = "externalId" if group_field == "externalId" else "id"
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"content": [{match_field: "a", "name": "First"}], **pagination},
        {"content": [{match_field: "b", "name": "Complete"}],
         "totalElements": 1, "totalPages": 1, "last": True},
    ]))
    names = await lookup_billing_names(client, group_field, ["a", "b"])
    rows = normalize_billing_items([{"legend": key, "totalAmount": "1"} for key in "ab"],
                                   BillingQuery(group_field=group_field), names)
    assert names == [{"id": "b", "name": "Complete"}]
    assert [row["name_status"] for row in rows] == ["unresolved", "resolved"]
    assert rows[0]["display_name"] == "a"
    assert sum(row["totalAmount"] for row in rows) == Decimal("2")
    assert client.request_json.await_count == 2
    assert all(call.args == ("GET", "/nodes/search") for call in client.request_json.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["TOP_SPEND", "COST_AGGREGATE", "COST_TREND"])
async def test_resource_enrichment_is_bounded_without_dropping_rows(category):
    """Search no more than 50 keys, retaining every selected amount and trend bucket."""
    items = [{"legend": f"key-{index:03}", "totalAmount": "1", "date": "2026-01-01"}
             for index in range(60)]
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "60", "currency": "USD", "billChartItems": items},
        *([[]] * 50),
        {"content": []},
    ]))
    result = await query_billing_analysis(client, BillingQuery(category=category, top_number=60))
    assert len(result.rows) == result.summary["total_grouped_items"] == 60
    assert sum(row["totalAmount"] for row in result.rows) == Decimal("60")
    assert client.request_json.await_count == 52
    assert result.coverage.complete == (category != "TOP_SPEND")


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["COST_AGGREGATE", "COST_TREND"])
async def test_non_top_categories_are_not_sliced(category):
    """The top_number limit does not truncate aggregates or trend date buckets."""
    items = [{"legend": "a", "date": "2026-01-01", "totalAmount": "1"},
             {"legend": "b", "date": "2026-01-02", "totalAmount": "2"}]
    client = SimpleNamespace(request_json=AsyncMock(return_value={
        "totalAmount": "3", "currency": "USD", "billChartItems": items,
    }))
    result = await query_billing_analysis(client, BillingQuery(
        category=category, group_field="externalName", top_number=1))
    assert len(result.rows) == result.coverage.total == 2
    assert result.coverage.complete


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence,expected", [
    (CurrencyEvidenceResult(symbol="$", code="USD"), "$"),
    (CurrencyEvidenceResult(code="USD"), "USD"),
    (CurrencyEvidenceResult(), None),
])
async def test_missing_currency_uses_existing_evidence(monkeypatch, evidence, expected):
    """Use only verified tenant evidence, preferring the symbol and allowing code-only evidence."""
    lookup = AsyncMock(return_value=evidence)
    monkeypatch.setattr("smartcmp_provider.services.billing.get_currency_evidence", lookup)
    client = SimpleNamespace(request_json=AsyncMock(return_value={"totalAmount": "0", "billChartItems": []}))
    result = await query_billing_analysis(client, BillingQuery())
    assert result.currency == expected
    lookup.assert_awaited_once_with(client)


@pytest.mark.asyncio
async def test_chart_currency_skips_tenant_evidence(monkeypatch):
    """An explicit chart currency remains authoritative without additional currency reads."""
    lookup = AsyncMock()
    monkeypatch.setattr("smartcmp_provider.services.billing.get_currency_evidence", lookup)
    client = SimpleNamespace(request_json=AsyncMock(return_value={
        "totalAmount": "0", "billChartItems": [], "currency": "EUR",
    }))
    result = await query_billing_analysis(client, BillingQuery())
    assert result.currency == "EUR"
    lookup.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [SmartCmpAuthenticationError, SmartCmpPermissionError, SmartCmpUpstreamError])
async def test_currency_error_handling(monkeypatch, error_type):
    """Propagate authentication errors and degrade other optional currency failures to None."""
    monkeypatch.setattr("smartcmp_provider.services.billing.get_currency_evidence",
                        AsyncMock(side_effect=error_type("Currency unavailable.")))
    client = SimpleNamespace(request_json=AsyncMock(return_value={"totalAmount": "0", "billChartItems": []}))
    if error_type is SmartCmpAuthenticationError:
        with pytest.raises(SmartCmpAuthenticationError):
            await query_billing_analysis(client, BillingQuery())
    else:
        result = await query_billing_analysis(client, BillingQuery())
        assert result.currency is None


@pytest.mark.asyncio
@pytest.mark.parametrize("group_field", ["externalId", "resourceId", "cloudEntryId"])
@pytest.mark.parametrize("error_type", [SmartCmpAuthenticationError, SmartCmpPermissionError, SmartCmpUpstreamError])
async def test_name_lookup_error_handling(group_field, error_type):
    """Every added directory propagates authentication failures while optional errors preserve costs."""
    effects = [
        {"totalAmount": "1", "currency": "USD", "billChartItems": [{"legend": "a", "totalAmount": "1"}]},
        error_type("Directory unavailable."),
    ]
    if group_field == "externalId" and error_type is not SmartCmpAuthenticationError:
        effects.append(error_type("Aggregate bill lookup unavailable."))
    client = SimpleNamespace(request_json=AsyncMock(side_effect=effects))
    if error_type is SmartCmpAuthenticationError:
        with pytest.raises(SmartCmpAuthenticationError):
            await query_billing_analysis(client, BillingQuery(group_field=group_field))
    else:
        result = await query_billing_analysis(client, BillingQuery(group_field=group_field))
        assert result.rows[0]["name_status"] == "unresolved"
        assert result.rows[0]["totalAmount"] == Decimal("1")


@pytest.mark.asyncio
async def test_external_id_falls_back_to_aggregate_bills_for_public_cloud_names():
    """Resolve unmanaged public-cloud externalIds in one batched aggregate-bill lookup."""
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "100", "currency": "CNY", "billChartItems": [
            {"legend": "vm-managed", "totalAmount": "50"},
            {"legend": "i-bp1abc", "totalAmount": "30"},
            {"legend": "d-bp1disk", "totalAmount": "15"},
            {"legend": "dup-ext", "totalAmount": "5"},
        ]},
        {"content": [{"externalId": "vm-managed", "name": "Managed VM"}]},
        {"content": []},
        {"content": []},
        {"content": []},
        {"content": [
            {"externalId": "i-bp1abc", "externalName": "jumpbox-ecs", "businessCodeName": "云服务器 ECS"},
            {"externalId": "d-bp1disk", "externalName": "d-bp1disk", "businessCodeName": "块存储"},
            {"externalId": "dup-ext", "externalName": "NameA"},
            {"externalId": "dup-ext", "externalName": "NameB"},
        ]},
    ]))
    result = await query_billing_analysis(client, BillingQuery(category="TOP_SPEND", group_field="externalId", top_number=10))
    by_key = {row["group_key"]: row for row in result.rows}
    assert by_key["vm-managed"]["display_name"] == "Managed VM"
    assert by_key["i-bp1abc"]["display_name"] == "jumpbox-ecs"
    assert by_key["d-bp1disk"]["display_name"] == "块存储 (d-bp1disk)"
    assert by_key["dup-ext"]["name_status"] == "ambiguous"
    assert by_key["dup-ext"]["display_name"] == "dup-ext"
    last_call = client.request_json.await_args_list[-1]
    assert last_call.args == ("POST", "/bills/aggregate/search")
    assert last_call.kwargs["json_body"] == {"externalIds": ["i-bp1abc", "d-bp1disk", "dup-ext"]}


@pytest.mark.asyncio
async def test_cloud_entry_lookup_fetches_all_pages():
    """Paginate Spring-paged directory endpoints so cloud accounts beyond page 0 still resolve."""
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "10", "currency": "CNY", "billChartItems": [
            {"legend": "ce-page0", "totalAmount": "4"},
            {"legend": "ce-page1", "totalAmount": "6"},
        ]},
        {"content": [{"id": "ce-page0", "name": "Cloud-0"}], "totalPages": 2, "totalElements": 2, "last": False},
        {"content": [{"id": "ce-page1", "name": "Cloud-1"}], "totalPages": 2, "totalElements": 2, "last": True},
    ]))
    result = await query_billing_analysis(client, BillingQuery(group_field="cloudEntryId"))
    by_key = {row["group_key"]: row for row in result.rows}
    assert by_key["ce-page0"]["display_name"] == "Cloud-0"
    assert by_key["ce-page1"]["display_name"] == "Cloud-1"
    assert client.request_json.await_args_list[1].kwargs["params"] == {"page": 0, "size": 200}
    assert client.request_json.await_args_list[2].kwargs["params"] == {"page": 1, "size": 200}


@pytest.mark.asyncio
async def test_aggregate_bill_fallback_detects_cross_page_conflicts_and_skips_truncated():
    """Paginate aggregate-bill fallback completely; detect cross-page ambiguity and skip truncated responses."""
    # Cross-page conflict: page 0 has NameA, page 1 has NameB -> ambiguous
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "10", "currency": "CNY", "billChartItems": [{"legend": "ext-1", "totalAmount": "10"}]},
        {"content": []},
        {"content": [{"externalId": "ext-1", "externalName": "NameA"}], "totalPages": 2, "last": False},
        {"content": [{"externalId": "ext-1", "externalName": "NameB"}], "totalPages": 2, "last": True},
    ]))
    result = await query_billing_analysis(
        client,
        BillingQuery(category="TOP_SPEND", group_field="externalId", business_group_ids=["bg-1"]),
    )
    assert result.rows[0]["name_status"] == "ambiguous"
    assert client.request_json.await_args_list[2].kwargs["params"]["businessGroupIds"] == "bg-1"

    # Truncated beyond max_pages (5) -> refuse false uniqueness, leave unresolved
    truncated_pages = [
        {"content": [{"externalId": "ext-2", "externalName": "OnlySeenEarly"}], "totalPages": 10, "last": False}
        for _ in range(5)
    ]
    client2 = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"totalAmount": "10", "currency": "CNY", "billChartItems": [{"legend": "ext-2", "totalAmount": "10"}]},
        {"content": []},
        *truncated_pages,
    ]))
    result2 = await query_billing_analysis(client2, BillingQuery(category="TOP_SPEND", group_field="externalId"))
    assert result2.rows[0]["name_status"] == "unresolved"
    assert result2.rows[0]["display_name"] == "ext-2"


@pytest.mark.asyncio
async def test_default_aggregate_keeps_complete_distribution():
    """Default distribution requests retain all groups even when top_number is smaller."""
    client = SimpleNamespace(request_json=AsyncMock(return_value={
        "totalAmount": "3", "currency": "USD", "billChartItems": [
            {"legend": "001", "totalAmount": "1"}, {"legend": "002", "totalAmount": "2"},
        ],
    }))
    result = await query_billing_analysis(client, BillingQuery(group_field="externalName", top_number=1))
    assert result.summary["category"] == "COST_AGGREGATE"
    assert len(result.rows) == result.coverage.total == 2
    assert result.coverage.complete
    assert result.column_types == {"totalAmount": "decimal"}


@pytest.mark.asyncio
async def test_lookup_shared_deadline_covers_queue_and_aggregate_pages(monkeypatch):
    """Queued lookups and aggregate pages consume one deadline without resetting it."""
    from smartcmp_provider.operations import billing

    clock = [100.0]
    timeouts = []
    monkeypatch.setattr(billing, "monotonic", lambda: clock[0])

    async def wait_for(awaitable, timeout):
        timeouts.append(timeout)
        return await awaitable

    async def request(method, path, **kwargs):
        clock[0] += 1
        return [] if path == "/nodes/search" else {"content": [{"externalId": "0"}], "last": False}

    monkeypatch.setattr(billing.asyncio, "wait_for", wait_for)
    client = SimpleNamespace(request_json=AsyncMock(side_effect=request))
    assert await lookup_billing_names(client, "externalId", [str(i) for i in range(7)],
                                      bill_body={"requestStartTime": 1}, timeout_seconds=9) == []
    assert timeouts == list(range(9, 0, -1))
    assert [call.args[1] for call in client.request_json.await_args_list] == [
        *(["/nodes/search"] * 7), *(["/bills/aggregate/search"] * 2)]


@pytest.mark.asyncio
async def test_lookup_bounds_concurrency():
    """Allow at most five simultaneous requests while eventually resolving every key."""
    active = peak = 0

    async def request(method, path, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0)
            key = kwargs["params"]["queryValue"]
            return [{"id": key, "name": f"Name {key}"}]
        finally:
            active -= 1

    keys = [str(i) for i in range(12)]
    names = await lookup_billing_names(SimpleNamespace(request_json=request), "resourceId", keys)
    assert [item["id"] for item in names] == keys
    assert 1 < peak <= 5 and active == 0


@pytest.mark.asyncio
async def test_lookup_authentication_failure_cancels_siblings():
    """Authentication failure waits for cancellation of every in-flight sibling request."""
    started, cancelled = set(), set()
    ready = asyncio.Event()

    async def request(method, path, **kwargs):
        key = kwargs["params"]["queryValue"]
        started.add(key)
        if len(started) == 5:
            ready.set()
        if key == "0":
            await ready.wait()
            raise SmartCmpAuthenticationError("Expired credentials")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.add(key)
            raise

    with pytest.raises(SmartCmpAuthenticationError, match="Expired credentials"):
        await asyncio.wait_for(lookup_billing_names(
            SimpleNamespace(request_json=request), "resourceId", [str(i) for i in range(10)]), timeout=1)
    assert len(started) >= 5
    assert cancelled == started - {"0"}
