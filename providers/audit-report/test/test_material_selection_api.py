"""Per-report material selection and attachment API contracts."""

from __future__ import annotations

import json
import sqlite3
import asyncio
import threading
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
from store import DocumentStore  # noqa: E402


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
    return SimpleNamespace(
        host=host, user_id=user_id, is_admin=True, provider_type="audit-report", provider_instance="default",
        path_params={},
    )


def _create_document(context: SimpleNamespace, document_id: str = "doc-1") -> dict:
    source = Path(context.host.data_dir) / "source.pdf"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"%PDF-source")
    return DocumentStore(handlers.report_data_dir(context.host)).create({
        "id": document_id, "user_id": context.user_id, "file_name": "report.pdf",
        "file_path": str(source), "extension": ".pdf", "sha256": "source-hash",
    })


@pytest.mark.asyncio
async def test_attachment_names_are_distinct_and_other_owner_cannot_download(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = _create_document(context)
    context.path_params = {"document_id": document["id"]}
    first = await handlers.upload_attachment(Request({"file": Upload("plan.txt", b"first")}), context)
    second = await handlers.upload_attachment(Request({"file": Upload("plan.txt", b"second")}), context)
    assert first["id"] != second["id"]
    assert first["file_name"] == second["file_name"] == "plan.txt"
    materials = await handlers.get_document_materials(Request(), context)
    assert [item["id"] for item in materials["attachments"]] == [first["id"], second["id"]]

    other = _context(tmp_path, "bob")
    other.path_params = {"document_id": document["id"], "attachment_id": first["id"]}
    with pytest.raises(ProviderError) as error:
        await handlers.download_attachment(Request(), other)
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_material_configuration_empty_selection_stays_empty(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    document = _create_document(context)
    standard_file = tmp_path / "shared" / "standards" / "std-1" / "original.pdf"
    standard_file.parent.mkdir(parents=True)
    standard_file.write_bytes(b"%PDF-shared")
    standards_service.create_standard(context.host, standard_id="std-1", file_name="shared.pdf",
        file_path=standard_file, extension=".pdf", size=12, sha256="hash", pages=None, uploader="alice")
    context.path_params = {"document_id": document["id"]}
    initial = await handlers.get_document_materials(Request(), context)
    assert initial["configured"] is False
    assert initial["standard_ids"] == ["std-1"]

    store = handlers._store(context)
    store.set_material_selection(document["id"], "alice", [], [])
    again = await handlers.get_document_materials(Request(), context)
    assert again["configured"] is True
    assert again["standard_ids"] == []


@pytest.mark.asyncio
async def test_rejected_audit_start_does_not_replace_saved_selection(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = _create_document(context)
    store = handlers._store(context)
    store.set_material_selection(document["id"], "alice", ["keep-me"], ["keep-attachment"])
    store.update(document["id"], status="running")
    context.path_params = {"document_id": document["id"]}

    with pytest.raises(ProviderError) as error:
        await handlers.start_audit(Request(payload={"standard_ids": [], "attachment_ids": []}), context)
    assert error.value.code == "audit_already_running"
    current = store.get(document["id"], "alice")
    assert current["standard_ids"] == ["keep-me"]
    assert current["attachment_ids"] == ["keep-attachment"]


@pytest.mark.asyncio
async def test_missing_selected_attachment_fails_explicitly_without_saving_selection(tmp_path: Path) -> None:
    context = _context(tmp_path)
    document = _create_document(context)
    context.path_params = {"document_id": document["id"]}
    attachment = await handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"plan")}), context,
    )
    store = handlers._store(context)
    record = store.get_attachment(document["id"], attachment["id"], "alice")
    Path(record["file_path"]).unlink()

    with pytest.raises(ProviderError) as error:
        await handlers.start_audit(Request(payload={
            "standard_ids": [], "attachment_ids": [attachment["id"]],
        }), context)
    assert error.value.code == "selected_attachment_unavailable"
    current = store.get(document["id"], "alice")
    assert current["material_configured"] is False
    assert current["attachment_ids"] == []


@pytest.mark.asyncio
async def test_concurrent_starts_reserve_document_before_snapshot_io(tmp_path: Path, monkeypatch) -> None:
    import audit_service

    context = _context(tmp_path)
    document = _create_document(context)
    context.path_params = {"document_id": document["id"]}
    entered = threading.Event()
    release = threading.Event()

    def slow_snapshot(_host, destination, **_kwargs):
        entered.set()
        assert release.wait(timeout=3)
        destination.mkdir(parents=True, exist_ok=True)
        return {"manifest": {}}

    async def fake_run(_context, _store, _document, _attempt_dir):
        return None

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", slow_snapshot)
    monkeypatch.setattr(audit_service, "_run_document_audit", fake_run)
    first = asyncio.create_task(handlers.start_audit(
        Request(payload={"standard_ids": [], "attachment_ids": []}), context,
    ))
    assert await asyncio.to_thread(entered.wait, 2)
    try:
        with pytest.raises(ProviderError) as error:
            await handlers.start_audit(Request(payload={"standard_ids": [], "attachment_ids": []}), context)
        assert error.value.code == "audit_already_running"
    finally:
        release.set()
    await first
    active = audit_service._TASKS.get((handlers._store(context).db_path.resolve(), document["id"]))
    if active is not None:
        await asyncio.gather(active[1], return_exceptions=True)


@pytest.mark.asyncio
async def test_retry_reuses_frozen_attachment_after_current_attachment_is_removed(
    tmp_path: Path, monkeypatch,
) -> None:
    import audit_service

    context = _context(tmp_path)
    document = _create_document(context)
    context.path_params = {"document_id": document["id"]}
    attachment = await handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"frozen retry plan")}), context,
    )
    store = handlers._store(context)

    def freeze(_host, destination, *, standard_ids, attachment_records, **_kwargs):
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
            "rules": {"rules_dir": str(rules), "packs": []},
            "material_paths": [str(frozen)], "rules_dir": str(rules), "prepared": False,
        }
        (destination / "audit-library-snapshot.json").write_text(json.dumps(payload), encoding="utf-8")
        return {"material_paths": [frozen], "rules_dir": rules, "manifest": payload}

    monkeypatch.setattr(audit_service.standards_service, "snapshot_audit_library", freeze)
    run_count = 0
    run_done = asyncio.Event()

    async def finish_run(_context, run_store, audit_document, _attempt_dir):
        nonlocal run_count
        run_count += 1
        await asyncio.to_thread(run_store.update, audit_document["id"], status="completed")
        run_done.set()

    monkeypatch.setattr(audit_service, "_run_document_audit", finish_run)
    await handlers.start_audit(Request(payload={
        "standard_ids": [], "attachment_ids": [attachment["id"]],
    }), context)
    await asyncio.wait_for(run_done.wait(), 2)
    await asyncio.sleep(0)
    context.path_params["attachment_id"] = attachment["id"]
    await handlers.delete_attachment(Request(), context)
    assert store.get(document["id"], "alice")["attachment_ids"] == []

    context.path_params = {"document_id": document["id"]}
    run_done.clear()
    await handlers.start_audit(Request(payload={"retry": True}), context)
    await asyncio.wait_for(run_done.wait(), 2)
    retried = store.get(document["id"], "alice")
    assert retried["attachment_ids"] == []
    copied_library = tmp_path / "reports" / "tenant-a" / "alice" / "documents" / document["id"] / "runs" / retried["snapshot_attempt_id"] / "library"
    manifest = json.loads((copied_library / "audit-library-snapshot.json").read_text(encoding="utf-8"))
    copied_material = Path(manifest["material_paths"][0])
    assert copied_material.is_relative_to(copied_library)
    assert copied_material.read_bytes() == b"frozen retry plan"
    assert manifest["materials"][0]["attachment_id"] == attachment["id"]


def test_document_store_additively_migrates_legacy_schema(tmp_path: Path) -> None:
    data_dir = tmp_path / "legacy"
    data_dir.mkdir()
    connection = sqlite3.connect(data_dir / "audit.db")
    connection.execute("CREATE TABLE audit_documents (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                       "file_name TEXT NOT NULL, file_path TEXT NOT NULL, extension TEXT NOT NULL, "
                       "size INTEGER NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL, "
                       "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    connection.commit()
    connection.close()

    store = DocumentStore(data_dir)
    columns = {row["name"] for row in store._connect().execute("PRAGMA table_info(audit_documents)")}
    assert {"material_configured", "standard_ids", "attachment_ids", "snapshot_attempt_id"} <= columns
    assert store.list("alice")["items"] == []


def test_selected_standard_snapshot_excludes_unselected_global_pack(tmp_path: Path, monkeypatch) -> None:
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
    corrupt_standard = shared / "standards" / "not-selected"
    corrupt_standard.mkdir(parents=True)
    (corrupt_standard / "standard.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(standards_service, "ensure_rules_config", lambda _host: rules / "config.json")
    monkeypatch.setattr(standards_service, "rules_root", lambda _host: rules)
    monkeypatch.setattr(standards_service, "skill_root", lambda: ROOT / "skills" / "audit-report")
    monkeypatch.setattr(standards_service.batch_audit, "load_rule_set", lambda *_args, **_kwargs: (
        [SimpleNamespace(rule_id="R46")], ["内置规则"],
    ))

    snapshot = standards_service.snapshot_audit_library(host, tmp_path / "snapshot", standard_ids=[])
    assert snapshot["manifest"]["rules"]["packs"] == []
    assert json.loads((Path(snapshot["rules_dir"]) / "config.json").read_text(encoding="utf-8"))["packs"] == []


def test_attachment_snapshot_survives_current_attachment_removal(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    document = _create_document(context)
    context.path_params = {"document_id": document["id"]}
    attachment = asyncio.run(handlers.upload_attachment(
        Request({"file": Upload("plan.txt", b"frozen plan")}), context,
    ))
    record = handlers._store(context).get_attachment(document["id"], attachment["id"], "alice")
    def fake_snapshot_rules(_host, destination, _selected=None):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "config.json").write_text("{}", encoding="utf-8")
        return {"rules_dir": str(destination), "builtin_sha256": "base", "packs": [],
                "rule_ids": ["R46"], "labels": ["内置"]}

    monkeypatch.setattr(standards_service, "_snapshot_rules", fake_snapshot_rules)
    snapshot = standards_service.snapshot_audit_library(
        context.host, tmp_path / "attempt" / "library", standard_ids=[], attachment_records=[record],
        prepare_materials=False,
    )
    assert snapshot["manifest"]["materials"][0]["source"] == "report_attachment"
    frozen_file = snapshot["material_paths"][0]
    assert frozen_file.read_bytes() == b"frozen plan"

    context.path_params["attachment_id"] = attachment["id"]
    result = asyncio.run(handlers.delete_attachment(Request(), context))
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


def test_prequeue_snapshot_freezes_unreadable_selected_file_without_parsing(tmp_path: Path, monkeypatch) -> None:
    context = _context(tmp_path)
    standard_dir = Path(context.host.config["standards_dir"]) / "standards" / "broken-pdf"
    standard_dir.mkdir(parents=True)
    original = standard_dir / "original.pdf"
    original.write_bytes(b"not actually a pdf")
    (standard_dir / "standard.json").write_text(json.dumps({
        "id": "broken-pdf", "file_name": "broken.pdf", "file_path": str(original),
        "sha256": "", "kind": "supplement",
    }), encoding="utf-8")

    def fake_snapshot_rules(_host, destination, _selected=None):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "config.json").write_text("{}", encoding="utf-8")
        return {"rules_dir": str(destination), "builtin_sha256": "base", "packs": [],
                "rule_ids": ["R46"], "labels": ["内置"]}

    monkeypatch.setattr(standards_service, "_snapshot_rules", fake_snapshot_rules)
    snapshot = standards_service.snapshot_audit_library(
        context.host, tmp_path / "frozen" / "library", standard_ids=["broken-pdf"],
        prepare_materials=False,
    )
    assert snapshot["material_paths"][0].read_bytes() == b"not actually a pdf"
    assert snapshot["manifest"]["materials"][0]["source"] == "shared_standard"
