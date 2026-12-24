"""Runtime adapter wiring and private-snapshot boundaries for atomic query tools."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from smartcmp_provider.models.datasets import make_dataset

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("skill,handler,arguments", [
    ("billing", "query_billing_analysis", {"group_field": "ownerId", "top_number": 5}),
    ("resource-pool", "get_resource_pool_usage", {"sort_by": "storage"}),
    ("alarm", "summarize_alerts", {"days": None}),
    ("cost-optimization", "summarize_cost_recommendations", {"status": "ACTIVED"}),
])
async def test_domain_adapter_persists_snapshot_and_returns_only_preview(
    tmp_path, monkeypatch, isolated_provider_import_state, skill, handler, arguments,
):
    """All query adapters bind trusted scope and return a ten-row preview with a complete ref."""
    # Runtime object-action helpers are needed only by existing handlers in these modules.
    helper_name = {"alarm": "_alarm_object_actions", "cost-optimization": "_cost_object_actions"}.get(skill)
    if helper_name:
        attribute = "attach_alert_object_metadata" if skill == "alarm" else "attach_cost_object_metadata"
        monkeypatch.setitem(sys.modules, helper_name, SimpleNamespace(**{attribute: lambda value, **kwargs: value}))
    spec = importlib.util.spec_from_file_location("dataset_test_" + skill.replace("-", "_"), ROOT / "skills" / skill / "scripts/adapter.py")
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
    assert len(result["preview"]) == 10
    assert result["coverage"]["fetched"] == 15
    assert str(tmp_path) not in json.dumps(result)
    snapshot = _dataset_adapter.dataset_store(ctx).read(result["dataset_ref"])
    assert len(snapshot.rows) == 15
    assert snapshot.column_types == {"Row": "integer"}
    if skill == "billing":
        assert operation.await_args.args[2].category == "COST_AGGREGATE"
    internal = json.loads(result["_internal"])
    assert internal["dataset_ref"] == result["dataset_ref"]
    assert internal["provider_instance_ref"] == "smartcmp.instance"
    assert "rows" not in internal
    ctx.deps.session_key = ""
    rejected = await getattr(module, handler)(ctx, **arguments)
    assert not rejected["success"] and "session_key" in rejected["error"]
    operation.assert_awaited_once()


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
    path = tmp_path / "users/user/work_dir" / result["download_path"]
    assert path.read_text(encoding="utf-8-sig").splitlines() == ["Usage,Review", "0.25,Checked"]
    assert Path(str(path) + ".metadata.json").exists()
    for invalid in ({"columns": []}, {"column_labels": {"used": "total"}},
                    {"extra_columns": [{"name": "bad", "op": "constant", "value": "x", "unknown": True}]}):
        rejected = await module.export_custom_report(ctx, "Invalid", dataset_refs=[{"dataset_ref": ref, **invalid}])
        assert not rejected["success"] and rejected["error"]
