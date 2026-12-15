#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic loader for the reusable `document-desensitize` skill.

Canonical location: `providers/audit-report/skills/document-desensitize`.
Resolution priority:
  1. Explicit override via env var `ATLASCLAW_DESENSITIZE_SKILL_DIR`
  2. Provider-bundled skill (`providers/audit-report/skills/document-desensitize`)
  3. Optional host-level override (`<atlasclaw_root>/extensions/skills/document-desensitize`)
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROVIDER_ROOT = _SCRIPT_DIR.parents[2]  # providers/audit-report


def resolve_desensitize_skill_dir() -> Path:
    """Resolve the active `document-desensitize` skill directory."""
    candidates: list[Path] = []
    env_dir = os.environ.get("ATLASCLAW_DESENSITIZE_SKILL_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).resolve())

    # Canonical location inside audit-report provider
    candidates.append(_PROVIDER_ROOT / "skills" / "document-desensitize")

    # Optional host standalone skill fallback if installed separately
    for parent in _PROVIDER_ROOT.parents:
        if parent.name == "providers" and parent.parent.name == "extensions":
            candidates.append(parent.parent / "skills" / "document-desensitize")
            break

    for cand in candidates:
        if (cand / "scripts" / "desensitize_bundle.py").is_file():
            return cand
    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(f"document-desensitize skill not found (searched: {searched})")


def ensure_desensitize_scripts_on_path() -> Path:
    scripts_dir = resolve_desensitize_skill_dir() / "scripts"
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return scripts_dir


def load_desensitize_module(module_name: str) -> ModuleType:
    """Import one module from the resolved `document-desensitize/scripts` directory."""
    scripts_dir = ensure_desensitize_scripts_on_path()
    mod_file = (scripts_dir / f"{module_name}.py").resolve()
    existing = sys.modules.get(module_name)
    if existing is not None:
        existing_file = getattr(existing, "__file__", None)
        if existing_file and Path(existing_file).resolve() == mod_file:
            return existing
    spec = importlib.util.spec_from_file_location(module_name, mod_file)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {module_name} from {mod_file}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module
