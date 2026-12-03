# -*- coding: utf-8 -*-
"""Shared-library ACL, paging, and migration API regressions."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "api"))

import handlers  # noqa: E402
import standards_service  # noqa: E402
from errors import ProviderError  # noqa: E402


class Query(dict):
    def getlist(self, key: str) -> list[str]:
        value = self.get(key, [])
        return value if isinstance(value, list) else [value]


class Request:
    def __init__(self, params: dict | None = None, payload: dict | None = None) -> None:
        self.query_params = Query(params or {})
        self._payload = payload or {}

    async def json(self) -> dict:
        return self._payload


def _context(tmp_path: Path, *, admin: bool = False, roles: tuple[str, ...] = ()) -> SimpleNamespace:
    host = SimpleNamespace(
        data_dir=tmp_path / "reports" / "tenant-a" / "alice",
        config={"standards_dir": str(tmp_path / "shared")},
        user=SimpleNamespace(user_id="alice", tenant_id="tenant-a", is_admin=admin),
    )
    return SimpleNamespace(host=host, user_id="alice", is_admin=admin, effective_role_ids=roles,
        allowed_operations=(), provider_type="audit-report", provider_instance="default", path_params={})


def _create(context: SimpleNamespace, ident: str, file_name: str = "standard.md") -> dict:
    directory = standards_service.standard_dir(context.host, ident)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "original.md"
    source.write_text("reference", encoding="utf-8")
    return standards_service.create_standard(context.host, standard_id=ident, file_name=file_name,
        file_path=source, extension=".md", size=9, sha256="hash", pages=None, uploader="alice")


def _create_audit_rule(context: SimpleNamespace, ident: str, file_name: str = "audit-rules.md") -> dict:
    directory = standards_service.standard_dir(context.host, ident)
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "rules.md"
    content = "1. 检查记录。".encode("utf-8")
    source.write_bytes(content)
    return standards_service.create_standard(
        context.host, standard_id=ident, file_name=file_name, file_path=source,
        extension=".md", size=len(content), sha256=hashlib.sha256(content).hexdigest(),
        pages=None, uploader="alice", material_type="audit_rules",
    )


@pytest.mark.asyncio
async def test_library_filters_access_before_pagination_and_tags_do_not_grant_access(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    first = _create(admin, "doc-a", "alpha.md")
    second = _create(admin, "doc-b", "beta.md")
    tag = standards_service.mutate_tags(admin, "create", name="Environment")
    standards_service.batch_update(admin, ["doc-a"], action="tags", tag_ids=([tag["id"]], []))
    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": True},
    ])

    reader = _context(tmp_path, roles=("role-a",))
    page = await handlers.list_standards(Request({"page": "1", "page_size": "1"}), reader)
    assert page["total"] == 1
    assert [item["id"] for item in page["items"]] == ["doc-a"]
    assert page["items"][0]["tags"] == [{"id": tag["id"], "name": "Environment"}]

    reader.path_params = {"standard_id": "doc-b"}
    with pytest.raises(ProviderError) as denied:
        await handlers.download_standard(Request(), reader)
    assert denied.value.status_code == 404

    # Tag membership alone never authorizes the other document.
    standards_service.batch_update(admin, ["doc-b"], action="tags", tag_ids=([tag["id"]], []))
    assert standards_service.list_standard_ids(reader.host, context=reader, tag_ids=[tag["id"]]) == ["doc-a"]

    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": False},
    ])
    assert standards_service.standard_accessible(reader, "doc-a") is False
    assert standards_service.standard_authorized_for_retry(reader, "doc-a") is False


@pytest.mark.asyncio
async def test_replace_access_sets_exact_role_ids_and_returns_updated_metadata(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[
        {"id": "role-a", "name": "A", "scope": "tenant-a"},
        {"id": "role-b", "name": "B", "scope": "tenant-b"},
    ])
    _create(manager, "doc-a")
    standards_service.batch_update(manager, ["doc-a"], action="access", role_ids=[
        {"id": "old-role", "scope": "tenant-a", "add": True},
    ])

    result = await handlers.batch_standard_access(Request(payload={
        "ids": ["doc-a"], "role_ids": ["role-a", "role-b"],
    }), manager)
    page = await handlers.list_standards(Request(), _context(tmp_path, admin=True))

    assert result["succeeded"] == 1
    assert page["items"][0]["role_ids"] == ["role-a", "role-b"]


@pytest.mark.asyncio
async def test_replace_access_empty_array_revokes_all_roles(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[])
    _create(manager, "doc-a")
    standards_service.batch_update(manager, ["doc-a"], action="access", role_ids=[
        {"id": "old-role", "scope": "tenant-a", "add": True},
    ])

    result = await handlers.batch_standard_access(Request(payload={"ids": ["doc-a"], "role_ids": []}), manager)

    assert result["succeeded"] == 1
    with standards_service._connect(manager.host) as db:
        assert db.execute("SELECT COUNT(*) FROM library_document_roles WHERE document_id='doc-a'").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_replace_access_rejects_invalid_role_without_changing_assignments(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[{"id": "role-a", "scope": "tenant-a"}])
    _create(manager, "doc-a")
    standards_service.batch_update(manager, ["doc-a"], action="access", role_ids=[
        {"id": "old-role", "scope": "tenant-a", "add": True},
    ])

    with pytest.raises(ProviderError) as invalid:
        await handlers.batch_standard_access(Request(payload={"ids": ["doc-a"], "role_ids": ["forged"]}), manager)

    assert invalid.value.code == "invalid_roles"
    with standards_service._connect(manager.host) as db:
        assert [row[0] for row in db.execute(
            "SELECT role_id FROM library_document_roles WHERE document_id='doc-a'").fetchall()] == ["old-role"]


@pytest.mark.asyncio
async def test_replace_access_requires_role_ids_array(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[])

    with pytest.raises(ProviderError) as invalid:
        await handlers.batch_standard_access(Request(payload={"ids": ["doc-a"], "role_ids": "role-a"}), manager)

    assert invalid.value.status_code == 422
    assert invalid.value.code == "invalid_selection"


@pytest.mark.asyncio
async def test_incremental_batch_access_contract_remains_compatible(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[{"id": "role-a", "scope": "tenant-a"}])
    _create(manager, "doc-a")

    granted = await handlers.batch_standard_access(Request(payload={
        "ids": ["doc-a"], "add_role_ids": ["role-a"],
    }), manager)
    revoked = await handlers.batch_standard_access(Request(payload={
        "ids": ["doc-a"], "remove_role_ids": ["role-a"],
    }), manager)

    assert granted["succeeded"] == revoked["succeeded"] == 1
    with standards_service._connect(manager.host) as db:
        assert db.execute("SELECT COUNT(*) FROM library_document_roles WHERE document_id='doc-a'").fetchone()[0] == 0


def test_replace_access_rolls_back_one_document_when_role_insert_fails(tmp_path: Path) -> None:
    manager = _context(tmp_path, admin=True)
    _create(manager, "doc-a")
    standards_service.batch_update(manager, ["doc-a"], action="access", role_ids=[
        {"id": "old-role", "scope": "tenant-a", "add": True},
    ])
    with standards_service._connect(manager.host) as db:
        db.execute("CREATE TRIGGER reject_new_role BEFORE INSERT ON library_document_roles "
                   "WHEN NEW.role_id='new-role' BEGIN SELECT RAISE(ABORT, 'rejected'); END")

    result = standards_service.batch_update(manager, ["doc-a"], action="access", replace_role_ids=[
        {"id": "new-role", "scope": "tenant-a"},
    ])

    assert result["failed"] == 1
    with standards_service._connect(manager.host) as db:
        assert [row[0] for row in db.execute(
            "SELECT role_id FROM library_document_roles WHERE document_id='doc-a'").fetchall()] == ["old-role"]


@pytest.mark.asyncio
async def test_batch_access_rejects_mixed_replace_and_incremental_modes(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)

    with pytest.raises(ProviderError) as mixed:
        await handlers.batch_standard_access(Request(payload={
            "ids": ["doc-a"], "role_ids": [], "add_role_ids": [],
        }), manager)

    assert mixed.value.status_code == 422
    assert mixed.value.code == "invalid_roles"


@pytest.mark.asyncio
async def test_readers_receive_no_role_grant_metadata_and_cannot_read_unassigned_files(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": True},
    ])
    reader = _context(tmp_path, roles=("role-a",))
    listed = await handlers.list_standards(Request(), reader)
    assert "role_ids" not in listed["items"][0]

    reader.path_params = {"standard_id": "doc-a"}
    response = await handlers.download_standard(Request(), reader)
    assert response.status_code == 200
    reader.path_params = {"standard_id": "unassigned"}
    with pytest.raises(ProviderError) as denied:
        await handlers.download_standard(Request(), reader)
    assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_access_roles_reports_current_assignable_core_roles(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.access.manage",)
    manager.host.list_roles = lambda: asyncio.sleep(0, result=[{"id": "active", "name": "Active", "scope": "tenant-a"}])

    assert await handlers.access_roles(Request(), manager) == {"items": [
        {"id": "active", "name": "Active", "scope": "tenant-a"},
    ]}


@pytest.mark.asyncio
async def test_access_role_directory_is_forbidden_without_access_manage(tmp_path: Path) -> None:
    reader = _context(tmp_path, roles=("reader-role",))

    with pytest.raises(ProviderError) as denied:
        await handlers.access_roles(Request(), reader)

    assert denied.value.status_code == 403


def test_legacy_library_migration_is_idempotent_and_does_not_rescan_after_version_one(tmp_path: Path) -> None:
    host = _context(tmp_path, admin=True).host
    legacy = standards_service.standard_dir(host, "legacy-id")
    legacy.mkdir(parents=True)
    source = legacy / "original.txt"
    source.write_text("legacy", encoding="utf-8")
    standards_service.write_json(legacy / "standard.json", {
        "id": "legacy-id", "file_name": "legacy.txt", "file_path": str(source),
        "extension": ".txt", "size": 6, "sha256": "legacy-hash", "created_at": "2026-01-01T00:00:00+00:00",
    })
    admin = SimpleNamespace(host=host, is_admin=True, effective_role_ids=(), allowed_operations=())
    for _ in range(2):
        assert [item["id"] for item in standards_service.list_standards(host, context=admin)] == ["legacy-id"]

    late = standards_service.standard_dir(host, "late-legacy")
    late.mkdir(parents=True)
    standards_service.write_json(late / "standard.json", {
        "id": "late-legacy", "file_name": "late.txt", "file_path": str(late / "original.txt"),
    })
    assert [item["id"] for item in standards_service.list_standards(host, context=admin)] == ["legacy-id"]


@pytest.mark.asyncio
async def test_revoked_role_blocks_retry_of_frozen_shared_material(tmp_path: Path) -> None:
    import json

    import audit_service
    from store import DocumentStore

    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    rule = _create_audit_rule(admin, "rule-doc")
    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": True},
    ])
    standards_service.batch_update(admin, [rule["id"]], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": True},
    ])
    doc_dir = tmp_path / "reports" / "tenant-a" / "alice" / "documents" / "report-1"
    doc_dir.mkdir(parents=True)
    report = doc_dir / "original.pdf"
    report.write_bytes(b"%PDF")
    store = DocumentStore(doc_dir.parents[1])
    document = store.create({"id": "report-1", "user_id": "alice", "file_name": "report.pdf",
        "file_path": str(report), "extension": ".pdf", "sha256": "hash", "status": "failed",
        "snapshot_attempt_id": "attempt-1", "standard_ids": ["doc-a", rule["id"]]})
    library = doc_dir / "runs" / "attempt-1" / "library"
    library.mkdir(parents=True)
    (library / "audit-library-snapshot.json").write_text(json.dumps({"materials": [
        {"standard_id": "doc-a", "source": "shared_standard"},
        {"standard_id": rule["id"], "source": "shared_standard"},
    ], "rules": {"selection_mode": "authorized_documents", "sources": [
        {"document_id": rule["id"]},
    ]}}), encoding="utf-8")
    reader = _context(tmp_path, roles=("role-a",))
    reader.path_params = {"document_id": "report-1"}
    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": False},
    ])
    with pytest.raises(ProviderError) as denied:
        await handlers.start_audit(Request(payload={"retry": True}), reader)
    assert denied.value.code == "selection_revoked"
    assert store.get("report-1", "alice")["status"] == "failed"


@pytest.mark.asyncio
async def test_material_draft_filter_is_complete_persistent_and_revision_checked(tmp_path: Path) -> None:
    context = _context(tmp_path, admin=True)
    for index in range(22):
        _create(context, f"doc-{index:02d}", f"group-{index:02d}.md")
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-source")
    from store import DocumentStore

    document = DocumentStore(handlers.report_data_dir(context.host)).create({
        "id": "report-draft", "user_id": "alice", "file_name": source.name,
        "file_path": str(source), "extension": ".pdf", "sha256": "source-hash",
    })
    context.path_params = {"document_id": document["id"]}

    initial = await handlers.create_or_load_material_draft(Request(), context)
    assert initial["selected_count"] == 22
    paged = await handlers.list_draft_standards(Request({"page": "2", "page_size": "5"}), context)
    assert paged["total"] == 22
    assert len(paged["items"]) == 5 and all(item["selected"] for item in paged["items"])
    assert paged["selected_count"] == paged["filtered_selected_count"] == 22

    saved = await handlers.update_material_draft(Request(payload={
        "draft_id": initial["draft_id"], "revision": initial["revision"],
        "replace_with_filter": {"q": "group-"},
    }), context)
    assert saved["selected_count"] == 22
    newer_dir = standards_service.standard_dir(context.host, "late-upload")
    newer_dir.mkdir(parents=True, exist_ok=True)
    newer_file = newer_dir / "original.md"
    newer_file.write_text("late", encoding="utf-8")
    standards_service.create_standard(context.host, standard_id="late-upload", file_name="group-late.md",
        file_path=newer_file, extension=".md", size=4, sha256="late", pages=None, uploader="alice")
    reopened = await handlers.create_or_load_material_draft(Request(), context)
    assert reopened["draft_id"] == initial["draft_id"] and reopened["selected_count"] == 22
    assert reopened["attachment_ids"] == []

    cleared = await handlers.update_material_draft(Request(payload={
        "draft_id": initial["draft_id"], "revision": saved["revision"], "clear": True,
    }), context)
    assert cleared["selected_count"] == 0
    assert (await handlers.create_or_load_material_draft(Request(), context))["selected_count"] == 0
    with pytest.raises(ProviderError) as stale:
        await handlers.update_material_draft(Request(payload={
            "draft_id": initial["draft_id"], "revision": saved["revision"], "add_ids": ["doc-00"],
        }), context)
    assert stale.value.code == "draft_revision_conflict"
    with pytest.raises(ProviderError) as stale_start:
        await handlers.start_audit(Request(payload={
            "draft_id": initial["draft_id"], "revision": saved["revision"], "attachment_ids": [],
        }), context)
    assert stale_start.value.code == "draft_revision_conflict"


@pytest.mark.asyncio
async def test_revoked_material_count_updates_after_draft_clear(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "revoked-doc")
    standards_service.batch_update(admin, ["revoked-doc"], action="access", role_ids=[
        {"id": "reader-role", "scope": "tenant-a", "add": True},
    ])
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-source")
    from store import DocumentStore

    document = DocumentStore(handlers.report_data_dir(admin.host)).create({
        "id": "report-revoked", "user_id": "alice", "file_name": source.name,
        "file_path": str(source), "extension": ".pdf", "sha256": "source-hash",
    })
    reader = _context(tmp_path, roles=("reader-role",))
    reader.path_params = {"document_id": document["id"]}
    draft = await handlers.create_or_load_material_draft(Request(), reader)
    assert draft["selected_count"] == 1 and draft["invalid_selection_count"] == 0
    standards_service.batch_update(admin, ["revoked-doc"], action="access", role_ids=[
        {"id": "reader-role", "scope": "tenant-a", "add": False},
    ])

    page = await handlers.list_draft_standards(Request({"draft_id": draft["draft_id"]}), reader)
    assert page["selected_count"] == 1 and page["invalid_selection_count"] == 1
    cleared = await handlers.update_material_draft(Request(payload={
        "draft_id": draft["draft_id"], "revision": draft["revision"], "clear": True,
    }), reader)
    assert cleared["selected_count"] == 0 and cleared["invalid_selection_count"] == 0


def test_snapshot_requires_trusted_acl_and_enumerates_all_authorized_records(tmp_path: Path) -> None:
    manager = _context(tmp_path, admin=True)
    for index in range(22):
        if index == 0:
            _create_audit_rule(manager, f"doc-{index:02d}")
        else:
            _create(manager, f"doc-{index:02d}")
        standards_service.batch_update(manager, [f"doc-{index:02d}"], action="access", role_ids=[
            {"id": "reader-role", "scope": "tenant-a", "add": True},
        ])
    no_roles_host = _context(tmp_path).host
    with pytest.raises(ValueError, match="unavailable"):
        standards_service.snapshot_audit_library(no_roles_host, tmp_path / "denied", standard_ids=["doc-00"])

    reader = _context(tmp_path, roles=("reader-role",))
    snapshot = standards_service.snapshot_audit_library(
        reader.host, tmp_path / "all-authorized", standard_ids=None, access_context=reader,
        prepare_materials=False,
    )
    assert len(snapshot["manifest"]["materials"]) == 22


def test_batch_tag_results_are_per_document_atomic_and_tag_deletion_keeps_acl(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-valid")
    tag = standards_service.mutate_tags(admin, "create", name="Validated")
    standards_service.batch_update(admin, ["doc-valid"], action="access", role_ids=[
        {"id": "reader-role", "scope": "tenant-a", "add": True},
    ])
    result = standards_service.batch_update(admin, ["doc-valid", "missing-doc"], action="tags",
        tag_ids=([tag["id"]], []))
    assert result["succeeded"] == 1 and result["failed"] == 1
    assert [item["success"] for item in result["items"]] == [True, False]
    with pytest.raises(ProviderError) as invalid_tag:
        standards_service.batch_update(admin, ["doc-valid"], action="tags",
            tag_ids=([tag["id"], "missing-tag"], []))
    assert invalid_tag.value.code == "invalid_tags"
    assert standards_service.tag_list(admin, manageable=True)[0]["id"] == tag["id"]
    standards_service.mutate_tags(admin, "delete", tag_id=tag["id"])
    reader = _context(tmp_path, roles=("reader-role",))
    assert standards_service.standard_accessible(reader, "doc-valid") is True


@pytest.mark.asyncio
async def test_batch_tag_replacement_trims_deduplicates_and_replaces_existing_tags(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage",)
    _create(manager, "doc-a")
    old = standards_service.mutate_tags(_context(tmp_path, admin=True), "create", name="Old")
    keep = standards_service.mutate_tags(_context(tmp_path, admin=True), "create", name="Keep")
    standards_service.batch_update(manager, ["doc-a"], action="tags", tag_ids=([old["id"]], []))

    result = await handlers.batch_standard_tags(Request(payload={
        "ids": ["doc-a"], "tag_names": [" Keep ", "Keep", "keep"],
    }), manager)

    assert result["succeeded"] == 1
    with standards_service._connect(manager.host) as db:
        assert [row[0] for row in db.execute(
            "SELECT tag_id FROM library_document_tags WHERE document_id='doc-a'").fetchall()] == [keep["id"]]


@pytest.mark.asyncio
async def test_batch_tag_replacement_creates_missing_names_when_tag_manager(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage", "library.tags.manage")
    _create(manager, "doc-a")

    result = await handlers.batch_standard_tags(Request(payload={
        "ids": ["doc-a"], "tag_names": [" New Tag ", "New Tag"],
    }), manager)

    assert result["succeeded"] == 1
    tags = standards_service.tag_list(_context(tmp_path, admin=True), manageable=True)
    assert [item["name"] for item in tags] == ["New Tag"]
    assert tags[0]["document_count"] == 1


@pytest.mark.asyncio
async def test_batch_tag_replacement_existing_names_need_only_library_manage(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    tag = standards_service.mutate_tags(admin, "create", name="Existing")
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage",)

    result = await handlers.batch_standard_tags(Request(payload={
        "ids": ["doc-a"], "tag_names": [" Existing "],
    }), manager)

    assert result["succeeded"] == 1
    with standards_service._connect(manager.host) as db:
        assert db.execute("SELECT tag_id FROM library_document_tags WHERE document_id='doc-a'").fetchone()[0] == tag["id"]


@pytest.mark.asyncio
async def test_batch_tag_replacement_requires_tag_manage_before_any_change(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    existing = standards_service.mutate_tags(admin, "create", name="Existing")
    old = standards_service.mutate_tags(admin, "create", name="Old")
    standards_service.batch_update(admin, ["doc-a"], action="tags", tag_ids=([old["id"]], []))
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage",)

    with pytest.raises(ProviderError) as denied:
        await handlers.batch_standard_tags(Request(payload={
            "ids": ["doc-a"], "tag_names": ["Existing", "Missing"],
        }), manager)

    assert denied.value.status_code == 403
    with standards_service._connect(manager.host) as db:
        assert [row[0] for row in db.execute(
            "SELECT tag_id FROM library_document_tags WHERE document_id='doc-a'").fetchall()] == [old["id"]]
        assert db.execute("SELECT COUNT(*) FROM library_tags WHERE normalized_name='missing'").fetchone()[0] == 0
    assert existing["id"] != old["id"]


@pytest.mark.asyncio
async def test_batch_tag_replacement_empty_clears_links_but_keeps_global_tags(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    tag = standards_service.mutate_tags(admin, "create", name="Global")
    standards_service.batch_update(admin, ["doc-a"], action="tags", tag_ids=([tag["id"]], []))

    result = await handlers.batch_standard_tags(Request(payload={"ids": ["doc-a"], "tag_names": []}), admin)

    assert result["succeeded"] == 1
    with standards_service._connect(admin.host) as db:
        assert db.execute("SELECT COUNT(*) FROM library_document_tags WHERE document_id='doc-a'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM library_tags WHERE id=?", (tag["id"],)).fetchone()[0] == 1


@pytest.mark.asyncio
async def test_batch_tag_replacement_rejects_mixed_or_invalid_payload_before_changes(tmp_path: Path) -> None:
    admin = _context(tmp_path, admin=True)
    _create(admin, "doc-a")
    tag = standards_service.mutate_tags(admin, "create", name="Old")
    standards_service.batch_update(admin, ["doc-a"], action="tags", tag_ids=([tag["id"]], []))

    for payload in (
        {"ids": ["doc-a"], "tag_names": [], "add_tag_ids": []},
        {"ids": ["doc-a"], "tag_names": "invalid"},
        {"ids": ["doc-a"], "tag_names": ["  "]},
    ):
        with pytest.raises(ProviderError) as invalid:
            await handlers.batch_standard_tags(Request(payload=payload), admin)
        assert invalid.value.status_code == 422
        with standards_service._connect(admin.host) as db:
            assert [row[0] for row in db.execute(
                "SELECT tag_id FROM library_document_tags WHERE document_id='doc-a'").fetchall()] == [tag["id"]]


@pytest.mark.asyncio
async def test_batch_tag_replacement_failure_rolls_back_links_and_new_tag(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage", "library.tags.manage")
    _create(manager, "doc-a")
    _create(manager, "doc-b")
    old = standards_service.mutate_tags(_context(tmp_path, admin=True), "create", name="Old")
    standards_service.batch_update(manager, ["doc-a"], action="tags", tag_ids=([old["id"]], []))
    with standards_service._connect(manager.host) as db:
        db.execute("CREATE TRIGGER reject_tag_link BEFORE INSERT ON library_document_tags "
                   "WHEN NEW.document_id='doc-a' AND NEW.tag_id IN "
                   "(SELECT id FROM library_tags WHERE normalized_name='new') "
                   "BEGIN SELECT RAISE(ABORT, 'rejected'); END")

    result = await handlers.batch_standard_tags(Request(payload={
        "ids": ["doc-a", "doc-b"], "tag_names": ["New"],
    }), manager)

    assert result["failed"] == 1
    with standards_service._connect(manager.host) as db:
        assert [row[0] for row in db.execute(
            "SELECT tag_id FROM library_document_tags WHERE document_id='doc-a'").fetchall()] == [old["id"]]
        new_tag = db.execute("SELECT id FROM library_tags WHERE normalized_name='new'").fetchone()[0]
        assert db.execute("SELECT tag_id FROM library_document_tags WHERE document_id='doc-b'").fetchone()[0] == new_tag


@pytest.mark.asyncio
async def test_batch_tag_replacement_does_not_create_tags_for_all_missing_documents(tmp_path: Path) -> None:
    manager = _context(tmp_path)
    manager.allowed_operations = ("library.manage", "library.tags.manage")

    result = await handlers.batch_standard_tags(Request(payload={
        "ids": ["missing-doc"], "tag_names": ["Orphan"],
    }), manager)

    assert result["failed"] == 1
    with standards_service._connect(manager.host) as db:
        assert db.execute("SELECT COUNT(*) FROM library_tags WHERE normalized_name='orphan'").fetchone()[0] == 0
