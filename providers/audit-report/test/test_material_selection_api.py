"""Per-report material selection and attachment API contracts."""

from __future__ import annotations

import hashlib
import json
import asyncio
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import handlers  # noqa: E402
import standards_service  # noqa: E402
from errors import ProviderError  # noqa: E402

USES_CORE_DB_TEST_SUPPORT = True
pytest_plugins = ("core_db_test_support",)
from core_db_test_support import LazyCoreDB  # noqa: E402


class Upload:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self.data = data

    async def read(self, size: int) -> bytes:
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


class Request:
    query_params = {}

    def __init__(self, form: dict | None = None, payload: dict | None = None) -> None:
        self._form = form or {}
        self._payload = payload or {}

    async def form(self) -> dict:
        return self._form

    async def json(self) -> dict:
        return self._payload


def _context(tmp_path: Path, user_id: str = "alice") -> SimpleNamespace:
    host = SimpleNamespace(
        data_dir=tmp_path / "data" / user_id,
        config={"reports_dir": str(tmp_path / "reports"), "standards_dir": str(tmp_path / "shared")},
        user=SimpleNamespace(user_id=user_id, tenant_id="tenant-a", is_admin=True),
    )
    context = SimpleNamespace(
        host=host, user_id=user_id, is_admin=True, provider_type="audit-report", provider_instance="default",
        path_params={}, allowed_operations=("@provider_user", "library.manage", "library.tags.manage",
                                           "library.access.manage"), effective_role_ids=(),
    )
    host.db = LazyCoreDB(context)
    return context


async def _create_document(context: SimpleNamespace, document_id: str = "doc-1") -> dict:
    source = Path(context.host.data_dir) / "source.pdf"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"%PDF-source")
    now = datetime.now(timezone.utc).isoformat()
    return await handlers._store(context).create({
        "id": document_id, "user_id": context.user_id, "file_name": "report.pdf",
        "file_path": str(source), "extension": ".pdf", "size": source.stat().st_size,
        "sha256": "source-hash", "status": "pending", "created_at": now, "updated_at": now,
    })


async def _create_audit_rule(context: SimpleNamespace, standard_id: str = "rules-1") -> dict:
    source = standards_service.standard_dir(context.host, standard_id) / "rules.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    content = "1. 检查记录。".encode("utf-8")
    source.write_bytes(content)
    return await standards_service.create_standard(
        context.host, standard_id=standard_id, file_name="审核规范.md", file_path=source,
        extension=".md", size=len(content), sha256=hashlib.sha256(content).hexdigest(),
        pages=None, uploader=context.user_id, material_type="audit_rules",
    )


@pytest.mark.asyncio
async def test_attachment_names_are_distinct_and_other_owner_cannot_download(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    context.path_params = {"document_id": document["id"]}
    first = await handlers.upload_attachment(Request({"file": Upload("plan.txt", b"first")}), context)
    second = await handlers.upload_attachment(Request({"file": Upload("plan.txt", b"second")}), context)
    assert first["id"] != second["id"]
    assert first["file_name"] == second["file_name"] == "plan.txt"
    other = _context(tmp_path, "bob")
    assert handlers.report_data_dir(context.host) != handlers.report_data_dir(other.host)
    record = await handlers._store(context).get_attachment(document["id"], first["id"], "alice")
    assert Path(record["file_path"]).is_relative_to(
        handlers.report_data_dir(context.host))
    materials = await handlers.get_document_materials(Request(), context)
    assert [item["id"] for item in materials["attachments"]] == [first["id"], second["id"]]

    other.path_params = {"document_id": document["id"], "attachment_id": first["id"]}
    with pytest.raises(ProviderError) as error:
        await handlers.download_attachment(Request(), other)
    assert error.value.status_code == 404
    with pytest.raises(ProviderError) as wrong_document:
        await handlers.get_document(Request(), other)
    assert wrong_document.value.status_code == 404
    with pytest.raises(ProviderError) as wrong_delete:
        await handlers.delete_document(Request(), other)
    assert wrong_delete.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["running", "completed", "failed"])
async def test_document_dto_uses_frozen_manifest_attachment_filenames(tmp_path: Path, status: str) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    store = handlers._store(context)
    await store.update(document["id"], status=status, snapshot_attempt_id="attempt-1")
    manifest = (handlers.report_data_dir(context.host) / "documents" / document["id"] / "runs"
                / "attempt-1" / "library" / "audit-library-snapshot.json")
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"materials": [
        {"attachment_id": "used-1", "source": "report_attachment", "filename": "used-in-audit.docx"},
        {"standard_id": "shared-1", "source": "shared_standard", "filename": "shared-standard.xlsx"},
        {"attachment_id": "used-2", "source": "report_attachment", "filename": "second-used.txt"},
    ]}), encoding="utf-8")

    context.path_params = {"document_id": document["id"]}
    response = await handlers.get_document(Request(), context)

    assert response["audit_attachments"] == [
        {"id": "used-1", "file_name": "used-in-audit.docx"},
        {"id": "used-2", "file_name": "second-used.txt"},
    ]


@pytest.mark.asyncio
async def test_pending_document_dto_uses_only_current_selected_attachments(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    context.path_params = {"document_id": document["id"]}
    first = await handlers.upload_attachment(Request({"file": Upload("first.txt", b"first")}), context)
    second = await handlers.upload_attachment(Request({"file": Upload("second.txt", b"second")}), context)
    await handlers._store(context).set_material_selection(document["id"], "alice", [], [second["id"]])

    response = await handlers._document_response(context, await handlers._store(context).get(document["id"], "alice"))

    assert response["audit_attachments"] == [{"id": second["id"], "file_name": "second.txt"}]
    assert first["id"] not in {item["id"] for item in response["audit_attachments"]}

    unconfigured = await _create_document(context, "pending-unconfigured")
    context.path_params = {"document_id": unconfigured["id"]}
    attached = await handlers.upload_attachment(Request({"file": Upload("available.txt", b"available")}), context)
    default_response = await handlers._document_response(context, await handlers._store(context).get(unconfigured["id"], "alice"))
    assert default_response["audit_attachments"] == [{"id": attached["id"], "file_name": "available.txt"}]


@pytest.mark.asyncio
async def test_material_configuration_empty_selection_stays_empty(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    standard_file = tmp_path / "shared" / "standards" / "std-1" / "original.pdf"
    standard_file.parent.mkdir(parents=True)
    standard_file.write_bytes(b"%PDF-shared")
    await standards_service.create_standard(context.host, standard_id="std-1", file_name="shared.pdf",
        file_path=standard_file, extension=".pdf", size=12, sha256="hash", pages=None, uploader="alice")
    context.path_params = {"document_id": document["id"]}
    initial = await handlers.get_document_materials(Request(), context)
    assert initial["configured"] is False
    assert initial["standard_ids"] == ["std-1"]

    store = handlers._store(context)
    await store.set_material_selection(document["id"], "alice", [], [])
    again = await handlers.get_document_materials(Request(), context)
    assert again["configured"] is True
    assert again["standard_ids"] == []


@pytest.mark.asyncio
async def test_material_draft_filter_add_remove_covers_all_acl_filtered_pages(tmp_path: Path) -> None:
    admin = _context(tmp_path)
    reader = _context(tmp_path, "reader")
    reader.is_admin = False
    reader.host.user.is_admin = False
    reader.effective_role_ids = ("reader-role",)
    reader.allowed_operations = ("@provider_user",)
    alpha_ids: list[str] = []
    for index in range(25):
        ident = f"alpha-{index:02d}"
        alpha_ids.append(ident)
        directory = standards_service.standard_dir(admin.host, ident)
        directory.mkdir(parents=True, exist_ok=True)
        source = directory / "original.md"
        source.write_text("reference", encoding="utf-8")
        await standards_service.create_standard(admin.host, standard_id=ident, file_name=f"alpha-{index:02d}.md",
            file_path=source, extension=".md", size=9, sha256=f"hash-{index}", pages=None, uploader="alice")
    beta_dir = standards_service.standard_dir(admin.host, "beta-00")
    beta_dir.mkdir(parents=True, exist_ok=True)
    beta_source = beta_dir / "original.md"
    beta_source.write_text("reference", encoding="utf-8")
    await standards_service.create_standard(admin.host, standard_id="beta-00", file_name="beta-00.md",
        file_path=beta_source, extension=".md", size=9, sha256="beta-hash", pages=None, uploader="alice")
    allowed_alpha = alpha_ids[:23]
    for ident in allowed_alpha + ["beta-00"]:
        await standards_service.batch_update(admin, [ident], action="access", role_ids=[
            {"id": "reader-role", "scope": "tenant-a", "add": True},
        ])
    document = await _create_document(reader, "reader-report")
    reader.path_params = {"document_id": document["id"]}

    draft = await handlers.create_or_load_material_draft(Request(), reader)
    cleared = await handlers.update_material_draft(Request(payload={
        "draft_id": draft["draft_id"], "revision": draft["revision"], "clear": True,
    }), reader)
    alpha_added = await handlers.update_material_draft(Request(payload={
        "draft_id": draft["draft_id"], "revision": cleared["revision"],
        "add_with_filter": {"q": "alpha", "tag_ids": [], "untagged": False},
        # IDs supplied by a client are ignored; the server resolves the trusted filter.
        "ids": ["alpha-23", "alpha-24"],
    }), reader)
    assert alpha_added["selected_count"] == 23

    beta_added = await handlers.update_material_draft(Request(payload={
        "draft_id": draft["draft_id"], "revision": alpha_added["revision"],
        "add_with_filter": {"q": "beta", "tag_ids": [], "untagged": False},
    }), reader)
    page_request = Request()
    page_request.query_params = {"draft_id": draft["draft_id"], "q": "alpha", "page": "1", "page_size": "5"}
    page = await handlers.list_draft_standards(page_request, reader)
    assert page["total"] == 23
    assert len(page["items"]) == 5
    assert page["selected_count"] == 24
    assert page["filtered_selected_count"] == 23

    alpha_removed = await handlers.update_material_draft(Request(payload={
        "draft_id": draft["draft_id"], "revision": beta_added["revision"],
        "remove_with_filter": {"q": "alpha", "tag_ids": [], "untagged": False},
    }), reader)
    assert alpha_removed["selected_count"] == 1
    assert alpha_removed["revision"] == beta_added["revision"] + 1

    with pytest.raises(ProviderError) as stale:
        await handlers.update_material_draft(Request(payload={
            "draft_id": draft["draft_id"], "revision": beta_added["revision"],
            "remove_with_filter": {"q": "beta", "tag_ids": [], "untagged": False},
        }), reader)
    assert stale.value.code == "draft_revision_conflict"


@pytest.mark.asyncio
async def test_material_draft_filter_modes_reject_mixed_and_invalid_payloads(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    context.path_params = {"document_id": document["id"]}
    draft = await handlers.create_or_load_material_draft(Request(), context)

    with pytest.raises(ProviderError) as mixed:
        await handlers.update_material_draft(Request(payload={
            "draft_id": draft["draft_id"], "revision": draft["revision"],
            "add_with_filter": {"q": "one"}, "remove_with_filter": {"q": "two"},
        }), context)
    assert mixed.value.status_code == 422

    with pytest.raises(ProviderError) as invalid:
        await handlers.update_material_draft(Request(payload={
            "draft_id": draft["draft_id"], "revision": draft["revision"],
            "add_with_filter": {"q": "x", "tag_ids": "forged"},
        }), context)
    assert invalid.value.status_code == 422


@pytest.mark.asyncio
async def test_rejected_audit_start_does_not_replace_saved_selection(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    rule = await _create_audit_rule(context)
    store = handlers._store(context)
    await store.set_material_selection(document["id"], "alice", ["keep-me"], ["keep-attachment"])
    await store.update(document["id"], status="running")
    context.path_params = {"document_id": document["id"]}

    with pytest.raises(ProviderError) as error:
        await handlers.start_audit(Request(payload={"standard_ids": [rule["id"]], "attachment_ids": []}), context)
    assert error.value.code == "audit_already_running"
    current = await store.get(document["id"], "alice")
    assert current["standard_ids"] == ["keep-me"]
    assert current["attachment_ids"] == ["keep-attachment"]


@pytest.mark.asyncio
async def test_missing_selected_attachment_fails_explicitly_without_saving_selection(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    rule = await _create_audit_rule(context)
    await standards_service.prepare_standard(context.host, rule["id"])
    context.path_params = {"document_id": document["id"]}
    attachment = await handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"plan")}), context,
    )
    store = handlers._store(context)
    record = await store.get_attachment(document["id"], attachment["id"], "alice")
    Path(record["file_path"]).unlink()

    with pytest.raises(ProviderError) as error:
        await handlers.start_audit(Request(payload={
            "standard_ids": [rule["id"]], "attachment_ids": [attachment["id"]],
        }), context)
    assert error.value.code == "selected_attachment_unavailable"
    current = await store.get(document["id"], "alice")
    assert current["material_configured"] is False
    assert current["attachment_ids"] == []


@pytest.mark.asyncio
async def test_concurrent_starts_reserve_document_before_snapshot_io(tmp_path: Path, monkeypatch) -> None:
    import audit_service

    context = _context(tmp_path)
    document = await _create_document(context)
    rule = await _create_audit_rule(context)
    await standards_service.prepare_standard(context.host, rule["id"])
    context.path_params = {"document_id": document["id"]}
    entered = threading.Event()
    release = threading.Event()

    async def slow_snapshot(_host, destination, **_kwargs):
        entered.set()
        assert await asyncio.to_thread(release.wait, 3)
        destination.mkdir(parents=True, exist_ok=True)
        manifest = {"materials": [], "rules": {
            "selection_mode": "authorized_documents",
            "sources": [{"document_id": rule["id"]}],
        }}
        (destination / "audit-library-snapshot.json").write_text(json.dumps(manifest), encoding="utf-8")
        return {"manifest": manifest}

    async def fake_run(_context, _store, _document, _attempt_dir, **_kwargs):
        return None

    import desensitization_service
    cid = "conf-concurrent-start"
    desensitization_service._append_confirmation_history(context.host, document["id"], {
        "confirmation_id": cid, "document_id": document["id"], "owner_id": "alice",
        "bundle_sha256": "abc123", "confirmed_file_hashes": {},
    })

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", slow_snapshot)
    monkeypatch.setattr(audit_service, "_run_document_audit", fake_run)
    first = asyncio.create_task(handlers.start_audit(
        Request(payload={"standard_ids": [rule["id"]], "attachment_ids": [], "confirmation_id": cid}), context,
    ))
    assert await asyncio.to_thread(entered.wait, 2)
    try:
        with pytest.raises(ProviderError) as error:
            await handlers.start_audit(Request(payload={"standard_ids": [rule["id"]], "attachment_ids": [], "confirmation_id": cid}), context)
        assert error.value.code == "audit_already_running"
    finally:
        release.set()
    await first
    active = next((item for (scope, ident), item in audit_service._TASKS.items()
                   if ident == document["id"]), None)
    if active is not None:
        await asyncio.gather(active[1], return_exceptions=True)


@pytest.mark.asyncio
async def test_retry_reuses_frozen_attachment_after_current_attachment_is_removed(
    tmp_path: Path, monkeypatch,
) -> None:
    import audit_service

    context = _context(tmp_path)
    document = await _create_document(context)
    rule = await _create_audit_rule(context)
    await standards_service.prepare_standard(context.host, rule["id"])
    context.path_params = {"document_id": document["id"]}
    attachment = await handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"frozen retry plan")}), context,
    )
    store = handlers._store(context)

    async def freeze(_host, destination, *, standard_ids, attachment_records, **_kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        frozen = destination / "materials" / f"attachment-{attachment['id']}" / "plan.txt"
        frozen.parent.mkdir(parents=True)
        import shutil
        shutil.copy2(attachment_records[0]["file_path"], frozen)
        rules = destination / "rules"
        rules.mkdir()
        payload = {
            "materials": [{"reference_id": "M01", "attachment_id": attachment["id"],
                           "source": "report_attachment", "filename": "plan.txt", "kind": "supplement",
                           "sha256": attachment_records[0]["sha256"]}],
            "rules": {"rules_dir": str(rules), "packs": [], "selection_mode": "authorized_documents",
                      "sources": [{"document_id": rule["id"]}]},
            "material_paths": [str(frozen)], "rules_dir": str(rules), "prepared": False,
        }
        (destination / "audit-library-snapshot.json").write_text(json.dumps(payload), encoding="utf-8")
        return {"material_paths": [frozen], "rules_dir": rules, "manifest": payload}

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", freeze)
    run_count = 0
    run_done = asyncio.Event()
    run_attempts: list[Path] = []
    visual_cache_dirs: list[Path | None] = []

    async def finish_run(_context, run_store, audit_document, attempt_dir, *, visual_cache_dir=None, **_kwargs):
        nonlocal run_count
        run_count += 1
        run_attempts.append(Path(attempt_dir))
        visual_cache_dirs.append(visual_cache_dir)
        await run_store.update(audit_document["id"], status="completed")
        run_done.set()

    import desensitization_service
    cid = "conf-retry-frozen"
    desensitization_service._append_confirmation_history(context.host, document["id"], {
        "confirmation_id": cid, "document_id": document["id"], "owner_id": "alice",
        "bundle_sha256": "abc123", "confirmed_file_hashes": {},
    })

    monkeypatch.setattr(audit_service, "_run_document_audit", finish_run)
    await handlers.start_audit(Request(payload={
        "standard_ids": [rule["id"]], "attachment_ids": [attachment["id"]], "confirmation_id": cid,
    }), context)
    await asyncio.wait_for(run_done.wait(), 2)
    await asyncio.sleep(0)
    context.path_params["attachment_id"] = attachment["id"]
    await handlers.delete_attachment(Request(), context)
    assert (await store.get(document["id"], "alice"))["attachment_ids"] == []

    context.path_params = {"document_id": document["id"]}
    run_done.clear()
    await handlers.start_audit(Request(payload={"retry": True, "confirmation_id": cid}), context)
    await asyncio.wait_for(run_done.wait(), 2)
    retried = await store.get(document["id"], "alice")
    assert retried["attachment_ids"] == []
    copied_library = tmp_path / "reports" / "tenant-a" / "alice" / "documents" / document["id"] / "runs" / retried["snapshot_attempt_id"] / "library"
    manifest = json.loads((copied_library / "audit-library-snapshot.json").read_text(encoding="utf-8"))
    copied_material = Path(manifest["material_paths"][0])
    assert copied_material.is_relative_to(copied_library)
    assert copied_material.read_bytes() == b"frozen retry plan"
    assert manifest["materials"][0]["attachment_id"] == attachment["id"]
    assert run_count == 2
    assert visual_cache_dirs == [None, run_attempts[0] / "visual"]
    assert run_attempts[0].parent == run_attempts[1].parent


@pytest.mark.asyncio
async def test_core_document_records_expose_material_state(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    assert document["material_configured"] is False
    assert document["standard_ids"] == []
    assert document["attachment_ids"] == []
    assert document["snapshot_attempt_id"] == ""


@pytest.mark.asyncio
async def test_selected_standard_snapshot_excludes_unselected_global_pack(tmp_path: Path, monkeypatch) -> None:
    host = _context(tmp_path).host
    shared = Path(host.config["standards_dir"])
    shared.mkdir(parents=True)
    rules = shared / "rules"
    rules.mkdir()
    (rules / "builtin").mkdir()
    (rules / "builtin" / "rules.json").write_text(
        json.dumps({"rules": [{"id": "R46", "title": "base"}]}), encoding="utf-8",
    )
    pack = rules / "packs" / "legacy-pack"
    pack.mkdir(parents=True)
    (pack / "pack.json").write_text(json.dumps({
        "pack": "legacy-pack", "status": "active", "rules": [{"id": "P1", "title": "legacy"}],
    }), encoding="utf-8")
    (rules / "config.json").write_text(json.dumps({
        "builtin": "builtin/rules.json", "packs": ["packs/legacy-pack", "packs/missing-pack"],
    }), encoding="utf-8")
    rule = await _create_audit_rule(_context(tmp_path), "explicit-rule")
    corrupt_standard = shared / "standards" / "not-selected"
    corrupt_standard.mkdir(parents=True)
    (corrupt_standard / "standard.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(standards_service, "skill_root", lambda: ROOT / "skills" / "audit-report")
    with pytest.raises(ValueError, match="at least one authorized audit rule"):
        await standards_service.snapshot_audit_library(host, tmp_path / "no-rules", standard_ids=[])

    snapshot = await standards_service.snapshot_audit_library(
        host, tmp_path / "snapshot", standard_ids=[rule["id"]],
    )
    assert snapshot["manifest"]["rules"]["selection_mode"] == "authorized_documents"
    assert snapshot["manifest"]["rules"]["sources"][0]["document_id"] == rule["id"]
    assert all(pack["pack"] != "legacy-pack" for pack in snapshot["manifest"]["rules"]["packs"])
    private_config = json.loads((Path(snapshot["rules_dir"]) / "config.json").read_text(encoding="utf-8"))
    assert private_config["builtin"] is None
    assert private_config["packs"] == ["selected/pack.json"]


@pytest.mark.asyncio
async def test_attachment_snapshot_survives_current_attachment_removal(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = await _create_document(context)
    rule = await _create_audit_rule(context)
    await standards_service.prepare_standard(context.host, rule["id"])
    context.path_params = {"document_id": document["id"]}
    attachment = await handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"frozen plan")}), context,
    )
    record = await handlers._store(context).get_attachment(document["id"], attachment["id"], "alice")
    snapshot = await standards_service.snapshot_audit_library(
        context.host, tmp_path / "attempt" / "library", standard_ids=[rule["id"]], attachment_records=[record],
        prepare_materials=False,
    )
    attachment_index = next(index for index, item in enumerate(snapshot["manifest"]["materials"])
                            if item["source"] == "report_attachment")
    assert snapshot["manifest"]["materials"][attachment_index]["source"] == "report_attachment"
    frozen_file = snapshot["material_paths"][attachment_index]
    assert frozen_file.read_bytes() == b"frozen plan"

    context.path_params["attachment_id"] = attachment["id"]
    result = await handlers.delete_attachment(Request(), context)
    assert result == {"deleted": True, "id": attachment["id"]}
    assert not Path(record["file_path"]).exists()
    assert frozen_file.read_bytes() == b"frozen plan"


def test_retry_rebases_nested_snapshot_manifest_paths(tmp_path: Path) -> None:
    from audit_service import _rebase_snapshot_tree

    source = tmp_path / "old" / "library"
    copied = tmp_path / "new" / "library"
    (source / "extract").mkdir(parents=True)
    material = source / "materials" / "attachment-id" / "plan.txt"
    material.parent.mkdir(parents=True)
    material.write_text("frozen", encoding="utf-8")
    nested = source / "extract" / "source.json"
    nested.write_text(json.dumps({"source_file": str(material), "metadata": {"root": str(source)}}), encoding="utf-8")
    rules_json = source / "rules" / "pack.json"
    rules_json.parent.mkdir()
    rules_json.write_text(json.dumps({"description": str(source)}), encoding="utf-8")
    copied.parent.mkdir(parents=True)
    import shutil
    shutil.copytree(source, copied)

    _rebase_snapshot_tree(copied, source)
    payload = json.loads((copied / "extract" / "source.json").read_text(encoding="utf-8"))
    assert payload["source_file"] == str(copied / "materials" / "attachment-id" / "plan.txt")
    assert payload["metadata"]["root"] == str(copied)
    assert (copied / "rules" / "pack.json").read_bytes() == rules_json.read_bytes()


@pytest.mark.asyncio
async def test_prequeue_snapshot_freezes_unreadable_selected_file_without_parsing(tmp_path: Path) -> None:
    context = _context(tmp_path)
    rule = await _create_audit_rule(context)
    standard_dir = Path(context.host.config["standards_dir"]) / "standards" / "broken-pdf"
    standard_dir.mkdir(parents=True)
    original = standard_dir / "original.pdf"
    original.write_bytes(b"not actually a pdf")
    await standards_service.create_standard(
        context.host, standard_id="broken-pdf", file_name="broken.pdf", file_path=original,
        extension=".pdf", size=original.stat().st_size, sha256="", pages=None, uploader="alice",
        material_type="reference",
    )

    snapshot = await standards_service.snapshot_audit_library(
        context.host, tmp_path / "frozen" / "library", standard_ids=["broken-pdf", rule["id"]],
        prepare_materials=False,
    )
    assert snapshot["material_paths"][0].read_bytes() == b"not actually a pdf"
    assert snapshot["manifest"]["materials"][0]["source"] == "shared_standard"
