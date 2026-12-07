# -*- coding: utf-8 -*-
"""Provider handler integration against Core's real async database service."""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

CORE_ROOT = Path(os.environ["ATLASCLAW_CORE_ROOT"]) if os.environ.get("ATLASCLAW_CORE_ROOT") else None
if CORE_ROOT is None:
    candidates = [Path(__file__).resolve().parents[5] / "atlasclaw"]
    candidates.extend(parent / "atlasclaw" for parent in Path(__file__).resolve().parents)
    CORE_ROOT = next((candidate for candidate in candidates if (candidate / "app/atlasclaw/db/database.py").is_file()), None)
if CORE_ROOT is None:
    raise RuntimeError("Core source is required; set ATLASCLAW_CORE_ROOT for provider storage tests")
if CORE_ROOT.is_dir() and str(CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CORE_ROOT))

from app.atlasclaw.db.database import DatabaseConfig, DatabaseManager
from app.atlasclaw.core.provider_storage import ProviderDatabase, load_provider_schema

PROVIDER_ROOT = Path(__file__).resolve().parents[1]
API_ROOT = PROVIDER_ROOT / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))
import handlers
import standards_service
from store import HostDocumentRepository


@pytest_asyncio.fixture
async def provider_runtime(tmp_path: Path):
    manager = DatabaseManager()
    await manager.initialize(DatabaseConfig(db_type="sqlite", sqlite_path=str(tmp_path / "core.db")))
    schema = load_provider_schema(PROVIDER_ROOT)
    aliases = {"audit-report-shared-library": "test-shared-library"}
    operations = ("library.manage", "library.tags.manage", "library.access.manage", "@provider_user")
    db = ProviderDatabase(manager, schema, "audit-report", "default", "uuid-user-a", "tenant-a", (),
                          operations, namespace_aliases=aliases)
    await db.initialize()
    shared = tmp_path / "shared"
    data = tmp_path / "data"
    shared.mkdir()
    data.mkdir()
    host = SimpleNamespace(db=db, user=SimpleNamespace(user_id="alice", storage_user_id="uuid-user-a", tenant_id="tenant-a",
        display_name="Alice", is_admin=True), data_dir=data, shared_data_dir=shared, config={})
    context = SimpleNamespace(host=host, user_id="alice", effective_role_ids=(),
        allowed_operations=operations, is_admin=True, path_params={},
        provider_type="audit-report", provider_instance="default")
    try:
        yield manager, schema, aliases, host, context
    finally:
        await manager.close()


class _Request:
    def __init__(self, *, query: dict | None = None, payload: dict | None = None) -> None:
        self.query_params = query or {}
        self.payload = payload or {}

    async def json(self) -> dict:
        return self.payload


@pytest.mark.asyncio
async def test_actual_host_db_drives_document_draft_and_shared_library_handlers(provider_runtime, tmp_path: Path) -> None:
    _manager, schema, _aliases, host, context = provider_runtime
    source = tmp_path / "standard.md"
    source.write_text("1. Verify required fields.", encoding="utf-8")
    standard = await standards_service.create_standard(host, standard_id="standard-1", file_name="Standard.md",
        file_path=source, extension=".md", size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(), pages=None, uploader="alice")
    tag = await standards_service.mutate_tags(context, "create", name="Environment")
    await standards_service.batch_update(context, [standard["id"]], action="tags", tag_ids=([tag["id"]], []))

    reader_db = ProviderDatabase(_manager, schema, "audit-report", "default", "uuid-user-b", "tenant-a",
        ("reviewer",), (), namespace_aliases=_aliases)
    await reader_db.initialize()
    reader_host = SimpleNamespace(db=reader_db, user=SimpleNamespace(user_id="bob", storage_user_id="uuid-user-b", tenant_id="tenant-a",
        display_name="Bob", is_admin=False), data_dir=host.data_dir, shared_data_dir=host.shared_data_dir,
        config={})
    reader = SimpleNamespace(host=reader_host, user_id="bob", effective_role_ids=("reviewer",),
        allowed_operations=(), is_admin=False, path_params={})

    assert await standards_service.batch_update(context, [standard["id"]], action="access",
        role_ids=[{"id": "reviewer", "scope": "tenant-a", "add": True}]) == {
            "items": [{"id": "standard-1", "success": True, "error_code": "", "message": ""}],
            "succeeded": 1, "failed": 0,
        }
    visible = await standards_service.list_standards(reader_host, context=reader, include_total=True,
        tag_ids=[tag["id"]])
    assert visible["total"] == 1
    assert visible["items"][0]["id"] == "standard-1"
    assert visible["items"][0]["tags"] == [{"id": tag["id"], "name": "Environment"}]

    store = HostDocumentRepository(host)
    document = await store.create({"id": "report-1", "file_name": "Report.pdf", "file_path": str(tmp_path / "report.pdf"),
        "extension": ".pdf", "size": 10, "sha256": "abc", "status": "pending"})
    assert document["id"] == "report-1"
    context.path_params = {"document_id": "report-1"}
    draft = await handlers.create_or_load_material_draft(_Request(), context)
    assert draft["selected_count"] == 1
    page = await handlers.list_draft_standards(_Request(query={"draft_id": draft["draft_id"]}), context)
    assert page["items"][0]["id"] == "standard-1"
    updated = await handlers.update_material_draft(_Request(payload={
        "draft_id": draft["draft_id"], "revision": draft["revision"], "clear": True,
    }), context)
    assert updated["revision"] == draft["revision"] + 1
    assert updated["selected_count"] == 0
    assert await store.get("report-1", "alice") is not None
    assert not (tmp_path / "data" / "audit.db").exists()
    assert not (tmp_path / "shared" / "library.db").exists()


@pytest.mark.asyncio
async def test_concurrent_role_and_tag_additions_keep_unique_and_common_links(provider_runtime, tmp_path: Path) -> None:
    manager, schema, aliases, host, context = provider_runtime
    source = tmp_path / "concurrent.md"
    source.write_text("Shared reference.", encoding="utf-8")
    document = await standards_service.create_standard(
        host, standard_id="concurrent-document", file_name="Concurrent.md",
        file_path=source, extension=".md", size=source.stat().st_size,
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(), pages=None, uploader="alice",
    )
    tags = [await standards_service.mutate_tags(context, "create", name=name) for name in (
        "Concurrent unique A", "Concurrent unique B", "Concurrent common",
    )]
    operations = ("library.manage", "library.tags.manage", "library.access.manage", "@provider_user")
    contexts = []
    for actor in ("actor-a", "actor-b"):
        actor_host = SimpleNamespace(
            db=host.db,
            user=SimpleNamespace(user_id=actor, storage_user_id=actor, tenant_id="tenant-a",
                                 display_name=actor, is_admin=True),
            data_dir=host.data_dir, shared_data_dir=host.shared_data_dir, config={},
        )
        contexts.append(SimpleNamespace(
            host=actor_host, user_id=actor, effective_role_ids=(),
            allowed_operations=operations, is_admin=True, path_params={},
        ))

    results = await asyncio.gather(
        standards_service.batch_update(
            contexts[0], [document["id"]], action="tags",
            tag_ids=([tags[0]["id"], tags[2]["id"]], []),
        ),
        standards_service.batch_update(
            contexts[1], [document["id"]], action="tags",
            tag_ids=([tags[1]["id"], tags[2]["id"]], []),
        ),
        standards_service.batch_update(
            contexts[0], [document["id"]], action="access",
            role_ids=[{"id": "unique-role-a", "scope": "tenant-a", "add": True},
                      {"id": "common-role", "scope": "tenant-a", "add": True}],
        ),
        standards_service.batch_update(
            contexts[1], [document["id"]], action="access",
            role_ids=[{"id": "unique-role-b", "scope": "tenant-a", "add": True},
                      {"id": "common-role", "scope": "tenant-a", "add": True}],
        ),
    )
    assert all(result["succeeded"] == 1 and result["failed"] == 0 for result in results)

    tag_links = await host.db.query(
        "library_document_tags", {"document_id": {"eq": document["id"]}}, page=1, page_size=10,
    )
    assert {row["tag_id"] for row in tag_links["items"]} == {tag["id"] for tag in tags}
    role_links = await host.db.query(
        "library_document_roles", {"document_id": {"eq": document["id"]}}, page=1, page_size=10,
    )
    by_role = {row["role_id"]: row for row in role_links["items"]}
    assert set(by_role) == {"unique-role-a", "unique-role-b", "common-role"}
    original_grantor = by_role["common-role"]["granted_by"]
    assert original_grantor in {"actor-a", "actor-b"}

    await standards_service.batch_update(
        contexts[0], [document["id"]], action="access",
        role_ids=[{"id": "common-role", "scope": "tenant-a", "add": True}],
    )
    role_links = await host.db.query(
        "library_document_roles", {"document_id": {"eq": document["id"]}}, page=1, page_size=10,
    )
    assert next(row["granted_by"] for row in role_links["items"]
                if row["role_id"] == "common-role") == original_grantor


@pytest.mark.asyncio
async def test_prepare_standard_completion_cannot_overwrite_concurrent_category(provider_runtime, tmp_path: Path, monkeypatch) -> None:
    _manager, _schema, _aliases, host, _context = provider_runtime
    source = standards_service.standard_dir(host, "reader-category") / "reader-category.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Read this shared reference.", encoding="utf-8")
    record = await standards_service.create_standard(
        host, standard_id="reader-category", file_name=source.name, file_path=source,
        extension=".md", size=source.stat().st_size, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        pages=None, uploader="alice",
    )
    reached_ready_cas = asyncio.Event()
    release_reader = asyncio.Event()
    compare_and_update = type(host.db).compare_and_update

    async def pause_reader(db, resource, key, expected, values):
        if resource == "library_documents" and key == record["id"] and values.get("read_status") == "ready":
            reached_ready_cas.set()
            await release_reader.wait()
        return await compare_and_update(db, resource, key, expected, values)

    monkeypatch.setattr(type(host.db), "compare_and_update", pause_reader)
    reading = asyncio.create_task(standards_service.prepare_standard(host, record["id"]))
    await asyncio.wait_for(reached_ready_cas.wait(), timeout=5)
    await standards_service.update_standard(host, record["id"], material_type="equipment_ledger")
    release_reader.set()

    result = await asyncio.wait_for(reading, timeout=5)
    assert result is not None
    assert standards_service.material_type(result) == "equipment_ledger"
    assert result["read_status"] != standards_service.READ_READY


@pytest.mark.asyncio
async def test_prepare_standard_completion_cannot_resurrect_concurrent_delete(provider_runtime, tmp_path: Path, monkeypatch) -> None:
    _manager, _schema, _aliases, host, _context = provider_runtime
    source = standards_service.standard_dir(host, "reader-delete") / "reader-delete.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Read this shared reference.", encoding="utf-8")
    record = await standards_service.create_standard(
        host, standard_id="reader-delete", file_name=source.name, file_path=source,
        extension=".md", size=source.stat().st_size, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        pages=None, uploader="alice",
    )
    reached_ready_cas = asyncio.Event()
    release_reader = asyncio.Event()
    compare_and_update = type(host.db).compare_and_update

    async def pause_reader(db, resource, key, expected, values):
        if resource == "library_documents" and key == record["id"] and values.get("read_status") == "ready":
            reached_ready_cas.set()
            await release_reader.wait()
        return await compare_and_update(db, resource, key, expected, values)

    monkeypatch.setattr(type(host.db), "compare_and_update", pause_reader)
    reading = asyncio.create_task(standards_service.prepare_standard(host, record["id"]))
    await asyncio.wait_for(reached_ready_cas.wait(), timeout=5)
    assert await standards_service.delete_standard(host, record["id"])
    release_reader.set()

    result = await asyncio.wait_for(reading, timeout=5)
    assert result is None
    row = await host.db.get("library_documents", record["id"])
    assert row is not None and row["deleted_at"] is not None


@pytest.mark.asyncio
async def test_tag_only_batch_keeps_raw_metadata_and_rolls_back_tags_on_event_failure(
    provider_runtime, tmp_path: Path, monkeypatch,
) -> None:
    _manager, _schema, _aliases, host, context = provider_runtime
    source = tmp_path / "tag-only.md"
    source.write_text("Shared reference.", encoding="utf-8")
    record = await standards_service.create_standard(
        host, standard_id="tag-only", file_name=source.name, file_path=source,
        extension=".md", size=source.stat().st_size, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        pages=None, uploader="alice",
    )
    await standards_service.update_standard(
        host, record["id"], material_type="audit_rules", rule_sheets=["Sheet A"],
    )
    raw_before = await host.db.get("library_documents", record["id"])
    tag = await standards_service.mutate_tags(context, "create", name="Atomic metadata tag")
    result = await standards_service.batch_update(
        context, [record["id"]], action="tags", tag_ids=([tag["id"]], []),
    )
    assert result["succeeded"] == 1
    raw_after = await host.db.get("library_documents", record["id"])
    assert raw_after["payload"] == raw_before["payload"]
    assert raw_after["updated_at"] != raw_before["updated_at"]

    from app.atlasclaw.core.provider_storage import ProviderStorageConflict

    retry_tag = await standards_service.mutate_tags(context, "create", name="Atomic retry tag")
    original_compare = type(host.db).compare_and_update
    conflicts = 0

    async def conflict_once(db, resource, key, expected, values):
        nonlocal conflicts
        if resource == "library_documents" and key == record["id"] and conflicts == 0:
            conflicts += 1
            raise ProviderStorageConflict("forced transaction conflict")
        return await original_compare(db, resource, key, expected, values)

    monkeypatch.setattr(type(host.db), "compare_and_update", conflict_once)
    retried = await standards_service.batch_update(
        context, [record["id"]], action="tags", tag_ids=([retry_tag["id"]], []),
    )
    assert conflicts == 1
    assert retried["succeeded"] == 1
    monkeypatch.setattr(type(host.db), "compare_and_update", original_compare)

    original_create = host.db.create

    async def fail_change_event(resource, values):
        if resource == "library_changes":
            raise RuntimeError("forced event failure")
        return await original_create(resource, values)

    monkeypatch.setattr(host.db, "create", fail_change_event)
    failed = await standards_service.batch_update(
        context, [record["id"]], action="tags", tag_ids=([], [tag["id"]]),
    )
    assert failed["failed"] == 1
    raw_after_failure = await host.db.get("library_documents", record["id"])
    assert raw_after_failure["payload"] == raw_after["payload"]
    links = await host.db.query(
        "library_document_tags", {"document_id": {"eq": record["id"]}}, page=1, page_size=10,
    )
    assert {item["tag_id"] for item in links["items"]} == {tag["id"], retry_tag["id"]}


@pytest.mark.asyncio
async def test_reserved_audit_can_persist_frozen_selection_but_running_user_edit_is_denied(provider_runtime) -> None:
    _manager, _schema, _aliases, host, _context = provider_runtime
    store = HostDocumentRepository(host)
    await store.create({"id": "report-reserve", "file_name": "Report.pdf", "file_path": "report.pdf",
        "extension": ".pdf", "size": 10, "sha256": "abc", "status": "pending"})
    assert await store.reserve_audit("report-reserve", "alice") is True
    assert await store.set_material_selection("report-reserve", "alice", ["s-2", "s-1"], []) is None
    frozen = await store.set_material_selection("report-reserve", "alice", ["s-2", "s-1"], [], reserved=True)
    assert frozen is not None
    assert frozen["status"] == "running"
    assert frozen["standard_ids"] == ["s-2", "s-1"]


@pytest.mark.asyncio
async def test_library_metadata_updates_preserve_uploader_identity_and_display(provider_runtime) -> None:
    _manager, _schema, _aliases, host, _context = provider_runtime
    identity = str(host.user.storage_user_id)
    await host.db.create("library_documents", {
        "id": "legacy-standard", "file_name": "Legacy.md", "file_path": "legacy.md",
        "extension": ".md", "size": 4, "sha256": "hash", "uploaded_by": identity,
        "created_at": "2026-12-01T00:00:00+00:00", "updated_at": "2026-12-01T00:00:00+00:00",
        "read_status": "ready", "read_error": "", "pack": "", "deleted_at": None,
        "payload": '{"uploaded_by":"admin","status":"uploaded","kind":"standard"}',
    })
    record = await standards_service.get_standard(host, "legacy-standard")
    assert record["uploaded_by"] == "admin"
    assert record["uploaded_by_id"] == identity
    updated = await standards_service.update_standard(host, "legacy-standard", status="active")
    assert updated["uploaded_by"] == "admin"
    physical = await host.db.get("library_documents", "legacy-standard")
    assert physical["uploaded_by"] == identity
    source = Path(host.shared_data_dir) / "new.md"
    source.write_text("new standard", encoding="utf-8")
    created = await standards_service.create_standard(host, standard_id="new-standard", file_name="New.md",
        file_path=source, extension=".md", size=source.stat().st_size, sha256="new-hash", pages=None,
        uploader="Alice Display")
    stored = await host.db.get("library_documents", "new-standard")
    assert created["uploaded_by"] == "Alice Display"
    assert stored["uploaded_by"] == identity
    assert (await standards_service.get_standard(host, "new-standard"))["uploaded_by"] == "Alice Display"


@pytest.mark.asyncio
async def test_library_manager_can_read_unlinked_tags_but_cannot_write_tag_definitions(provider_runtime) -> None:
    manager, schema, aliases, host, _context = provider_runtime
    tag = {
        "id": "existing-tag", "name": "Existing", "normalized_name": "existing",
        "created_by": "uuid-user-a", "created_at": "2026-12-01", "updated_at": "2026-12-01",
    }
    await host.db.create("library_tags", tag)
    library_manager = ProviderDatabase(
        manager, schema, "audit-report", "default", "uuid-library-manager", "tenant-a",
        allowed_operations=("library.manage",), namespace_aliases=aliases,
    )
    await library_manager.initialize(verify_only=True)
    assert (await library_manager.get("library_tags", tag["id"]))["name"] == "Existing"
    with pytest.raises(PermissionError):
        await library_manager.create("library_tags", {**tag, "id": "new-tag"})
    with pytest.raises(PermissionError):
        await library_manager.update("library_tags", tag["id"], {"name": "Changed"})
    with pytest.raises(PermissionError):
        await library_manager.delete("library_tags", tag["id"])
    assert (await host.db.get("library_tags", tag["id"]))["name"] == "Existing"

