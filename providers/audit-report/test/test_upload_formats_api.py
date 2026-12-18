# -*- coding: utf-8 -*-
"""Upload routes enforce the shared extension and payload validation contract."""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import handlers  # noqa: E402
import standards_service  # noqa: E402
from upload_types import SUPPORTED_SUFFIXES, validate_upload  # noqa: E402
from errors import ProviderError  # noqa: E402
from core_db_test_support import LazyCoreDB  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


class Upload:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self.data = data

    async def read(self, size: int) -> bytes:
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


class Request:
    query_params = {}

    def __init__(self, upload: Upload) -> None:
        self.upload = upload

    async def form(self) -> dict:
        return {"file": self.upload}


def _context(tmp_path: Path) -> SimpleNamespace:
    host = SimpleNamespace(
        data_dir=tmp_path / "data" / "alice",
        config={"reports_dir": str(tmp_path / "reports"), "standards_dir": str(tmp_path / "shared")},
        user=SimpleNamespace(user_id="alice", tenant_id="tenant-a"),
    )
    context = SimpleNamespace(
        host=host, user_id="alice", provider_type="audit-report", provider_instance="default",
        path_params={}, is_admin=True,
    )
    host.db = LazyCoreDB(context)
    context.allowed_operations = ("@provider_user", "library.manage", "library.tags.manage", "library.access.manage")
    return context


def _zip_payload(extension: str) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        if extension == ".docx":
            archive.writestr("word/document.xml", "<document/>")
        else:
            archive.writestr("xl/workbook.xml", "<workbook/>")
    return stream.getvalue()


def _image_payload(extension: str) -> bytes:
    formats = {
        ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".bmp": "BMP",
        ".tif": "TIFF", ".tiff": "TIFF", ".gif": "GIF",
    }
    image = Image.new("RGB", (2, 2), "white")
    stream = io.BytesIO()
    image.save(stream, format=formats[extension])
    return stream.getvalue()


def _payload(extension: str) -> bytes:
    if extension == ".pdf":
        import pymupdf
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((40, 60), "report")
            return pdf.tobytes()
    if extension in {".doc", ".wps", ".xls", ".et"}:
        return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(32)
    if extension in {".docx", ".xlsx", ".xlsm"}:
        if extension == ".docx":
            return _zip_payload(extension)
        from openpyxl import Workbook
        stream = io.BytesIO()
        workbook = Workbook()
        workbook.active["A1"] = "data"
        workbook.save(stream)
        return stream.getvalue()
    if extension in {".md", ".markdown", ".txt"}:
        return b"# Valid upload\n"
    if extension == ".json":
        return json.dumps({"ok": True}).encode()
    if extension == ".xml":
        return b"<root>ok</root>"
    return _image_payload(extension)


@pytest.mark.parametrize("extension", sorted(SUPPORTED_SUFFIXES))
def test_shared_validator_accepts_every_supported_upload_type(tmp_path: Path, extension: str) -> None:
    source = tmp_path / f"sample{extension}"
    source.write_bytes(_payload(extension))
    assert validate_upload(source, source.name) == extension


@pytest.mark.asyncio
@pytest.mark.parametrize("extension", sorted(SUPPORTED_SUFFIXES))
@pytest.mark.parametrize("entrance", ["report", "standard", "attachment"])
async def test_all_upload_entrances_store_each_validated_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extension: str, entrance: str,
) -> None:
    context = _context(tmp_path)
    monkeypatch.setattr(handlers, "_schedule_prepare", lambda *_args: None)
    filename = f"Sample{extension.upper()}"
    payload = _payload(extension)
    request = Request(Upload(filename, payload))

    if entrance == "report":
        if extension not in handlers.REPORT_ALLOWED_EXTENSIONS:
            with pytest.raises(ProviderError) as err:
                await handlers.upload_document(request, context)
            assert err.value.code == "unsupported_file"
            assert "PDF" in str(err.value) and "WPS" in str(err.value).upper()
            return
        result = await handlers.upload_document(request, context)
        stored = Path((await handlers._store(context).get(result["id"], "alice"))["file_path"])
    elif entrance == "standard":
        result = await handlers.upload_standard(request, context)
        stored = Path((await standards_service.get_standard(context.host, result["id"]))["file_path"])
    else:
        source = tmp_path / "report.pdf"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(_payload(".pdf"))
        document = await HostDocumentRepository(context.host).create({
            "id": "report-1", "user_id": "alice", "file_name": "report.pdf",
            "file_path": str(source), "extension": ".pdf", "size": source.stat().st_size, "sha256": "source-hash",
        })
        context.path_params = {"document_id": document["id"]}
        result = await handlers.upload_attachment(request, context)
        stored = Path((await handlers._store(context).get_attachment("report-1", result["id"], "alice"))["file_path"])

    assert stored.suffix == extension
    assert stored.is_file()
    assert stored.read_bytes() == payload


@pytest.mark.asyncio
@pytest.mark.parametrize("entrance", ["report", "standard", "attachment"])
async def test_executable_payload_is_rejected_without_record_or_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrance: str,
) -> None:
    context = _context(tmp_path)
    monkeypatch.setattr(handlers, "_schedule_prepare", lambda *_args: None)
    if entrance == "attachment":
        source = tmp_path / "report.pdf"
        source.write_bytes(_payload(".pdf"))
        document = await HostDocumentRepository(context.host).create({
            "id": "report-1", "user_id": "alice", "file_name": "report.pdf",
            "file_path": str(source), "extension": ".pdf", "size": source.stat().st_size, "sha256": "source-hash",
        })
        context.path_params = {"document_id": document["id"]}

    bad_name = "payload.pdf" if entrance == "report" else "payload.txt"
    request = Request(Upload(bad_name, b"MZ\x90\x00malware"))
    endpoint = {
        "report": handlers.upload_document,
        "standard": handlers.upload_standard,
        "attachment": handlers.upload_attachment,
    }[entrance]
    with pytest.raises(ProviderError) as error:
        await endpoint(request, context)
    assert error.value.code == "invalid_document"

    if entrance == "report":
        assert not list(handlers.report_data_dir(context.host).glob("documents/*/original.*"))
        assert (await handlers._store(context).list("alice"))["total"] == 0
    elif entrance == "standard":
        assert await standards_service.list_standards(context.host) == []
        assert not list(standards_service.standards_root(context.host).glob("*/original.*"))
    else:
        assert await handlers._store(context).list_attachments("report-1", "alice") == []
        assert not list(handlers._document_dir(context, "report-1").glob("attachments/*/original.*"))


@pytest.mark.asyncio
async def test_unlisted_executable_suffix_is_rejected_before_storage(tmp_path: Path) -> None:
    context = _context(tmp_path)
    with pytest.raises(ProviderError) as error:
        await handlers.upload_document(Request(Upload("program.exe", b"MZ\x90\x00")), context)
    assert error.value.code == "unsupported_file"
    assert not list(handlers.report_data_dir(context.host).glob("documents/*"))
