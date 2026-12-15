#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backward-compatible shim delegating to the reusable `document-desensitize` skill."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from desensitize_skill_loader import ensure_desensitize_scripts_on_path  # noqa: E402

_DESENS_SCRIPTS = ensure_desensitize_scripts_on_path()
_IMPL_PATH = _DESENS_SCRIPTS / "desensitize_report.py"
_SPEC = importlib.util.spec_from_file_location("_document_desensitize_report_impl", _IMPL_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"Cannot load document-desensitize implementation from {_IMPL_PATH}")
_IMPL = importlib.util.module_from_spec(_SPEC)
sys.modules["_document_desensitize_report_impl"] = _IMPL
_SPEC.loader.exec_module(_IMPL)

# Re-export all public and helper attributes so existing imports & tests stay 100% compatible.
for _name in dir(_IMPL):
    if _name.startswith("__") and _name.endswith("__"):
        continue
    globals()[_name] = getattr(_IMPL, _name)


if __name__ == "__main__":
    raise SystemExit(_IMPL.main())
