# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Contracts between the shared review pipeline, its domains and the AtlasClaw host."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


@dataclass(frozen=True)
class Analysis:
    """One validated model answer for one identity.

    ``cacheable`` is False when the answer is incomplete (unknown conclusions
    without sources, format warnings, or a transient failure); such answers are
    returned once and never published to the shared cache.
    """

    report: dict[str, Any]
    cacheable: bool


@dataclass(frozen=True)
class DerivedEntry:
    """A result for another namespace implied by a completed analysis."""

    namespace: str
    identity: dict[str, str]
    payload: dict[str, Any]


@dataclass(frozen=True)
class Prompt:
    system_prompt: str
    prompt: str


@dataclass
class ReviewOptions:
    """Domain-specific mode resolved from the request, such as ``cve`` or ``support``."""

    mode: str
    cache_only: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class Domain(Protocol):
    """One review capability, such as version lifecycle and advisories.

    The pipeline owns de-duplication, shared caching, leases, the single model
    call and response assembly. A domain owns only its identity rules, prompt,
    answer validation and domain freshness.
    """

    name: str

    def normalize(self, raw: Any) -> dict[str, str]:
        """Return the canonical identity; raise ValueError for an invalid item."""

    def key(self, identity: dict[str, str]) -> str:
        """Return the canonical cache key of an identity."""

    def namespace(self, options: ReviewOptions) -> str:
        """Return the provider-local cache namespace for this mode."""

    def is_fresh(self, payload: dict[str, Any], options: ReviewOptions, today: str, *,
                 identity: Optional[dict[str, str]] = None) -> bool:
        """Reject a cached payload for domain reasons beyond time-based expiry."""

    def reference(self, identity: dict[str, str], options: ReviewOptions, today: str) -> Optional[dict[str, Any]]:
        """Return a complete locally reviewed report that needs no model call, if any."""

    def prompt(self, identities: list[dict[str, str]], options: ReviewOptions, today: str) -> Prompt:
        """Build one request covering every identity, addressed by list index."""

    def parse(self, output: str, identities: list[dict[str, str]], options: ReviewOptions,
              today: str) -> dict[int, Analysis | Exception]:
        """Validate the model output into one analysis or error per index."""

    def present(self, identity: dict[str, str], report: dict[str, Any], options: ReviewOptions,
                today: str) -> dict[str, Any]:
        """Return the report as shown to the caller (for example with reviewed vendor facts)."""

    def derived(self, identity: dict[str, str], report: dict[str, Any],
                options: ReviewOptions, today: str) -> list[DerivedEntry]:
        """Return results for other namespaces implied by a cacheable analysis."""


class CacheEntry(Protocol):
    payload: dict[str, Any]
    checked_at_iso: str
    expires_at_iso: Optional[str]


class Cache(Protocol):
    """Subset of AtlasClaw ``host.cache`` used by the pipeline."""

    async def get_ttl(self, namespace: str) -> Optional[int]: ...
    async def lookup(self, namespace: str, keys: list[str], *, valid: Any = None) -> dict[str, CacheEntry]: ...
    async def claim(self, namespace: str, key: str, owner: str, *, valid: Any = None) -> Any: ...
    async def renew(self, namespace: str, key: str, owner: str) -> bool: ...
    async def release(self, namespace: str, key: str, owner: str) -> None: ...
    async def store(self, namespace: str, key: str, owner: str, payload: dict[str, Any]) -> Optional[CacheEntry]: ...
    async def put(self, namespace: str, key: str, payload: dict[str, Any]) -> Optional[CacheEntry]: ...


class GroundedModel(Protocol):
    """Single model call using optional live web search (``run_grounded_text``)."""

    async def __call__(self, prompt: Prompt) -> str: ...
