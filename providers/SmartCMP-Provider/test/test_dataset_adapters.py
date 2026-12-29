"""Runtime adapter wiring and private-snapshot boundaries for atomic query tools."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import quote

import pytest

from smartcmp_provider.models.datasets import make_dataset

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["empty_columns", "business_first", "ids_only", "empty_rows", "preview_only"])
async def test_preview_readability_preserves_snapshot(tmp_path, monkeypatch, isolated_provider_import_state, case):
    """Filter and limit only Markdown columns while preserving all raw snapshot values."""
    spec = importlib.util.spec_from_file_location("preview_report_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter
    from smartcmp_provider.domain.reports import _label, _markdown_cell

    ids = ["id", "ownerIds", "cloudEntryId", "groupId", "businessGroupId", "resourceBundleId",
           "group_field", "name_status", "owner_id", "owner_ids"]
    if case == "empty_columns":
        rows = [{"resourceBundleId": None, "resourceBundleName": " \t", "count": 0, "ratio": 0.0,
                 "enabled": False, "name": "Pool"},
                {"resourceBundleId": " ", "resourceBundleName": None, "count": 0, "ratio": 0.0,
                 "enabled": False, "name": "Pool"}]
        expected = ["count", "ratio", "enabled", "name"]
    elif case == "business_first":
        rows = [{**dict.fromkeys(ids, "internal"), **{f"metric_{i}": i for i in range(10)}}]
        expected = [f"metric_{i}" for i in range(8)]
    elif case == "ids_only":
        rows = [dict.fromkeys(ids, "internal")]
        expected = ids[:8]
    elif case == "preview_only":
        rows = [{"name": "Pool", "late": None} for _ in range(10)] + [{"name": "Last", "late": "Kept"}]
        expected = ["name"]
    else:
        rows, expected = [], []
    columns = list(rows[0]) if rows else ["name", "count"]
    dataset = make_dataset("Preview", "query", rows, columns=columns, query_params={},
                           total=len(rows), complete=True)
    original = dataset.model_dump(mode="json")
    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path)))
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance"), trace_id="trace"))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", AsyncMock(return_value=(dataset, request)))
    result = await _dataset_adapter.execute_dataset(ctx, None, None)
    assert "Available columns: " + ", ".join(columns) in result["output"]
    table = [line for line in result["output"].splitlines() if line.startswith("| ")]
    if expected:
        assert table[0] == "| " + " | ".join(_markdown_cell(_label(key)) for key in expected) + " |"
        assert len(table[0].split("|")) - 2 <= 8
        assert table[2] == "| " + " | ".join(_markdown_cell(rows[0][key]) for key in expected) + " |"
    else:
        assert not table
    assert "preview" not in result
    assert "summary" not in result
    assert "coverage" not in result
    assert json.loads(result["_internal"])["coverage"] == dataset.coverage.model_dump(mode="json")
    assert _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"]).model_dump(mode="json") == original
    assert dataset.model_dump(mode="json") == original


@pytest.mark.asyncio
@pytest.mark.parametrize("handler,arguments", [
    ("query_billing_analysis", {"group_field": "ownerId", "top_number": 5}),
    ("get_resource_pool_usage", {"sort_by": "storage"}),
    ("summarize_alerts", {"days": None}),
    ("summarize_cost_recommendations", {"status": "ACTIVED"}),
    ("summarize_cost_recommendations", {"status": ""}),
    ("query_builtin_report", {"report_id": "ippool"}),
])
async def test_domain_adapter_persists_snapshot_and_returns_only_preview(
    tmp_path, monkeypatch, isolated_provider_import_state, handler, arguments,
):
    """All query adapters bind trusted scope and return a ten-row preview with a complete ref."""
    spec = importlib.util.spec_from_file_location("dataset_test_report", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter
    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path)))
    dataset = make_dataset("Query result", "smartcmp_" + handler, [{"Row": i} for i in range(15)],
                           query_params={}, total=15, complete=True, column_types={"Row": "integer"})
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance"), trace_id="trace"))
    operation = AsyncMock(return_value=(dataset, request))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", operation)
    result = await getattr(module, handler)(ctx, **arguments)
    assert result["success"]
    assert "preview" not in result
    assert "summary" not in result
    assert "coverage" not in result
    assert json.loads(result["_internal"])["coverage"] == dataset.coverage.model_dump(mode="json")
    assert len([line for line in result["output"].splitlines() if line.startswith("| ")]) == 12
    assert str(tmp_path) not in json.dumps(result)
    snapshot = _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"])
    assert len(snapshot.rows) == 15
    assert snapshot.column_types == {"Row": "integer"}
    if handler == "query_billing_analysis":
        assert operation.await_args.args[2].category == "COST_AGGREGATE"
    if handler == "summarize_cost_recommendations" and arguments["status"] == "":
        assert "status" not in operation.await_args.args[2].filters
    internal = json.loads(result["_internal"])
    assert internal["dataset_ref"] == result["dataset_ref"]
    assert internal["provider_instance_ref"] == "smartcmp.instance"
    assert "rows" not in internal
    ctx.deps.session_key = ""
    rejected = await getattr(module, handler)(ctx, **arguments)
    assert not rejected["success"] and "session_key" in rejected["error"]
    operation.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("currency,unit", [("USD|<coin>", "GB\n/hour"), ("", ""), (None, None)])
async def test_preview_currency_and_unit(tmp_path, monkeypatch, isolated_provider_import_state, currency, unit):
    """Show escaped non-empty currency and unit only in the compact output, retaining snapshot metadata."""
    spec = importlib.util.spec_from_file_location("unit_report_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter
    from smartcmp_provider.domain.reports import _markdown_cell

    dataset = make_dataset("Usage", "query", [{"name": "Pool"}], query_params={}, total=1,
                           complete=True, currency=currency, unit=unit)
    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path)))
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance"), trace_id="trace"))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", AsyncMock(return_value=(dataset, request)))
    result = await _dataset_adapter.execute_dataset(ctx, None, None)
    for label, value in (("Currency", currency), ("Unit", unit)):
        if value:
            assert f"- {label}: {_markdown_cell(value)}" in result["output"].splitlines()
        else:
            assert f"- {label}:" not in result["output"]
        assert label.lower() not in result
    assert _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"]) == dataset


@pytest.mark.asyncio
async def test_report_adapter_transforms_dataset_and_returns_validation_errors(
    tmp_path, isolated_provider_import_state,
):
    """Pass declarative options through the adapter and normalize invalid-column errors."""
    spec = importlib.util.spec_from_file_location("report_dataset_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter
    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path)))
    dataset = make_dataset("Data", "query", [{"id": "hidden", "used": "1", "total": "4"}],
                           query_params={}, total=1, complete=True)
    ref = _dataset_adapter.dataset_store(ctx).save(dataset)
    options = {"dataset_ref": ref, "columns": ["share", "note"],
        "column_labels": {"share": "Usage", "note": "Review"}, "extra_columns": [
            {"name": "share", "op": "ratio", "left": "used", "right": "total"},
            {"name": "note", "op": "constant", "value": "Checked"}]}
    result = await module.export_custom_report(ctx, "Usage report", output_format="csv", dataset_refs=[options])
    assert result["success"]
    csv_name, metadata_name = result["download_path"]
    assert result["download_path"] == [csv_name, csv_name + ".metadata.json"]
    assert all(Path(name).name == name for name in result["download_path"])
    assert result["output"] == result["output"].rstrip()
    path = tmp_path / "users/user/work_dir" / csv_name
    assert path.read_text(encoding="utf-8-sig").splitlines() == ["Usage,Review", "0.25,Checked"]
    assert (path.parent / metadata_name).is_file()
    for invalid in ({"columns": []}, {"column_labels": {"used": "total"}},
                    {"extra_columns": [{"name": "bad", "op": "constant", "value": "x", "unknown": True}]}):
        rejected = await module.export_custom_report(ctx, "Invalid", dataset_refs=[{"dataset_ref": ref, **invalid}])
        assert not rejected["success"] and rejected["error"]


@pytest.mark.asyncio
async def test_preview_formats_percentage_columns_without_mutating_snapshot(
    tmp_path, monkeypatch, isolated_provider_import_state,
):
    """Render percentage-typed preview cells as percentages while preserving raw stored ratios."""
    spec = importlib.util.spec_from_file_location("pct_preview_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter

    rows = [
        {"name": "PoolA", "ratio": 0.7773645445927222, "count": 10},
        {"name": "PoolB", "ratio": 0.0, "count": 0},
        {"name": "PoolC", "ratio": None, "count": 1},
    ]
    dataset = make_dataset(
        "Usage", "query", rows, columns=["name", "ratio", "count"], query_params={},
        total=3, complete=True, column_types={"ratio": "percentage", "count": "integer"},
    )
    ctx = SimpleNamespace(deps=SimpleNamespace(
        user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path),
    ))
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance"), trace_id="trace"))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", AsyncMock(return_value=(dataset, request)))
    result = await _dataset_adapter.execute_dataset(ctx, None, None)
    table = [line for line in result["output"].splitlines() if line.startswith("| ")]
    assert table[2] == "| PoolA | 77.74% | 10 |"
    assert table[3] == "| PoolB | 0.00% | 0 |"
    assert table[4] == "| PoolC | Unknown | 1 |"
    assert "preview" not in result
    assert "summary" not in result
    assert "coverage" not in result
    assert json.loads(result["_internal"])["coverage"] == dataset.coverage.model_dump(mode="json")
    assert _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"]).rows[0]["ratio"] == 0.7773645445927222


@pytest.mark.asyncio
async def test_preview_omits_technical_and_superseded_id_columns(
    tmp_path, monkeypatch, isolated_provider_import_state,
):
    """Hide raw IDs and columns superseded by *Name in preview while retaining them in the snapshot."""
    spec = importlib.util.spec_from_file_location("id_hide_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter

    rows = [{
        "group_field": "externalId",
        "group_key": "i-123",
        "display_name": "prod-web-01",
        "name_status": "resolved",
        "updatedBy": "uuid-admin",
        "updatedByName": "Admin",
        "totalAmount": 99.5,
    }]
    dataset = make_dataset("Billing", "query", rows, query_params={}, total=1, complete=True)
    ctx = SimpleNamespace(deps=SimpleNamespace(
        user_info=SimpleNamespace(user_id="user", tenant_id="tenant"),
        session_key="session", extra={"provider_instance_name": "instance"},
        session_manager=SimpleNamespace(workspace_path=tmp_path),
    ))
    request = SimpleNamespace(context=SimpleNamespace(instance=SimpleNamespace(name="instance"), trace_id="trace"))
    monkeypatch.setattr(_dataset_adapter, "execute_with_request", AsyncMock(return_value=(dataset, request)))
    result = await _dataset_adapter.execute_dataset(ctx, None, None)
    table = [line for line in result["output"].splitlines() if line.startswith("| ")]
    assert table[0] == "| Display name | Updated by name | Total amount |"
    assert table[2] == "| prod-web-01 | Admin | 99.5 |"
    assert "preview" not in result
    assert "summary" not in result
    assert "coverage" not in result
    assert json.loads(result["_internal"])["coverage"] == dataset.coverage.model_dump(mode="json")
    assert "uuid-admin" not in json.dumps(result)
    assert "i-123" not in json.dumps(result)
    snapshot = _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"])
    assert "group_key" in snapshot.columns
    assert snapshot.rows == rows


@pytest.mark.asyncio
async def test_enrich_dataset_entity_names_resolves_missing_and_skips_populated():
    """Populate missing companion *Name columns generically without extra calls when already populated."""
    from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names

    already_named = make_dataset(
        "Named", "query",
        [{"cloudEntryId": "ce-1", "cloudEntryName": "Aliyun"}],
        query_params={}, total=1, complete=True,
    )
    noop_client = SimpleNamespace(request_json=AsyncMock())
    unchanged = await enrich_dataset_entity_names(noop_client, already_named)
    assert unchanged.rows == already_named.rows
    noop_client.request_json.assert_not_awaited()

    unnamed = make_dataset(
        "Alerts", "query",
        [{"id": "a1", "cloudEntryId": "ce-1", "ownerIds": "u1,u2", "severity": "HIGH"}],
        query_params={}, total=1, complete=True,
    )
    client = SimpleNamespace(request_json=AsyncMock(side_effect=[
        [{"id": "ce-1", "name": "Aliyun-Prod"}],
        [{"id": "u1", "name": "Alice"}, {"id": "u2", "name": "Bob"}],
    ]))
    enriched = await enrich_dataset_entity_names(client, unnamed)
    assert enriched.columns == ["id", "cloudEntryId", "cloudEntryName", "ownerIds", "ownerName", "severity"]
    assert enriched.rows[0]["cloudEntryName"] == "Aliyun-Prod"
    assert enriched.rows[0]["ownerName"] == "Alice, Bob"


@pytest.mark.asyncio
async def test_enrich_dataset_respects_50_column_cap_and_timeout(tmp_path):
    """Never exceed Dataset's 50-column limit and degrade gracefully on directory timeout."""
    from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names
    from smartcmp_provider.services.dataset_store import DatasetScope, DatasetStore

    # 49 -> 50 columns succeeds and round-trips through DatasetStore
    row49 = {"cloudEntryId": "ce-1", **{f"c{i}": i for i in range(48)}}
    ds49 = make_dataset("Wide49", "query", [row49], query_params={}, total=1, complete=True)
    c49 = SimpleNamespace(request_json=AsyncMock(return_value=[{"id": "ce-1", "name": "Aliyun"}]))
    out49 = await enrich_dataset_entity_names(c49, ds49)
    assert len(out49.columns) == 50 and "cloudEntryName" in out49.columns
    store = DatasetStore(tmp_path, DatasetScope("u", "t", "i", "s"))
    assert len(store.read(store.save(out49)).columns) == 50

    # 50 -> stays 50 (no invalid 51-column snapshot!)
    row50 = {"cloudEntryId": "ce-1", **{f"c{i}": i for i in range(49)}}
    ds50 = make_dataset("Wide50", "query", [row50], query_params={}, total=1, complete=True)
    c50 = SimpleNamespace(request_json=AsyncMock(return_value=[{"id": "ce-1", "name": "Aliyun"}]))
    out50 = await enrich_dataset_entity_names(c50, ds50)
    assert len(out50.columns) == 50 and "cloudEntryName" not in out50.columns
    assert len(store.read(store.save(out50)).columns) == 50

    # Timeout degrades cleanly while keeping original data
    async def slow_get(*args, **kwargs):
        raise TimeoutError()

    ds_to = make_dataset("Slow", "query", [{"cloudEntryId": "ce-1", "val": 1}], query_params={}, total=1, complete=True)
    out_to = await enrich_dataset_entity_names(SimpleNamespace(request_json=slow_get), ds_to, timeout_seconds=0.1)
    assert out_to.rows == ds_to.rows and "cloudEntryName" not in out_to.columns


def test_trusted_work_dir_rejects_trailing_dot(tmp_path, isolated_provider_import_state):
    """Reject trailing dots before Windows can collapse distinct user directories."""
    spec = importlib.util.spec_from_file_location("trailing_dot_report_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter

    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id="alice."),
        session_manager=SimpleNamespace(workspace_path=tmp_path)))
    with pytest.raises(ValueError, match="user ID"):
        _dataset_adapter.trusted_work_dir(ctx)
    assert not (tmp_path / "users").exists()


@pytest.mark.parametrize("user_id", ["alice@example.com", "auth0|123"])
def test_trusted_work_dir_quotes_identity_and_rejects_conflict_before_mkdir(
    tmp_path, monkeypatch, isolated_provider_import_state, user_id,
):
    """Match Core identity quoting and reject conflicting paths before filesystem writes."""
    spec = importlib.util.spec_from_file_location("identity_report_adapter", ROOT / "skills/report/scripts/adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import _dataset_adapter

    ctx = SimpleNamespace(deps=SimpleNamespace(user_info=SimpleNamespace(user_id=user_id),
        session_manager=SimpleNamespace(workspace_path=tmp_path), extra={"work_dir": str(tmp_path / "wrong")}))
    with monkeypatch.context() as patch:
        mkdir = Mock(side_effect=AssertionError("mkdir must not run"))
        patch.setattr(Path, "mkdir", mkdir)
        with pytest.raises(ValueError, match="conflicts"):
            _dataset_adapter.trusted_work_dir(ctx)
        mkdir.assert_not_called()
    ctx.deps.extra = {}
    expected = tmp_path.resolve() / "users" / quote(user_id, safe="-._~") / "work_dir"
    assert _dataset_adapter.trusted_work_dir(ctx) == expected
    assert expected.is_dir()
