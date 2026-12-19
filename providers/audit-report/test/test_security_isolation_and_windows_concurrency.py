# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Regression tests for 4-dimension hardening: isolation, security, performance, and Windows concurrency."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from core_db_test_support import LazyCoreDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "api", ROOT / "skills" / "audit-report" / "scripts", ROOT / "skills" / "document-desensitize" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import admin_audit_service  # noqa: E402
import audit_preparation  # noqa: E402
import bg_executors  # noqa: E402
import desensitization_service  # noqa: E402
from errors import ProviderError  # noqa: E402
import extract_report  # noqa: E402
import handlers  # noqa: E402
import standards_service  # noqa: E402
import upload_types  # noqa: E402


class _FakeUpload:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self._buf = io.BytesIO(data)

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)


class _FakeRequest:
    def __init__(
        self,
        *,
        query_params: dict[str, str] | None = None,
        payload: dict | None = None,
        form_data: dict | None = None,
        headers: dict[str, str] | None = None,
        client_host: str | None = "127.0.0.1",
    ) -> None:
        self.query_params = query_params or {}
        self._payload = payload
        self._form_data = form_data or {}
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.client = SimpleNamespace(host=client_host) if client_host is not None else None

    async def json(self):
        if self._payload is None:
            raise ValueError("No JSON body")
        return self._payload

    async def form(self):
        return self._form_data


def _make_context(
    tmp_path: Path,
    *,
    user_id: str = "alice",
    admin: bool = False,
    roles: tuple[str, ...] = (),
    operations: tuple[str, ...] | None = None,
) -> SimpleNamespace:
    data_dir = tmp_path / "reports" / "tenant-a" / user_id
    data_dir.mkdir(parents=True, exist_ok=True)
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True, exist_ok=True)
    if operations is None:
        operations = (
            ("@provider_user", "library.access", "library.manage", "library.tags.manage", "library.access.manage", "audit.trail.view")
            if admin
            else ("@provider_user", "library.access")
        )
    host = SimpleNamespace(
        data_dir=data_dir,
        shared_data_dir=shared_dir,
        config={"standards_dir": str(shared_dir)},
        user=SimpleNamespace(user_id=user_id, display_name=user_id, tenant_id="tenant-a", is_admin=admin),
    )
    ctx = SimpleNamespace(
        host=host,
        user_id=user_id,
        is_admin=admin,
        effective_role_ids=roles,
        allowed_operations=operations,
        provider_type="audit-report",
        provider_instance="default",
        path_params={},
    )
    host.db = LazyCoreDB(ctx)
    return ctx


def _build_pdf_bytes(text: str) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((48, 72), text, fontname="china-ss", fontsize=12)
        return doc.tobytes()


@pytest.mark.asyncio
async def test_non_manager_never_accesses_raw_shared_standard_via_download_or_preview(tmp_path: Path) -> None:
    admin = _make_context(tmp_path, user_id="admin", admin=True)
    reader = _make_context(tmp_path, user_id="bob", admin=False, roles=("role-qa",))

    secret_client = "委托单位：绝密星辰汽车电子有限公司\n审核规则：1. 核对样品编号与报告编号一致性。"
    std_id = "std-secret-rule"
    std_dir = standards_service.standard_dir(admin.host, std_id)
    std_dir.mkdir(parents=True, exist_ok=True)
    raw_std_path = std_dir / "original.md"
    raw_bytes = secret_client.encode("utf-8")
    raw_std_path.write_bytes(raw_bytes)
    raw_sha = hashlib.sha256(raw_bytes).hexdigest()

    await standards_service.create_standard(
        admin.host,
        standard_id=std_id,
        file_name="企业保密审核规范.md",
        file_path=raw_std_path,
        extension=".md",
        size=len(raw_bytes),
        sha256=raw_sha,
        pages=None,
        uploader="admin",
        material_type="audit_rules",
    )
    await standards_service.batch_update(
        admin,
        [std_id],
        action="access",
        role_ids=[{"id": "role-qa", "scope": "tenant-a", "add": True}],
    )

    # While standard is still "preparing" (not yet desensitized), non-manager download must be blocked (409)
    await standards_service.update_standard(admin.host, std_id, desensitization_status="preparing")
    reader.path_params = {"standard_id": std_id}
    with pytest.raises(ProviderError) as preparing_err:
        await handlers.download_standard(_FakeRequest(), reader)
    assert preparing_err.value.status_code == 409
    assert preparing_err.value.code == "standard_not_desensitized"

    # Pre-desensitize the standard
    manifest = desensitization_service.pre_desensitize_standard_sync(
        std_dir, raw_std_path, "企业保密审核规范.md",
        ocr_cache_dir=desensitization_service._ocr_cache_root(admin.host),
    )
    await desensitization_service._persist_standard_desensitization_metadata(admin.host, std_id, manifest)
    assert "绝密星辰汽车电子有限公司" not in Path(manifest["desensitized_path"]).read_text(encoding="utf-8")

    # 1. Non-manager downloading /standards/{id}/file gets DESENSITIZED bytes; admin gets raw original
    dl_reader = await handlers.download_standard(_FakeRequest(), reader)
    assert "绝密星辰汽车电子有限公司" not in dl_reader.body.decode("utf-8")
    admin.path_params = {"standard_id": std_id}
    dl_admin = await handlers.download_standard(_FakeRequest(), admin)
    assert "绝密星辰汽车电子有限公司" in dl_admin.body.decode("utf-8")

    # 2. Non-manager calling get_standard_desensitization & preview?mode=original never sees raw text or diff "before"
    std_meta_reader = await handlers.get_standard_desensitization(_FakeRequest(), reader)
    assert std_meta_reader["can_manage"] is False
    assert "绝密星辰汽车电子有限公司" not in json.dumps(std_meta_reader, ensure_ascii=False)

    prev_std_reader = await handlers.preview_standard_desensitization(
        _FakeRequest(query_params={"mode": "original"}), reader,
    )
    prev_std_json = json.loads(prev_std_reader.body.decode("utf-8"))
    assert prev_std_json["mode"] == "desensitized"
    assert "绝密星辰汽车电子有限公司" not in json.dumps(prev_std_json, ensure_ascii=False)

    # 3. Non-manager preparing their own report with this shared standard:
    #    Own report keeps has_original_compare=True, while shared standard has_original_compare=False & no raw preview!
    own_pdf = _build_pdf_bytes("委托单位：读者自有送检单位有限公司\n报告编号：GDTSQ2600001")
    uploaded_doc = await handlers.upload_document(
        _FakeRequest(form_data={"file": _FakeUpload("自有报告.pdf", own_pdf)}),
        reader,
    )
    doc_id = uploaded_doc["id"]
    reader.path_params = {"document_id": doc_id}
    await handlers.prepare_document_desensitization(
        _FakeRequest(payload={"standard_ids": [std_id], "attachment_ids": [], "sync": True}),
        reader,
    )
    bundle_pub = await handlers.get_document_desensitization(_FakeRequest(), reader)
    rpt_pub = next(i for i in bundle_pub["items"] if i["category"] == "report")
    std_pub = next(i for i in bundle_pub["items"] if i["category"] == "standard")
    assert rpt_pub["has_original_compare"] is True
    assert std_pub["has_original_compare"] is False
    assert "绝密星辰汽车电子有限公司" not in json.dumps(std_pub, ensure_ascii=False)

    reader.path_params = {"document_id": doc_id, "item_id": f"std_{std_id}"}
    prev_item_resp = await handlers.preview_document_desensitization_item(
        _FakeRequest(query_params={"mode": "original"}),
        reader,
    )
    prev_item_json = json.loads(prev_item_resp.body.decode("utf-8"))
    assert prev_item_json["mode"] == "desensitized"
    assert "绝密星辰汽车电子有限公司" not in json.dumps(prev_item_json, ensure_ascii=False)


@pytest.mark.asyncio
async def test_personal_ocr_cache_is_isolated_per_document_and_hardlinks_are_not_shared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PIL import Image

    admin = _make_context(tmp_path, user_id="admin", admin=True)
    alice = _make_context(tmp_path, user_id="alice", admin=False, roles=("role-a",))

    std_id = "std-rule-1"
    std_dir = standards_service.standard_dir(admin.host, std_id)
    std_dir.mkdir(parents=True, exist_ok=True)
    std_file = std_dir / "original.md"
    std_bytes = "1. 检查温度记录。".encode("utf-8")
    std_file.write_bytes(std_bytes)
    std_sha = hashlib.sha256(std_bytes).hexdigest()
    await standards_service.create_standard(
        admin.host, standard_id=std_id, file_name="基础规则.md", file_path=std_file,
        extension=".md", size=len(std_bytes), sha256=std_sha, pages=None,
        uploader="admin", material_type="audit_rules",
    )
    await standards_service.batch_update(
        admin, [std_id], action="access", role_ids=[{"id": "role-a", "scope": "tenant-a", "add": True}],
    )
    std_manifest = desensitization_service.pre_desensitize_standard_sync(std_dir, std_file, "基础规则.md")
    await desensitization_service._persist_standard_desensitization_metadata(admin.host, std_id, std_manifest)

    # Stub offline OCR engine so image attachment triggers OCR cache persistence
    skill = desensitization_service._load_desensitize_skill()

    class _FakeOcrEngine:
        def detect_and_recognize(self, _img, **_kwargs):
            return [{"text": "委托单位：爱丽丝私有客户有限公司", "bbox": [0.1, 0.1, 0.8, 0.25], "confidence": 0.99}]

    monkeypatch.setattr(skill["visual"], "get_ocr_engine", lambda *_a, **_kw: _FakeOcrEngine())

    doc_resp = await handlers.upload_document(
        _FakeRequest(form_data={"file": _FakeUpload("report.pdf", _build_pdf_bytes("报告编号：GDTSQ260002"))}),
        alice,
    )
    doc_id = doc_resp["id"]
    alice.path_params = {"document_id": doc_id}

    img_buf = io.BytesIO()
    Image.new("RGB", (240, 120), (255, 255, 255)).save(img_buf, format="PNG")
    att_resp = await handlers.upload_attachment(
        _FakeRequest(form_data={"file": _FakeUpload("sample-photo.png", img_buf.getvalue())}),
        alice,
    )

    await handlers.prepare_document_desensitization(
        _FakeRequest(payload={"standard_ids": [std_id], "attachment_ids": [att_resp["id"]], "sync": True}),
        alice,
    )

    doc_dir = Path(alice.host.data_dir) / "documents" / doc_id
    shared_ocr_dir = standards_service.shared_root(alice.host) / ".ocr-cache"
    doc_ocr_dir = doc_dir / ".ocr-cache"

    # Personal OCR cache lives strictly under alice's doc_dir/.ocr-cache, NOT _shared/.ocr-cache!
    assert doc_ocr_dir.is_dir() and any(doc_ocr_dir.glob("*.json"))
    assert not shared_ocr_dir.exists() or not any(shared_ocr_dir.glob("*.json"))

    # Verify _link_or_copy did NOT create NTFS hardlinks between _shared standard and alice's attempt bundle
    shared_des_path = Path(std_manifest["desensitized_path"])
    assert os.stat(shared_des_path).st_nlink == 1

    # Deleting alice's document physically destroys doc_dir/.ocr-cache as well
    await handlers.delete_document(_FakeRequest(), alice)
    assert not doc_dir.exists()
    assert not doc_ocr_dir.exists()


def test_windows_replace_with_retry_recovers_from_transient_winerror_32(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "fresh.tmp"
    dst = tmp_path / "target.json"
    src.write_text('{"ok": true}', encoding="utf-8")
    dst.write_text('{"ok": false}', encoding="utf-8")

    real_replace = os.replace
    attempts = {"count": 0}

    def _flaky_replace(s, d):
        attempts["count"] += 1
        if attempts["count"] <= 3:
            err = PermissionError("The process cannot access the file because it is being used by another process")
            err.winerror = 32  # type: ignore[attr-defined]
            raise err
        return real_replace(s, d)

    monkeypatch.setattr(os, "replace", _flaky_replace)
    audit_preparation._replace_with_retry(src, dst, retries=6)
    assert attempts["count"] == 4
    assert not src.exists()
    assert json.loads(dst.read_text(encoding="utf-8")) == {"ok": True}


def test_ooxml_zip_bomb_rejected_before_xml_memory_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    bomb_docx = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        # Highly compressible 4 MB XML payload tested against tightened 1 MB threshold
        zf.writestr("word/document.xml", "<w:document>" + ("A" * (4 * 1024 * 1024)) + "</w:document>")

    monkeypatch.setattr(upload_types, "MAX_ZIP_XML_ENTRY_BYTES", 1 * 1024 * 1024)
    with pytest.raises(ValueError, match="exceeds maximum uncompressed size"):
        upload_types.validate_upload(bomb_docx, "bomb.docx")

    monkeypatch.setattr(extract_report, "_MAX_OOXML_XML_BYTES", 1 * 1024 * 1024)
    with pytest.raises(ValueError, match="exceeds safe"):
        extract_report._prepare_docx_for_libreoffice(bomb_docx, tmp_path)


@pytest.mark.asyncio
async def test_client_ip_spoofing_guard_and_csv_formula_injection_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ATLASCLAW_TRUST_PROXY_HEADERS", raising=False)

    # Direct non-loopback client cannot spoof X-Forwarded-For
    untrusted_req = _FakeRequest(
        headers={"X-Forwarded-For": "10.99.88.77", "X-Real-IP": "10.99.88.77"},
        client_host="192.168.12.55",
    )
    assert admin_audit_service._extract_client_ip(untrusted_req) == "192.168.12.55"

    # Loopback local reverse proxy can forward X-Forwarded-For
    loopback_req = _FakeRequest(
        headers={"X-Forwarded-For": "192.168.12.88, 127.0.0.1"},
        client_host="127.0.0.1",
    )
    assert admin_audit_service._extract_client_ip(loopback_req) == "192.168.12.88"

    # CSV export neutralizes leading =, +, -, @ formula triggers
    admin = _make_context(tmp_path, user_id="admin", admin=True)
    await admin_audit_service.record_event(
        admin,
        request=untrusted_req,
        category="document",
        action="document.upload",
        target_type="document",
        target_id="doc-csv-1",
        target_name="=cmd|' /C calc'!A0.pdf",
        summary="+SUM(1,2) 恶意公式测试",
    )
    csv_bytes, _fname = await admin_audit_service.export_audit_csv(admin, loopback_req, kind="events")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "'=cmd|' /C calc'!A0.pdf" in csv_text
    assert "'+SUM(1,2) 恶意公式测试" in csv_text
    assert "192.168.12.55" in csv_text


@pytest.mark.asyncio
async def test_dedicated_preview_and_admin_executors_use_isolated_thread_prefixes() -> None:
    preview_thread = await bg_executors.run_in_bg_preview(lambda: threading.current_thread().name)
    admin_thread = await bg_executors.run_in_bg_admin(lambda: threading.current_thread().name)
    desens_thread = await bg_executors.run_in_bg_desens(lambda: threading.current_thread().name)
    audit_thread = await bg_executors.run_in_bg_audit(lambda: threading.current_thread().name)

    assert preview_thread.startswith("audit-bg-preview")
    assert admin_thread.startswith("audit-bg-admin")
    assert desens_thread.startswith("audit-bg-desens")
    assert audit_thread.startswith("audit-bg-worker")
