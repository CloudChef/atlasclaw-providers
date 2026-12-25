"""Scope, lifetime, persistence, and safety-cap tests for opaque datasets."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import re

import pytest

from smartcmp_provider.models.datasets import make_dataset
from smartcmp_provider.services.dataset_store import DatasetScope, DatasetStore, MAX_BYTES


@pytest.fixture
def scope():
    """Return a complete trusted scope for isolated filesystem tests."""
    return DatasetScope("user-a", "tenant-a", "production", "session-a")


@pytest.fixture
def dataset():
    """Return a small dataset with explicit complete coverage."""
    return make_dataset("Example", "example_query", [{"Amount": 0}], query_params={"status": "active"},
                        total=1, complete=True, currency="USD")


def test_roundtrip_and_opaque_id(tmp_path, scope, dataset):
    """Snapshot IDs are opaque and persisted provenance survives a round trip."""
    store = DatasetStore(tmp_path, scope)
    ref = store.save(dataset)
    assert re.fullmatch(r"ds_[0-9a-f]{32}", ref)
    assert store.read(ref) == dataset
    snapshot = json.loads((tmp_path / ".smartcmp_datasets" / f"{ref}.json").read_text())
    assert snapshot["scope"]["session_key"] == "session-a"
    assert datetime.fromisoformat(snapshot["expires_at"]) - datetime.fromisoformat(snapshot["created_at"]) == timedelta(minutes=30)
    assert store.save(dataset) != ref


@pytest.mark.parametrize("field", ["user_id", "tenant_id", "instance_name", "session_key"])
def test_each_scope_boundary_is_enforced(tmp_path, scope, dataset, field):
    """No scope component may change between query and export."""
    ref = DatasetStore(tmp_path, scope).save(dataset)
    other = DatasetStore(tmp_path, replace(scope, **{field: "different"}))
    with pytest.raises(ValueError, match="scope mismatch"):
        other.read(ref)
    with pytest.raises(ValueError, match="scope requires"):
        replace(scope, **{field: ""})


@pytest.mark.parametrize("ref", ["../outside.json", "file:///private.json", "https://example.org/data", "ds_no", "D:\\data.json"])
def test_paths_and_urls_are_never_references(tmp_path, scope, ref):
    """Arbitrary locations fail before any file read."""
    with pytest.raises(ValueError, match="Invalid dataset_ref"):
        DatasetStore(tmp_path, scope).read(ref)


def test_expired_missing_and_lazy_cleanup(tmp_path, scope, dataset):
    """Expired refs fail at the TTL boundary; new writes lazily remove old snapshots."""
    store = DatasetStore(tmp_path, scope)
    now = datetime.now(timezone.utc)
    ref = store.save(dataset, now=now)
    assert store.read(ref, now=now + timedelta(minutes=29)) == dataset
    with pytest.raises(ValueError, match="expired"):
        store.read(ref, now=now + timedelta(minutes=30))
    with pytest.raises(ValueError, match="not found"):
        store.read(ref)
    old = store.save(dataset, now=now - timedelta(minutes=31))
    store.save(dataset, now=now)
    assert not (tmp_path / ".smartcmp_datasets" / f"{old}.json").exists()


def test_row_byte_and_read_caps(tmp_path, scope, dataset):
    """Reject oversized writes and oversized persisted files without returning content."""
    store = DatasetStore(tmp_path, scope)
    with pytest.raises(ValueError, match="row safety"):
        store.save(dataset.model_copy(update={"rows": [{"value": 0}] * 10001}))
    with pytest.raises(ValueError, match="byte safety"):
        store.save(dataset.model_copy(update={"rows": [{"value": "x" * MAX_BYTES}]}))
    ref = store.save(dataset)
    (tmp_path / ".smartcmp_datasets" / f"{ref}.json").write_bytes(b"x" * (MAX_BYTES + 1))
    with pytest.raises(ValueError, match="byte safety"):
        store.read(ref)


@pytest.mark.parametrize("field", ["scope", "created_at", "expires_at", "dataset"])
def test_missing_snapshot_fields_fail(tmp_path, scope, dataset, field):
    """Missing persisted integrity fields cannot produce a usable dataset."""
    store = DatasetStore(tmp_path, scope)
    ref = store.save(dataset)
    path = tmp_path / ".smartcmp_datasets" / f"{ref}.json"
    data = json.loads(path.read_text())
    del data[field]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="invalid"):
        store.read(ref)


@pytest.mark.parametrize("rows,columns,expected", [
    ([], None, ["Record"]), ([], ["Name", "Count"], ["Name", "Count"]),
    ([{"Name": "item"}], [], ["Name"]),
])
def test_explicit_columns_preserve_empty_table_schema(rows, columns, expected):
    """Use preserved columns, inferred row keys, and only then the generic fallback."""
    dataset = make_dataset("Table", "query", rows, query_params={}, total=len(rows),
                           complete=True, columns=columns)
    assert dataset.columns == expected


def test_decimal_snapshot_exports_numeric_cells_without_converting_ids(tmp_path, scope):
    """Persist decimal strings with type metadata and restore only numeric columns in XLSX."""
    from decimal import Decimal
    from openpyxl import load_workbook
    from smartcmp_provider.services.reports import compose_report, export_custom_report

    dataset = make_dataset("Amounts", "query", [{
        "Amount": Decimal("1234.56"), "Count": "12", "Ratio": Decimal("0.9455"),
        "SmallRatio": Decimal("0.000055"), "TextID": "00123", "RawID": "00456",
    }], query_params={}, total=1, complete=True, column_types={
        "Amount": "decimal", "Count": "integer", "Ratio": "percentage",
        "SmallRatio": "percentage", "TextID": "text",
    })
    store = DatasetStore(tmp_path, scope)
    reference = store.save(dataset)
    loaded = store.read(reference)
    assert loaded.rows[0]["Amount"] == "1234.56"
    assert loaded.column_types == dataset.column_types
    spec = compose_report("Amounts", [reference], [], store)
    assert spec.sheets[0].column_types == dataset.column_types
    result = export_custom_report(spec, tmp_path)
    workbook = load_workbook(result.path)
    try:
        sheet = workbook.active
        row = list(sheet[sheet.max_row])
        for cell, value, number_format in zip(row[:4], [1234.56, 12, 0.9455, 0.000055],
                                              ["#,##0.00", "#,##0", "0.00%", "0.00%"]):
            assert cell.data_type == "n"
            assert cell.value == pytest.approx(value)
            assert cell.number_format == number_format
        assert [(cell.value, cell.data_type) for cell in row[4:]] == [("00123", "s"), ("00456", "s")]
    finally:
        workbook.close()
