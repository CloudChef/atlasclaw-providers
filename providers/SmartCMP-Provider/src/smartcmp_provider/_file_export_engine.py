# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""Leaf loader for the shared provider-agnostic atlasclaw_file_export engine.

Imports ``atlasclaw_file_export.engine`` through standard Python packaging when
installed, or registers the sibling ``skills/file-export/src`` directory once
when running directly from an AtlasClaw extensions checkout.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from atlasclaw_file_export import engine as _engine
except ModuleNotFoundError as exc:
    if exc.name not in ("atlasclaw_file_export", "atlasclaw_file_export.engine"):
        raise
    _sibling_src = Path(__file__).resolve().parents[4] / "skills" / "file-export" / "src"
    if not (_sibling_src / "atlasclaw_file_export" / "engine.py").is_file():
        raise RuntimeError(
            "Shared export engine 'atlasclaw_file_export' is not installed and sibling "
            "skills/file-export/src was not found."
        ) from exc
    if str(_sibling_src) not in sys.path:
        sys.path.insert(0, str(_sibling_src))
    from atlasclaw_file_export import engine as _engine

ExportFormat = _engine.ExportFormat
ExportSheet = _engine.ExportSheet
ExportSpec = _engine.ExportSpec
ExportedFileResult = _engine.ExportedFileResult
XML_ILLEGAL_CHARACTERS = _engine.XML_ILLEGAL_CHARACTERS
contains_cjk = _engine.contains_cjk
detect_zh_report = _engine.detect_zh_report
display_width = _engine.display_width
export_file = _engine.export_file
format_display = _engine.format_display
humanize_label = _engine.humanize_label
is_reserved_basename = _engine.is_reserved_basename
markdown_cell = _engine.markdown_cell
safe_title_stem = _engine.safe_title_stem
sanitize_spreadsheet_cell = _engine.sanitize_spreadsheet_cell

__all__ = [
    "ExportFormat",
    "ExportSheet",
    "ExportSpec",
    "ExportedFileResult",
    "XML_ILLEGAL_CHARACTERS",
    "contains_cjk",
    "detect_zh_report",
    "display_width",
    "export_file",
    "format_display",
    "humanize_label",
    "is_reserved_basename",
    "markdown_cell",
    "safe_title_stem",
    "sanitize_spreadsheet_cell",
]
