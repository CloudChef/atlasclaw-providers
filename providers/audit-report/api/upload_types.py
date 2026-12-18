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


def validate_upload(path: Path, filename: str) -> str:
    """Check an upload's suffix and existing report container requirements.

    Args:
        path: Temporary uploaded file.
        filename: Original filename used for the suffix whitelist.

    Returns:
        Normalized accepted extension. Parsing remains in the existing workflow.

    Raises:
        ValueError: Unsupported suffix, empty file, executable signature, or invalid PDF/DOCX header.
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
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid DOCX package") from exc
        if "[Content_Types].xml" not in names or not any(name.startswith("word/") for name in names):
            raise ValueError("Invalid DOCX package")
    return extension
