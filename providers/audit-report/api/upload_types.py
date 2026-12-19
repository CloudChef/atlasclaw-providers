# -*- coding: utf-8 -*-
"""Shared upload acceptance for report, library and attachment routes."""
from __future__ import annotations

import zipfile
from pathlib import Path

SUPPORTED_SUFFIXES = frozenset({
    ".pdf", ".doc", ".docx", ".wps", ".md", ".markdown", ".txt", ".xls", ".xlsx", ".xlsm", ".et",
    ".json", ".xml", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif",
})

REPORT_DOCUMENT_SUFFIXES = frozenset({".pdf", ".docx", ".doc", ".wps"})
WORD_DOCUMENT_SUFFIXES = frozenset({".docx", ".doc", ".wps"})
LEGACY_WORD_SUFFIXES = frozenset({".doc", ".wps"})
SPREADSHEET_DOCUMENT_SUFFIXES = frozenset({".xlsx", ".xlsm", ".xls", ".et"})
LEGACY_SPREADSHEET_SUFFIXES = frozenset({".xls", ".et"})

MAX_ZIP_ENTRY_COUNT = 10_000
MAX_ZIP_TOTAL_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_ZIP_XML_ENTRY_BYTES = 128 * 1024 * 1024


def _inspect_zip_container(path: Path) -> set[str]:
    """Validate ZIP/OOXML structure and reject decompression bombs before XML parsing."""
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid OOXML/ZIP package") from exc
    if len(infos) > MAX_ZIP_ENTRY_COUNT:
        raise ValueError("Archive contains too many entries")
    total_uncompressed = 0
    names: set[str] = set()
    for info in infos:
        names.add(info.filename)
        entry_size = max(0, int(info.file_size or 0))
        total_uncompressed += entry_size
        if total_uncompressed > MAX_ZIP_TOTAL_UNCOMPRESSED_BYTES:
            raise ValueError("Archive exceeds maximum uncompressed size")
        lower_name = info.filename.lower()
        if (lower_name.endswith(".xml") or lower_name.endswith(".rels")) and entry_size > MAX_ZIP_XML_ENTRY_BYTES:
            raise ValueError("Archive XML entry exceeds maximum uncompressed size")
    return names


def validate_upload(path: Path, filename: str) -> str:
    """Check an upload's suffix and existing report container requirements.

    Args:
        path: Temporary uploaded file.
        filename: Original filename used for the suffix whitelist.

    Returns:
        Normalized accepted extension. Parsing remains in the existing workflow.

    Raises:
        ValueError: Unsupported suffix, empty file, executable signature, zip bomb, or invalid PDF/DOCX header.
        OSError: The temporary file cannot be read.
    """
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_SUFFIXES:
        raise ValueError("Unsupported file type")
    if path.stat().st_size <= 0:
        raise ValueError("The uploaded file is empty")
    with path.open("rb") as stream:
        head = stream.read(8)
    if head.startswith((b"MZ", b"\x7fELF", b"#!")):
        raise ValueError("Executable files are not accepted")
    if extension == ".pdf" and not head.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF header")
    if extension == ".docx":
        names = _inspect_zip_container(path)
        if "[Content_Types].xml" not in names or not any(name.startswith("word/") for name in names):
            raise ValueError("Invalid DOCX package")
    elif extension in {".xlsx", ".xlsm"}:
        names = _inspect_zip_container(path)
        if "[Content_Types].xml" not in names or not any(name.startswith("xl/") for name in names):
            raise ValueError("Invalid XLSX package")
    elif head.startswith(b"PK\x03\x04"):
        _inspect_zip_container(path)
    return extension
