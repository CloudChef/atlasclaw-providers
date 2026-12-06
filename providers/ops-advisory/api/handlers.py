# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""HTTP handlers for the Ops Advisory provider extension."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from ops_advisory.service import ReviewRequestError, review_versions  # noqa: E402

_FIELDS = frozenset({"items", "check_cve", "cache_only"})


async def create_version_review(request: Any, context: Any) -> dict[str, Any]:
    """``POST version-reviews``: review OS and software versions.

    Body: ``{"items": [...], "check_cve": true, "cache_only": false}``.
    Cache hits and ``cache_only`` requests make no model call.
    """
    try:
        body = json.loads(await request.body() or b"null")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewRequestError("Request body must be JSON") from exc
    if not isinstance(body, dict):
        raise ReviewRequestError("Request body must be a JSON object")
    unknown = sorted(set(body) - _FIELDS)
    if unknown:
        raise ReviewRequestError(f"Unknown fields: {', '.join(unknown)}")
    return await review_versions(
        context,
        items=body.get("items"),
        check_cve=body.get("check_cve", True),
        cache_only=body.get("cache_only", False),
    )
