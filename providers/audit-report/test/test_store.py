# -*- coding: utf-8 -*-
"""Provider document repository CRUD, filtering, and Core schema inventory."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT / "api"))
pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True

from core_db_test_support import LazyCoreDB  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


def _repository(tmp_path: Path, user_id: str = "alice") -> HostDocumentRepository:
    host = SimpleNamespace(user=SimpleNamespace(user_id=user_id, tenant_id="tenant-a"))
    context = SimpleNamespace(host=host, user_id=user_id, is_admin=True, effective_role_ids=(),
        allowed_operations=("@provider_user",), provider_type="audit-report", provider_instance="default")
    host.db = LazyCoreDB(context)
    return HostDocumentRepository(host)


def _document(document_id: str = "doc-1", **overrides) -> dict:
    document = {
        "id": document_id, "file_name": "RPT-2026-0214.pdf", "file_path": f"/tmp/{document_id}/original.pdf",
        "extension": ".pdf", "size": 2048, "sha256": "a" * 64, "pages": 3,
        "report_no": "RPT-2026-0214", "status": "pending",
    }
    document.update(overrides)
    return document


@pytest.mark.asyncio
async def test_create_get_and_owner_scope(tmp_path: Path) -> None:
    store = _repository(tmp_path)
    created = await store.create(_document())
    assert created["id"] == "doc-1"
    assert created["status"] == "pending"
    assert created["user_id"] == "alice"
    assert (await store.get("doc-1", "alice"))["file_name"] == "RPT-2026-0214.pdf"
    other_owner = _repository(tmp_path, "bob")
    assert await other_owner.get("doc-1", "bob") is None
    assert await other_owner.has_running("bob") is False
    assert await other_owner.delete("doc-1", "bob") is False


@pytest.mark.asyncio
async def test_list_filters_and_pagination(tmp_path: Path) -> None:
    store = _repository(tmp_path)
    await store.create(_document("doc-1", report_no="RPT-2026-0001", status="completed"))
    await store.create(_document("doc-2", file_name="word.docx", report_no="JC-2026-7654321A", status="running"))
    await store.create(_document("doc-3", report_no="RPT-2026-0003", status="pending"))
    all_items = await store.list("alice")
    assert all_items["total"] == 3 and len(all_items["items"]) == 3
    running = await store.list("alice", status="running")
    assert running["total"] == 1 and running["items"][0]["id"] == "doc-2"
    searched = await store.list("alice", query="JC-2026")
    assert searched["total"] == 1, "legacy search includes report_no as well as file_name"
    page = await store.list("alice", page=2, page_size=2)
    assert page["page"] == 2 and len(page["items"]) == 1


@pytest.mark.asyncio
async def test_update_running_guard_and_delete(tmp_path: Path) -> None:
    store = _repository(tmp_path)
    await store.create(_document("doc-1", status="running"))
    assert await store.has_running("alice") is True
    assert await store.delete("doc-1", "alice") is False
    await store.update("doc-1", status="completed", progress=100, findings_total=13,
        findings_review=4, grade_summary={"A": 9, "B": 4}, report_path="/tmp/report.html")
    updated = await store.get("doc-1", "alice")
    assert updated["status"] == "completed" and updated["progress"] == 100
    assert updated["grade_summary"] == {"A": 9, "B": 4}
    assert await store.delete("doc-1", "alice") is True
    assert await store.get("doc-1", "alice") is None


@pytest.mark.asyncio
async def test_provider_inventory_is_registered_in_core_without_private_sqlite_files(tmp_path: Path) -> None:
    store = _repository(tmp_path)
    db = await store.db._get()
    assert set(db.schema.resources) >= {"documents", "attachments", "material_drafts", "material_draft_items"}
    assert not (tmp_path / "audit.db").exists()
    assert not (tmp_path / "library.db").exists()
