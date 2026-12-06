# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Chat tool adapter for the Ops Advisory version review."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parents[3] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from ops_advisory.service import ReviewRequestError, review_versions  # noqa: E402


async def review(ctx: Any, *, items: list, check_cve: bool = True, cache_only: bool = False,
                 provider_context: Any = None) -> dict[str, Any]:
    """Review OS and software versions through the same pipeline as the HTTP API.

    ``provider_context`` is injected by AtlasClaw and is not part of the tool schema.
    """
    if provider_context is None:
        return {"success": False, "error": {"code": "provider_context_unavailable",
                                            "message": "AtlasClaw Host API 1.1 is required"}}
    try:
        return await review_versions(provider_context, items=items, check_cve=check_cve, cache_only=cache_only)
    except ReviewRequestError as exc:
        return {"success": False, "error": {"code": exc.code, "message": exc.detail}}
