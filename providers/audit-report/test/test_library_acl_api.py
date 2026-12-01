# -*- coding: utf-8 -*-
"""Shared-library ACL, paging, and migration API regressions."""

from __future__ import annotations

import asyncio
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
    record = _create(admin, "doc-a")
    standards_service.batch_update(admin, ["doc-a"], action="access", role_ids=[
        {"id": "role-a", "scope": "tenant-a", "add": True},
    ])
    doc_dir = tmp_path / "reports" / "tenant-a" / "alice" / "documents" / "report-1"
    doc_dir.mkdir(parents=True)
    report = doc_dir / "original.pdf"
    report.write_bytes(b"%PDF")
    store = DocumentStore(doc_dir.parents[1])
    document = store.create({"id": "report-1", "user_id": "alice", "file_name": "report.pdf",
        "file_path": str(report), "extension": ".pdf", "sha256": "hash", "status": "failed",
        "snapshot_attempt_id": "attempt-1", "standard_ids": ["doc-a"]})
    library = doc_dir / "runs" / "attempt-1" / "library"
    library.mkdir(parents=True)
    (library / "audit-library-snapshot.json").write_text(json.dumps({"materials": [
        {"standard_id": "doc-a", "source": "shared_standard"},
    ]}), encoding="utf-8")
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


def test_snapshot_requires_trusted_acl_and_enumerates_all_authorized_records(tmp_path: Path, monkeypatch) -> None:
    manager = _context(tmp_path, admin=True)
    for index in range(22):
        _create(manager, f"doc-{index:02d}")
        standards_service.batch_update(manager, [f"doc-{index:02d}"], action="access", role_ids=[
            {"id": "reader-role", "scope": "tenant-a", "add": True},
        ])
    no_roles_host = _context(tmp_path).host
    monkeypatch.setattr(standards_service, "_snapshot_rules", lambda _host, destination, _selected=None: {
        "rules_dir": str(destination), "builtin_sha256": "base", "packs": [],
        "rule_ids": [], "labels": [],
    })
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
