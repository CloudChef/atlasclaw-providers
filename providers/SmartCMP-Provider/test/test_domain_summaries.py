"""Capacity, alert, and savings summaries with bounded pagination evidence."""

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from smartcmp_provider.domain.resource_pools import normalize_pool_usage
from smartcmp_provider.models.resource_pools import ResourcePoolUsageQuery
from smartcmp_provider.errors import SmartCmpAuthenticationError, SmartCmpPermissionError, SmartCmpUpstreamError
from smartcmp_provider.models.cost import CostListQuery, CurrencyEvidenceResult
from smartcmp_provider.models.datasets import make_dataset
from smartcmp_provider.services import alarms, cost_optimization
from smartcmp_provider.services import entity_enrichment
from smartcmp_provider.services.dataset_collection import collect_pages
from smartcmp_provider.services.resource_pools import get_resource_pool_usage


@pytest.mark.parametrize("sort_by", ["cpu", "storage"])
def test_empty_placeholder_resource_pools(sort_by):
    """Backend empty placeholders contribute neither pools nor status counts."""
    placeholder = {"id": "", "name": "  ", "cloudEntryName": None,
                   "storageTotal": 0, "storageUsed": "0", "storageUsedPercentage": None,
                   "cpuUsedPercentage": 0, "memoryUsedPercentage": " ",
                   "serverNumberUsedPercentage": "0.0"}
    summary, rows = normalize_pool_usage([placeholder, {}], ResourcePoolUsageQuery(sort_by=sort_by))
    assert rows == []
    assert summary == {"resource_pool_count": 0, "status_metric": sort_by,
                       "critical": 0, "warning": 0, "normal": 0, "unknown": 0}


@pytest.mark.parametrize("total", [0, -1, 2147483647, 2147483648, None])
def test_storage_invalid_total_is_unknown(total):
    """Unknown/unlimited storage never falls back to a seemingly valid percentage."""
    summary, rows = normalize_pool_usage([{"storageTotal": total, "storageUsed": 0, "storageUsedPercentage": 0.8}], ResourcePoolUsageQuery())
    assert rows[0]["storageUsedPercentage"] is None and summary["unknown"] == 1


def test_ratios_zero_thresholds_and_sorting():
    """Use 0..1 ratios and keep valid zero; sort/status follow the selected metric."""
    summary, rows = normalize_pool_usage([
        {"id": "zero", "storageTotal": 100, "storageUsed": 0, "cpuUsedPercentage": 0},
        {"id": "high", "storageTotal": 100, "storageUsed": 91, "cpuUsedPercentage": 0.85, "cloudEntryName": "VMware"},
        {"id": "warning", "storageUsedPercentage": 0.8, "cpuUsedPercentage": 0.95},
    ], ResourcePoolUsageQuery(sort_by="cpu"))
    assert [row["id"] for row in rows] == ["warning", "high", "zero"]
    assert rows[1]["storageUsedPercentage"] == 0.91 and rows[1]["cloudEntryName"] == "VMware"
    assert rows[2]["storageUsedPercentage"] == 0
    assert (summary["critical"], summary["warning"], summary["normal"]) == (1, 1, 1)
    with pytest.raises(ValueError):
        ResourcePoolUsageQuery(warning_threshold=90, critical_threshold=80)


@pytest.mark.asyncio
async def test_pool_endpoint_and_dataset():
    """Capacity reads use the native relative path exactly once."""
    client = SimpleNamespace(request_json=AsyncMock(return_value=[{"id": "pool", "storageUsedPercentage": 0.5}]))
    result = await get_resource_pool_usage(client, ResourcePoolUsageQuery())
    client.request_json.assert_awaited_once_with("GET", "/stats/resource-bundles/usage")
    assert result.coverage.complete and result.source_tool == "smartcmp_get_resource_pool_usage"
    assert result.column_types == {
        "storageTotal": "decimal", "storageUsed": "decimal", "storageUsedPercentage": "percentage",
        "cpuUsedPercentage": "percentage", "memoryUsedPercentage": "percentage",
        "serverNumberUsedPercentage": "percentage",
    }


@pytest.mark.asyncio
async def test_alert_identity_defaults_and_explicit_days(monkeypatch):
    """Default queries have no cutoff; typed entity IDs deduplicate without merging types."""
    operation = AsyncMock(return_value=SimpleNamespace(total=4, items=[
        {"id": "a", "targetEntityType": "VM", "targetEntityId": "1", "level": 0},
        {"id": "b", "targetEntityType": "VM", "targetEntityId": "1", "level": 2},
        {"id": "c", "targetEntityType": "DB", "targetEntityId": "1", "level": 2},
        {"id": "d", "level": 1},
    ]))
    monkeypatch.setattr(alarms, "list_alarms", operation)
    result = await alarms.summarize_alerts(None, {})
    filters = operation.await_args.args[1].filters
    assert filters["page"] == 1 and filters["size"] == 50
    assert filters["status"] == ["ALERT_FIRING", "ALERT_MUTED"]
    assert "triggerAtMin" not in filters
    assert result.summary["alert_count"] == 4
    assert result.summary["distinct_affected_entity_count"] == 2
    assert result.summary["unknown_entity_alert_count"] == 1
    assert result.summary["severity_breakdown"] == {"0": 1, "2": 2, "1": 1}
    await alarms.summarize_alerts(None, {"days": 7})
    assert "triggerAtMin" in operation.await_args.args[1].filters


@pytest.mark.asyncio
async def test_cost_zero_based_pagination_and_savings(monkeypatch):
    """Start cost paging at zero and annualize known monthly amounts with decimal precision."""
    operation = AsyncMock(side_effect=[
        SimpleNamespace(total=51, items=[{"id": str(i), "monthlySaving": "0.1", "policyId": "p", "savingOperationType": "resize"} for i in range(50)]),
        SimpleNamespace(total=51, items=[{"id": "missing", "monthlySaving": None}]),
    ])
    monkeypatch.setattr(cost_optimization, "list_cost_violations", operation)
    evidence = AsyncMock(return_value=CurrencyEvidenceResult(code="USD", symbol="$"))
    monkeypatch.setattr(cost_optimization, "get_currency_evidence", evidence)
    result = await cost_optimization.summarize_cost_recommendations(None, CostListQuery())
    assert result.currency == "$"
    evidence.assert_awaited_once_with(None)
    assert result.column_types["monthlySaving"] == "decimal"
    assert result.column_types["count"] == "integer"
    assert [call.args[1].page for call in operation.await_args_list] == [0, 1]
    assert result.summary["potential_monthly_savings"] == Decimal("5.0")
    assert result.summary["potential_annual_savings"] == Decimal("60.0")
    assert result.summary["unknown_saving_count"] == 1
    assert result.summary["breakdown"][0]["count"] == 50
    assert result.coverage.complete and result.coverage.fetched == 51


@pytest.mark.asyncio
async def test_collection_cap_repeated_pages_and_early_end():
    """Report bounded or inconsistent source collection as partial instead of complete."""
    async def page(index):
        return SimpleNamespace(total=2000, items=[{"id": f"{index}-{i}"} for i in range(50)])
    rows, total, complete, reason = await collect_pages(page, start_page=0)
    assert len(rows) == 1000 and total == 2000 and not complete and "limit" in reason
    repeated = AsyncMock(return_value=SimpleNamespace(total=100, items=[{"id": str(i)} for i in range(50)]))
    rows, _, complete, reason = await collect_pages(repeated, start_page=1)
    assert len(rows) == 50 and not complete and "Repeated" in reason
    early = AsyncMock(return_value=SimpleNamespace(total=10, items=[]))
    assert (await collect_pages(early, start_page=1))[2] is False


@pytest.mark.asyncio
async def test_collection_timeout_preserves_prior_pages():
    """Timeouts leave already-collected evidence available with explicit partial coverage."""
    source = AsyncMock(side_effect=[SimpleNamespace(total=100, items=[{"id": str(i)} for i in range(50)]), TimeoutError()])
    rows, total, complete, reason = await collect_pages(source, start_page=0)
    assert len(rows) == 50 and total == 100 and not complete and "budget" in reason


@pytest.mark.asyncio
@pytest.mark.parametrize("second_total", [None, 51])
async def test_collection_retains_initial_total_and_detects_drift(second_total):
    """A missing or changed later total cannot turn an incomplete scan into a complete snapshot."""
    source = AsyncMock(side_effect=[
        SimpleNamespace(total=100, items=[{"id": str(i)} for i in range(50)]),
        SimpleNamespace(total=second_total, items=[{"id": "last"}]),
    ])
    rows, total, complete, reason = await collect_pages(source, start_page=0)
    assert len(rows) == 51 and total == (100 if second_total is None else 51)
    assert not complete and reason


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence,expected", [
    (CurrencyEvidenceResult(code="EUR", symbol="EUR"), "EUR"),
    (CurrencyEvidenceResult(code="USD"), "USD"),
    (CurrencyEvidenceResult(), None),
])
async def test_cost_currency_evidence(monkeypatch, evidence, expected):
    """Use verified currency evidence without inventing a currency for missing settings."""
    monkeypatch.setattr(cost_optimization, "list_cost_violations",
                        AsyncMock(return_value=SimpleNamespace(total=0, items=[])))
    lookup = AsyncMock(return_value=evidence)
    monkeypatch.setattr(cost_optimization, "get_currency_evidence", lookup)
    client = object()
    result = await cost_optimization.summarize_cost_recommendations(client, CostListQuery())
    assert result.currency == expected
    lookup.assert_awaited_once_with(client)


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [SmartCmpAuthenticationError, SmartCmpPermissionError, SmartCmpUpstreamError])
async def test_cost_currency_errors(monkeypatch, error_type):
    """Propagate authentication failure and leave optional currency unknown on other errors."""
    monkeypatch.setattr(cost_optimization, "list_cost_violations",
                        AsyncMock(return_value=SimpleNamespace(total=0, items=[])))
    monkeypatch.setattr(cost_optimization, "get_currency_evidence",
                        AsyncMock(side_effect=error_type("Currency unavailable.")))
    if error_type is SmartCmpAuthenticationError:
        with pytest.raises(SmartCmpAuthenticationError):
            await cost_optimization.summarize_cost_recommendations(None, CostListQuery())
    else:
        result = await cost_optimization.summarize_cost_recommendations(None, CostListQuery())
        assert result.currency is None


@pytest.mark.asyncio
async def test_cost_breakdown_groups_by_policy_id_without_merging_same_names(monkeypatch):
    """Group strictly by policyId; cross-op conflicts or missing names fall back to policyId."""
    operation = AsyncMock(return_value=SimpleNamespace(total=7, items=[
        {"id": "1", "policyId": "p1", "policyName": "Idle VM", "savingOperationType": "stop", "monthlySaving": "10"},
        {"id": "2", "policyId": "p2", "policyName": "Idle VM", "savingOperationType": "stop", "monthlySaving": "20"},
        {"id": "3", "policyId": "p3", "policyName": "NameA", "savingOperationType": "stop", "monthlySaving": "5"},
        {"id": "4", "policyId": "p3", "policyName": "NameB", "savingOperationType": "resize", "monthlySaving": "5"},
        {"id": "5", "policyId": "p4", "policyName": "Valid", "savingOperationType": "stop", "monthlySaving": "3"},
        {"id": "6", "policyId": "p4", "policyName": None, "savingOperationType": "stop", "monthlySaving": "2"},
        {"id": "7", "policyId": "p5", "policyName": "Exact", "savingOperationType": "stop", "monthlySaving": "1"},
        {"id": "8", "policyId": "p5", "policyName": " Exact ", "savingOperationType": "stop", "monthlySaving": "1"},
        {"id": "9", "policyId": None, "policyName": "NoId", "savingOperationType": "stop", "monthlySaving": "1"},
    ]))
    monkeypatch.setattr(cost_optimization, "list_cost_violations", operation)
    monkeypatch.setattr(cost_optimization, "get_currency_evidence",
                        AsyncMock(return_value=CurrencyEvidenceResult(code="CNY", symbol="¥")))
    result = await cost_optimization.summarize_cost_recommendations(None, CostListQuery())
    breakdown = result.summary["breakdown"]
    assert [(b["policy"], b["type"], b["count"], b["monthly_saving"]) for b in breakdown] == [
        ("Idle VM", "stop", 1, Decimal("10")),
        ("Idle VM", "stop", 1, Decimal("20")),
        ("p3", "stop", 1, Decimal("5")),
        ("p3", "resize", 1, Decimal("5")),
        ("p4", "stop", 2, Decimal("5")),
        ("p5", "stop", 2, Decimal("2")),
        ("unknown", "stop", 1, Decimal("1")),
    ]


def test_pool_overallocation_and_exact_warning_boundary():
    """Keep overallocated ratios and compare exact decimal percentage boundaries."""
    summary, rows = normalize_pool_usage([
        {"id": "boundary", "storageUsed": Decimal("57"), "storageTotal": Decimal("100")},
        {"id": "over", "storageUsed": 120, "storageTotal": 100},
    ], ResourcePoolUsageQuery(sort_by="storage", warning_threshold=57))
    assert [(row["id"], row["storageUsedPercentage"], row["status"]) for row in rows] == [
        ("over", 1.2, "critical"), ("boundary", 0.57, "warning")]
    assert summary["critical"] == summary["warning"] == 1


@pytest.mark.asyncio
async def test_alert_summary_strips_operations_without_mutating_source(monkeypatch):
    """Remove operational payloads from snapshots while preserving upstream dictionaries."""
    from copy import deepcopy

    items = [{"id": "alert", "level": 1, "available_operations": [{"name": "delete"}]}]
    original = deepcopy(items)
    monkeypatch.setattr(alarms, "list_alarms", AsyncMock(return_value=SimpleNamespace(total=1, items=items)))
    result = await alarms.summarize_alerts(None, {})
    assert "available_operations" not in result.columns
    assert all("available_operations" not in row for row in result.rows)
    assert items == original


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["totalPages", "totalElements"])
@pytest.mark.parametrize("value", [False, True])
async def test_directory_ignores_boolean_pagination(field, value):
    """Boolean totals cannot terminate a directory scan before its final page."""
    from smartcmp_provider.services.entity_enrichment import fetch_directory_items

    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        {"content": [{"id": "first"}], field: value, "last": False},
        {"content": [{"id": "second"}], "last": True},
    ]))
    items, complete = await fetch_directory_items(client, "/cloudentries")
    assert complete and [item["id"] for item in items] == ["first", "second"]
    assert [call.kwargs["params"]["page"] for call in client.request_json.await_args_list] == [0, 1]


@pytest.mark.asyncio
async def test_empty_nonfinal_directory_page_is_incomplete():
    """An empty page explicitly marked nonfinal cannot establish complete coverage."""
    from smartcmp_provider.services.entity_enrichment import fetch_directory_items

    client = SimpleNamespace(request_json=AsyncMock(return_value={"content": [], "last": False}))
    assert await fetch_directory_items(client, "/cloudentries") == ([], False)
    client.request_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_enrichment_at_column_cap_fills_existing_name_only():
    """Skip a new-column directory but still fill an existing blank companion name."""
    from smartcmp_provider.models.datasets import make_dataset
    from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names

    row = {"cloudEntryId": "cloud", "ownerId": "owner", "ownerName": " ",
           **{f"c{i}": i for i in range(47)}}
    dataset = make_dataset("Wide", "query", [row], query_params={}, total=1, complete=True)
    client = SimpleNamespace(request_json=AsyncMock(return_value=[{"id": "owner", "name": "Alice"}]))
    result = await enrich_dataset_entity_names(client, dataset)
    assert len(result.columns) == 50 and "cloudEntryName" not in result.columns
    assert result.rows[0]["ownerName"] == "Alice"
    assert dataset.rows[0]["ownerName"] == " "
    client.request_json.assert_awaited_once_with("GET", "/stats/reports/queryUsers")


@pytest.mark.asyncio
async def test_enrichment_fetches_unique_endpoints_concurrently(monkeypatch):
    """Synchronize independent lookups and share one users fetch across multiple specs."""
    cloud_started, users_started = asyncio.Event(), asyncio.Event()
    calls = []
    deadlines = []

    async def fetch(client, endpoint, *, max_items, deadline):
        calls.append(endpoint)
        deadlines.append(deadline)
        if endpoint == "/cloudentries":
            cloud_started.set()
            await users_started.wait()
            return [{"id": "cloud", "name": "Cloud"}], True
        users_started.set()
        await cloud_started.wait()
        return [{"id": "user", "name": "Alice"}], True

    monkeypatch.setattr(entity_enrichment, "fetch_directory_items", fetch)
    dataset = make_dataset("Names", "query", [{"cloudEntryId": "cloud", "ownerId": "user", "createdBy": "user"}],
                           query_params={}, total=1, complete=True)
    result = await asyncio.wait_for(entity_enrichment.enrich_dataset_entity_names(None, dataset), timeout=2)
    assert calls == ["/cloudentries", "/stats/reports/queryUsers"]
    assert len(set(deadlines)) == 1
    assert result.columns == ["cloudEntryId", "cloudEntryName", "ownerId", "ownerName", "createdBy", "createdByName"]
    assert result.rows == [{"cloudEntryId": "cloud", "cloudEntryName": "Cloud", "ownerId": "user",
                            "ownerName": "Alice", "createdBy": "user", "createdByName": "Alice"}]


@pytest.mark.asyncio
async def test_enrichment_endpoint_timeout_preserves_sibling_result(monkeypatch):
    """An optional directory timeout does not discard a successful sibling lookup."""
    async def fetch(client, endpoint, **kwargs):
        if endpoint == "/cloudentries":
            raise TimeoutError()
        return [{"id": "user", "name": "Alice"}], True

    monkeypatch.setattr(entity_enrichment, "fetch_directory_items", fetch)
    dataset = make_dataset("Names", "query", [{"cloudEntryId": "cloud", "ownerId": "user"}],
                           query_params={}, total=1, complete=True)
    result = await entity_enrichment.enrich_dataset_entity_names(None, dataset)
    assert result.columns == ["cloudEntryId", "ownerId", "ownerName"]
    assert result.rows == [{"cloudEntryId": "cloud", "ownerId": "user", "ownerName": "Alice"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["authentication", "cancellation"])
async def test_enrichment_cancels_and_awaits_siblings(monkeypatch, failure):
    """Propagate authentication or caller cancellation only after sibling cleanup completes."""
    started = {endpoint: asyncio.Event() for endpoint in ("/cloudentries", "/stats/reports/queryUsers")}
    cancelled = set()
    cleaned = set()
    tasks = []
    error = SmartCmpAuthenticationError("Session expired.")

    async def fetch(client, endpoint, **kwargs):
        tasks.append(asyncio.current_task())
        started[endpoint].set()
        if failure == "authentication" and endpoint == "/cloudentries":
            await started["/stats/reports/queryUsers"].wait()
            raise error
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.add(endpoint)
            raise
        finally:
            await asyncio.sleep(0)
            cleaned.add(endpoint)

    monkeypatch.setattr(entity_enrichment, "fetch_directory_items", fetch)
    dataset = make_dataset("Names", "query", [{"cloudEntryId": "cloud", "ownerId": "user"}],
                           query_params={}, total=1, complete=True)
    operation = asyncio.create_task(entity_enrichment.enrich_dataset_entity_names(None, dataset))
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), timeout=2)
        if failure == "cancellation":
            operation.cancel("Caller cancelled")
            with pytest.raises(asyncio.CancelledError, match="Caller cancelled"):
                await asyncio.wait_for(operation, timeout=2)
            expected = set(started)
        else:
            with pytest.raises(SmartCmpAuthenticationError) as caught:
                await asyncio.wait_for(operation, timeout=2)
            assert caught.value is error
            expected = {"/stats/reports/queryUsers"}
        assert cancelled == cleaned == expected
        assert len(tasks) == 2 and all(task.done() for task in tasks)
    finally:
        operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
