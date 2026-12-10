# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Entry points shared by the Ops Advisory HTTP API and chat Skill tools.

Both entry points receive the AtlasClaw provider runtime context and call the
same functions here, so results, caching and permissions are identical.
"""

from __future__ import annotations

from typing import Any

from .domains.version_review import VersionReview
from .pipeline import run_review
from .ports import Prompt

VERSION_REVIEW_OPERATION = "version-review.run"
MAX_ITEMS = 100
# Budget inside the 600 s route timeout: wait for other nodes, then one model call.
BUSY_WAIT_SECONDS = 60.0
MODEL_TIMEOUT_SECONDS = 480.0


class ReviewRequestError(ValueError):
    """Invalid request; mapped by Core to an HTTP 4xx error envelope."""

    def __init__(self, detail: str, *, status_code: int = 422, code: str = "invalid_request") -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


def _grounded_model(context: Any):
    async def call(prompt: Prompt) -> str:
        result = await context.run_grounded_text(
            prompt=prompt.prompt,
            system_prompt=prompt.system_prompt,
            timeout_seconds=MODEL_TIMEOUT_SECONDS,
            request_limit=1,
            require_web_search=False,
        )
        return result.output

    return call


async def review_versions(context: Any, *, items: Any, check_cve: Any = True, cache_only: Any = False) -> dict[str, Any]:
    """Review OS and software versions for support lifecycle and, optionally, advisories.

    Args:
        context: AtlasClaw provider runtime context (``host.cache`` and ``run_grounded_text``).
        items: Inventory labels such as ``"Ubuntu 22.04"`` or structured identities.
        check_cve: False returns only support state and EOL/EOS dates.
        cache_only: True reads the shared cache only and never calls a model.

    Raises:
        ReviewRequestError: Invalid request, missing operation grant or cache.
    """
    if not isinstance(items, list) or not items:
        raise ReviewRequestError("items must be a nonempty array")
    if len(items) > MAX_ITEMS:
        raise ReviewRequestError(f"items accepts at most {MAX_ITEMS} entries")
    domain = VersionReview()
    try:
        options = domain.options(check_cve=check_cve, cache_only=cache_only)
    except ValueError as exc:
        raise ReviewRequestError(str(exc)) from exc
    host = getattr(context, "host", None)
    if host is None:
        raise ReviewRequestError("Provider runtime context is unavailable", status_code=503,
                                 code="provider_context_unavailable")
    try:
        host.require_operation(VERSION_REVIEW_OPERATION)
    except PermissionError as exc:
        raise ReviewRequestError("Version review is not authorized", status_code=403,
                                 code="operation_forbidden") from exc
    cache = getattr(host, "cache", None)
    if cache is None:
        raise ReviewRequestError("Shared cache is unavailable; AtlasClaw Host API 1.1 is required",
                                 status_code=503, code="cache_unavailable")
    return await run_review(domain, items, options, cache=cache, model=_grounded_model(context),
                            busy_wait_seconds=BUSY_WAIT_SECONDS)
