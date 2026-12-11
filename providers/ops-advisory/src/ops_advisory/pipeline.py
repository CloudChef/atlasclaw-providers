# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Cache-first review pipeline shared by every Ops Advisory domain.

Flow for one request:

1. normalize and de-duplicate identities (invalid items become errors);
2. answer from locally reviewed references and the cluster-shared cache;
3. stop here for ``cache_only`` or when nothing is missing, so no model is called;
4. take a cluster-wide refresh lease per missing key, renewing it while working;
5. ask the model once for every owned key, validate, store, and release leases;
6. return rows in input order.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from .ports import Analysis, Cache, Domain, Prompt, ReviewOptions

logger = logging.getLogger(__name__)

LEASE_RENEW_SECONDS = 20
DEFAULT_BUSY_WAIT_SECONDS = 60

Model = Callable[[Prompt], Awaitable[str]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _row(identity: dict[str, str], cache: str, checked_at: Optional[str], expires_at: Optional[str],
         report: dict[str, Any]) -> dict[str, Any]:
    return {"item": identity, "cache": cache, "checked_at": checked_at, "expires_at": expires_at, "report": report}


def _failure(identity: dict[str, str], error: BaseException) -> dict[str, Any]:
    """Describe a failure without upstream messages that could carry secrets."""
    failure: dict[str, Any] = {"item": identity, "code": "analysis_failed", "type": type(error).__name__}
    reason = getattr(error, "code", None)
    if isinstance(reason, str) and reason:
        failure["reason"] = reason
    errors = getattr(error, "errors", None)
    if callable(errors):
        try:
            failure["details"] = [
                {"field": ".".join(map(str, item["loc"])), "rule": item["type"]}
                for item in errors(include_input=False, include_context=False)
            ]
        except TypeError:
            pass
    return failure


async def _renew(cache: Cache, namespace: str, key: str, owner: str) -> None:
    while True:
        await asyncio.sleep(LEASE_RENEW_SECONDS)
        if not await cache.renew(namespace, key, owner):
            return


async def run_review(
    domain: Domain,
    items: list[Any],
    options: ReviewOptions,
    *,
    cache: Cache,
    model: Model,
    today: Optional[str] = None,
    busy_wait_seconds: float = DEFAULT_BUSY_WAIT_SECONDS,
) -> dict[str, Any]:
    """Review an inventory through the shared cache and at most one model call.

    Args:
        domain: Review capability.
        items: Raw inventory entries.
        options: Domain mode and ``cache_only``.
        cache: AtlasClaw ``host.cache``.
        model: Grounded model call used only for cache misses.
        today: UTC date override for tests.
        busy_wait_seconds: Total time to wait for other nodes refreshing the same keys.

    Returns:
        ``ttl_seconds``, ordered ``results``, ``needs_analysis``,
        ``analysis_attempts`` and ``errors``.
    """
    today = today or datetime.now(timezone.utc).date().isoformat()
    errors: list[dict[str, Any]] = []
    identities: dict[str, dict[str, str]] = {}
    for raw in items:
        try:
            identity = domain.normalize(raw)
        except ValueError as exc:
            errors.append({"item": raw, "code": "invalid_identity", "message": str(exc)})
            continue
        identities.setdefault(domain.key(identity), identity)

    namespace = domain.namespace(options)
    rows: dict[str, dict[str, Any]] = {}
    for key, identity in identities.items():
        reference = domain.reference(identity, options, today)
        if reference is not None:
            rows[key] = _row(identity, "reference", None, None, reference)

    def valid(entry: Any) -> bool:
        return domain.is_fresh(entry.payload, options, today, identity=identities.get(entry.key))

    misses = [key for key in identities if key not in rows]
    for key, entry in (await cache.lookup(namespace, misses, valid=valid)).items():
        rows[key] = _row(identities[key], "hit", entry.checked_at_iso, entry.expires_at_iso, entry.payload)

    needs: list[str] = [key for key in identities if key not in rows]
    attempts = 0
    if needs and not options.cache_only:
        needs, attempts = await _analyze(domain, options, namespace, identities, needs, rows, errors,
                                         cache=cache, model=model, today=today, valid=valid,
                                         busy_wait_seconds=busy_wait_seconds)

    outstanding = set(needs)
    return {
        "ttl_seconds": await cache.get_ttl(namespace),
        "results": [
            {**rows[key], "report": domain.present(identities[key], rows[key]["report"], options, today)}
            for key in identities if key in rows
        ],
        "needs_analysis": [identities[key] for key in identities if key in outstanding],
        "analysis_attempts": attempts,
        "errors": errors,
    }


async def _analyze(domain: Domain, options: ReviewOptions, namespace: str, identities: dict[str, dict[str, str]],
                   pending: list[str], rows: dict[str, dict[str, Any]], errors: list[dict[str, Any]], *,
                   cache: Cache, model: Model, today: str, valid: Callable[[Any], bool],
                   busy_wait_seconds: float) -> tuple[list[str], int]:
    owner = uuid.uuid4().hex
    owned: list[str] = []
    uncacheable: set[str] = set()
    outstanding: list[str] = []
    renewals: list[asyncio.Task] = []

    async def claim(key: str) -> bool:
        """Claim one key; return True while another node is still refreshing it."""
        result = await cache.claim(namespace, key, owner, valid=valid)
        if result.status == "busy":
            return True
        if result.status == "hit":
            entry = result.entry
            rows[key] = _row(identities[key], "hit", entry.checked_at_iso, entry.expires_at_iso, entry.payload)
        else:
            owned.append(key)
            if result.cacheable:
                renewals.append(asyncio.create_task(_renew(cache, namespace, key, owner)))
            else:
                uncacheable.add(key)
        return False

    try:
        # One request-wide wait budget, so waiting plus the model call fits the caller's deadline.
        # A stable acquisition order avoids lock-order inversions between overlapping batches.
        deadline = time.monotonic() + busy_wait_seconds
        busy = [key for key in sorted(pending) if await claim(key)]
        while busy and time.monotonic() < deadline:
            await asyncio.sleep(1)
            busy = [key for key in busy if await claim(key)]
        for key in busy:
            errors.append({"item": identities[key], "code": "analysis_busy"})
            outstanding.append(key)

        if owned:
            batch = [identities[key] for key in owned]
            try:
                output = await model(domain.prompt(batch, options, today))
                analyses: dict[int, Analysis | Exception] = domain.parse(output, batch, options, today)
            except Exception as exc:  # one model call covers the batch; report it per item
                analyses = dict.fromkeys(range(len(owned)), exc)
            for index, key in enumerate(owned):
                value = analyses.get(index, ValueError("missing_item_report"))
                if isinstance(value, Exception):
                    errors.append(_failure(identities[key], value))
                    outstanding.append(key)
                    continue
                await _publish(domain, options, namespace, key, identities[key], value, rows,
                               cache=cache, owner=owner, cacheable=key not in uncacheable, today=today)
    finally:
        for task in renewals:
            task.cancel()
        await asyncio.gather(*renewals, return_exceptions=True)
        for key in owned:
            try:
                # No-op after a successful store, which already cleared the lease.
                await cache.release(namespace, key, owner)
            except Exception:
                logger.warning("ops-advisory: failed to release cache lease for %s", domain.name, exc_info=True)
    return outstanding, len(owned)


async def _publish(domain: Domain, options: ReviewOptions, namespace: str, key: str, identity: dict[str, str],
                   analysis: Analysis, rows: dict[str, dict[str, Any]], *, cache: Cache, owner: str,
                   cacheable: bool, today: str) -> None:
    stored = None
    if analysis.cacheable and cacheable:
        stored = await cache.store(namespace, key, owner, analysis.report)
    if stored is None:
        rows[key] = _row(identity, "uncached", _now_iso(), None, analysis.report)
        return
    rows[key] = _row(identity, "stored", stored.checked_at_iso, stored.expires_at_iso, analysis.report)
    for derived in domain.derived(identity, analysis.report, options, today):
        try:
            await cache.put(derived.namespace, domain.key(derived.identity), derived.payload)
        except Exception:
            logger.warning("ops-advisory: failed to write derived %s entry", derived.namespace, exc_info=True)
