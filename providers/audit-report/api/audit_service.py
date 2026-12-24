# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Run the audit-report skill through AtlasClaw's configured model bridges.

Each attempt prepares a private desensitized PDF and shared-library snapshot,
then delegates business judgment to skill LLM calls and publishes an editable Word report.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hashlib
import html
import json
import logging
import os
import random
import shutil
import sys
import time
import uuid
import weakref
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_API_DIR = Path(__file__).resolve().parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

import batch_audit
from bg_executors import run_in_bg_audit
import evidence as evidence_module
import standards_service
from storage import report_data_dir
from errors import ProviderError
from store import HostDocumentRepository

logger = logging.getLogger(__name__)
_TASKS: dict[tuple[str, str], tuple[str, asyncio.Task]] = globals().get("_TASKS") or {}
_LOADED_MTIME_NS = Path(__file__).stat().st_mtime_ns if Path(__file__).is_file() else 0

BATCH_ATTEMPTS = 3
AUDIT_SKILL_ID = "audit-report:audit-report"
_STREAM_IDLE_SECONDS = 30.0
_STREAM_GRACE_SECONDS = 120.0
_STREAM_RESCHEDULE_SECONDS = 1.0
_RATE_LIMIT_CLASS_NAMES = frozenset({"ModelRateLimitError", "RateLimitError", "ModelQuotaExceededError"})
_TRANSIENT_NET_CLASS_NAMES = frozenset({
    "APIConnectionError",
    "APITimeoutError",
    "ConnectError",
    "ConnectTimeout",
    "PoolTimeout",
    "ReadError",
    "ReadTimeout",
    "RemoteProtocolError",
    "ServerDisconnectedError",
    "TimeoutError",
    "WriteError",
    "WriteTimeout",
})
_PAYMENT_REQUIRED_TEXT_RE = re.compile(
    r"(?:\bHTTP\s*402\b|\bstatus[_\s=:]*402\b|402\s+Payment\s+Required|payment[_\s]+required|insufficient[_\s]+credits|more\s+credits|can\s+only\s+afford)",
    re.IGNORECASE,
)
_RATE_LIMIT_TEXT_RE = re.compile(
    r"\b(?:ModelRateLimitError|RateLimitError|ModelQuotaExceededError|HTTP\s*429|status[_\s=:]*429|429\s+Too\s+Many\s+Requests)\b",
    re.IGNORECASE,
)
_QUOTA_EXHAUSTED_TEXT_RE = re.compile(
    r"(?:insufficient_quota|quota[_\s]+exceeded|billing_hard_limit|余额不足|配额已用尽|额度不足|信用额度不足)",
    re.IGNORECASE,
)


def _parse_retry_after_seconds(raw_value: Any) -> float | None:
    if raw_value is None or isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, (int, float)):
        val = float(raw_value)
        return val if val >= 0.0 else None
    text = str(raw_value).strip()
    if not text:
        return None
    try:
        val = float(text)
        return val if val >= 0.0 else None
    except ValueError:
        return None


def _format_quota_reset_hint(retry_after_seconds: float | None) -> str:
    if retry_after_seconds is None or retry_after_seconds <= 65.0:
        return ""
    if retry_after_seconds >= 3600.0:
        hours = round(retry_after_seconds / 3600.0, 1)
        hours_txt = f"{int(hours)}" if hours == int(hours) else f"{hours:.1f}"
        return f"（上游返回预计约 {hours_txt} 小时后重置配额）"
    mins = max(1, int(round(retry_after_seconds / 60.0)))
    return f"（上游返回预计约 {mins} 分钟后恢复）"


def _classify_model_call_error(exc: BaseException) -> dict[str, Any]:
    """Inspect wrapped bridge exceptions to distinguish transient 429/5xx from long quota exhaustion."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(chain) < 10:
        seen.add(id(cur))
        chain.append(cur)
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__

    class_names: list[str] = []
    error_codes: list[str] = []
    texts: list[str] = []
    upstream_status: int | None = None
    wrapper_status: int | None = None
    retry_after_seconds: float | None = None

    def _absorb_metadata(meta: Any) -> None:
        nonlocal upstream_status, retry_after_seconds
        if not isinstance(meta, dict):
            return
        raw_up = meta.get("upstream_status")
        if upstream_status is None and isinstance(raw_up, (int, str)):
            try:
                parsed = int(raw_up)
                if 100 <= parsed <= 599:
                    upstream_status = parsed
            except ValueError:
                pass
        if retry_after_seconds is None:
            for key in ("retry-after", "Retry-After", "retry_after"):
                parsed_ra = _parse_retry_after_seconds(meta.get(key))
                if parsed_ra is not None:
                    retry_after_seconds = parsed_ra
                    break

    for node in chain:
        cls_name = type(node).__name__
        if cls_name not in class_names:
            class_names.append(cls_name)
        code = str(getattr(node, "code", "") or "").strip()
        if code and code not in error_codes:
            error_codes.append(code)
        texts.append(str(node))

        _absorb_metadata(getattr(node, "response_metadata", None))
        for chain_item in getattr(node, "exception_chain", None) or ():
            if isinstance(chain_item, str) and chain_item and chain_item not in class_names:
                class_names.append(chain_item)

        diag = getattr(node, "diagnostics", None)
        if isinstance(diag, dict):
            _absorb_metadata(diag.get("response_metadata"))
            for chain_item in diag.get("exception_chain") or ():
                if isinstance(chain_item, str) and chain_item and chain_item not in class_names:
                    class_names.append(chain_item)
            for cause in diag.get("causes") or ():
                if isinstance(cause, dict):
                    c_type = str(cause.get("type") or "").strip()
                    if c_type and c_type not in class_names:
                        class_names.append(c_type)
                    _absorb_metadata(cause.get("response_metadata"))

        resp = getattr(node, "response", None)
        if resp is not None:
            resp_code = getattr(resp, "status_code", None)
            if upstream_status is None and isinstance(resp_code, int) and 100 <= resp_code <= 599:
                upstream_status = resp_code
            headers = getattr(resp, "headers", None)
            if retry_after_seconds is None and hasattr(headers, "get"):
                for key in ("retry-after", "Retry-After"):
                    parsed_ra = _parse_retry_after_seconds(headers.get(key))
                    if parsed_ra is not None:
                        retry_after_seconds = parsed_ra
                        break

        node_status = getattr(node, "status_code", None)
        if isinstance(node_status, int) and 100 <= node_status <= 599:
            if cls_name in {"ProviderHttpRuntimeError", "ProviderError"}:
                if wrapper_status is None:
                    wrapper_status = node_status
            elif upstream_status is None:
                upstream_status = node_status

    combined_text = " | ".join(texts)
    is_payment_required = bool(
        upstream_status == 402
        or wrapper_status == 402
        or _PAYMENT_REQUIRED_TEXT_RE.search(combined_text)
    )
    if is_payment_required:
        upstream_status = 402

    is_rate_limit = bool(
        is_payment_required
        or upstream_status == 429
        or wrapper_status == 429
        or any(name in _RATE_LIMIT_CLASS_NAMES for name in class_names)
        or "model_quota" in error_codes
        or _RATE_LIMIT_TEXT_RE.search(combined_text)
    )
    if is_rate_limit and upstream_status is None:
        upstream_status = 429

    is_quota_keyword = bool(_QUOTA_EXHAUSTED_TEXT_RE.search(combined_text))
    if is_quota_keyword:
        is_rate_limit = True
        if upstream_status is None:
            upstream_status = 429

    is_long_quota_exhausted = bool(
        is_payment_required
        or is_quota_keyword
        or (is_rate_limit and retry_after_seconds is not None and retry_after_seconds > 65.0)
    )

    non_retryable_code = any(
        tok in code
        for code in error_codes
        for tok in ("unavailable", "not_configured", "authz", "invalid", "missing", "incomplete", "empty")
    )
    has_binding_error = "ModelBindingError" in class_names
    is_client_permanent = upstream_status in {400, 401, 403, 404, 422}
    has_transient_net = any(name in _TRANSIENT_NET_CLASS_NAMES for name in class_names)
    has_upstream_5xx = upstream_status in {408, 500, 502, 503, 504}

    is_transient_retryable = bool(
        not isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt))
        and not non_retryable_code
        and not has_binding_error
        and not is_client_permanent
        and not is_long_quota_exhausted
        and (is_rate_limit or has_upstream_5xx or has_transient_net)
    )
    return {
        "upstream_status": upstream_status or wrapper_status,
        "retry_after_seconds": retry_after_seconds,
        "is_payment_required": is_payment_required,
        "is_rate_limit": is_rate_limit,
        "is_long_quota_exhausted": is_long_quota_exhausted,
        "is_transient_retryable": is_transient_retryable,
        "class_names": class_names,
        "error_codes": error_codes,
    }


def max_concurrent_document_audits() -> int:
    """Maximum number of documents executing LLM audit pipelines concurrently per model bucket."""
    try:
        return max(1, int(os.environ.get("AUDIT_MAX_CONCURRENT_DOCUMENTS", "10")))
    except ValueError:
        return 10


def max_bucket_concurrent_calls() -> int:
    """Maximum number of in-flight LLM requests allowed concurrently per model bucket."""
    try:
        return max(2, int(os.environ.get("AUDIT_MODEL_BUCKET_MAX_CALLS", "32")))
    except ValueError:
        return 32


def max_model_call_timeout_seconds() -> float:
    """Return the per-attempt timeout. An explicit operator setting is always a hard limit."""
    try:
        val = float(os.environ.get("AUDIT_MODEL_CALL_TIMEOUT_SECONDS", "480"))
        return max(5.0, val)
    except ValueError:
        return 480.0


async def _run_model_attempt(runner: Any, kwargs: dict[str, Any], *, track_progress: bool) -> Any:
    timeout = max_model_call_timeout_seconds()
    if not track_progress or "AUDIT_MODEL_CALL_TIMEOUT_SECONDS" in os.environ:
        return await asyncio.wait_for(runner(**kwargs), timeout=timeout)

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    hard_limit = deadline + _STREAM_GRACE_SECONDS
    async with asyncio.timeout_at(deadline) as timer:
        def on_stream_progress(kind: str = "") -> None:
            # Older runtimes send untyped events, which may be reasoning only.
            if kind != "text":
                return
            now = loop.time()
            current = timer.when()
            next_deadline = min(now + _STREAM_IDLE_SECONDS, hard_limit)
            if now >= current or next_deadline <= current:
                return
            # Coalesce rapid deltas, preserving the first extension and the hard limit.
            if current == deadline or next_deadline == hard_limit or next_deadline - current >= _STREAM_RESCHEDULE_SECONDS:
                timer.reschedule(next_deadline)

        return await runner(**kwargs, on_stream_progress=on_stream_progress)


async def _resolve_model_bucket_key(context: Any, *, kind: str = "doc") -> str:
    """Derive a stable per-model-credential bucket key so users with distinct model keys never block each other.

    `kind="doc"` returns `token:<fp>` (or `global`) for document-level concurrency slots;
    `kind="text"` and `kind="visual"` resolve their respective skill model bindings so vision
    latency or retries never block text requests.
    """
    normalized_kind = kind if kind in {"doc", "text", "visual"} else "doc"
    prefix = "token" if normalized_kind == "doc" else f"{normalized_kind}:token"
    fallback = "global" if normalized_kind == "doc" else f"{normalized_kind}:global"
    if context is None:
        return fallback
    explicit = str(getattr(context, "model_bucket_key", "") or "").strip()
    if explicit:
        return f"{prefix}:{explicit}"
    visual_runtime = getattr(context, "visual_runtime", None)
    resolver = getattr(visual_runtime, "_resolve_binding", None) if visual_runtime is not None else None
    if callable(resolver):
        try:
            req_caps = {"vision": True} if normalized_kind == "visual" else {}
            res = resolver(skill_id=AUDIT_SKILL_ID, required_capabilities=req_caps)
            if asyncio.iscoroutine(res):
                res = await res
            selection = res[0] if isinstance(res, tuple) and res else res
            token = getattr(selection, "token", None)
            fp = str(
                getattr(token, "credential_fingerprint", "")
                or getattr(token, "token_id", "")
                or ""
            ).strip()
            if fp:
                return f"{prefix}:{fp}"
        except Exception:
            logger.debug("Model bucket binding resolution fell back to context attributes", exc_info=True)
    tok_id = str(getattr(context, "token_id", "") or "").strip()
    if tok_id:
        return f"{prefix}:{tok_id}"
    return fallback


SHORT_DOC_PRIORITY_MAX_PAGES = 12
DOC_QUEUE_STARVATION_SECONDS = 300.0


@dataclass
class _AuditQueueWaiter:
    document_id: str
    store: Any
    event: asyncio.Event
    page_count: int | None = None
    enqueued_at: float = field(default_factory=time.monotonic)
    granted: bool = False
    cancelled: bool = False


@dataclass
class _CallQueueWaiter:
    event: asyncio.Event
    granted: bool = False
    cancelled: bool = False


class _ModelBucketScheduler:
    """Per-model-key document & request scheduler: preserves full concurrency slots and waits/retries on HTTP 429."""

    def __init__(self, bucket_key: str) -> None:
        self.bucket_key = bucket_key
        self.active: int = 0
        self.waiters: list[_AuditQueueWaiter] = []
        self.dynamic_doc_cap: int | None = None

        self.active_calls: int = 0
        self.call_waiters: list[_CallQueueWaiter] = []
        self.dynamic_call_cap: int | None = None
        self.cooldown_until: float = 0.0
        self.throttle_streak: int = 0
        self.clean_streak: int = 0

    def is_throttled(self) -> bool:
        return time.monotonic() < self.cooldown_until

    def effective_doc_limit(self) -> int:
        return max_concurrent_document_audits()

    def effective_call_limit(self) -> int:
        return max_bucket_concurrent_calls()

    def queue_message(self, pos: int) -> str:
        if self.is_throttled():
            return f"模型触发限流保护，已进入审核队列（前方还有 {pos} 份文档），将自动开始…"
        return f"已进入审核队列（前方还有 {pos} 份文档），将自动开始…"

    async def _refresh_positions(self) -> None:
        snapshot = [(idx, w) for idx, w in enumerate(self.waiters, 1) if not w.cancelled and not w.granted]
        for pos, waiter in snapshot:
            if waiter.cancelled or waiter.granted:
                continue
            try:
                await _progress(
                    waiter.store,
                    waiter.document_id,
                    4,
                    self.queue_message(pos),
                )
            except Exception:
                logger.debug("Queue position progress update skipped for %s", waiter.document_id, exc_info=True)

    def _pop_next_doc_waiter(self) -> _AuditQueueWaiter | None:
        while self.waiters and self.waiters[0].cancelled:
            self.waiters.pop(0)
        if not self.waiters:
            return None
        now = time.monotonic()
        # Anti-starvation: if the oldest queued document has waited >= 300s, wake FIFO immediately
        if now - self.waiters[0].enqueued_at >= DOC_QUEUE_STARVATION_SECONDS:
            return self.waiters.pop(0)
        # Prefer short reports (<= 12 pages) so 7-page reports are not blocked behind 50-page queues
        for idx, waiter in enumerate(self.waiters):
            if waiter.cancelled:
                continue
            if isinstance(waiter.page_count, int) and 0 < waiter.page_count <= SHORT_DOC_PRIORITY_MAX_PAGES:
                return self.waiters.pop(idx)
        return self.waiters.pop(0)

    def _wake_doc_waiters(self) -> None:
        limit = self.effective_doc_limit()
        woke_any = False
        while self.active < limit and self.waiters:
            nxt = self._pop_next_doc_waiter()
            if nxt is None or nxt.cancelled:
                continue
            self.active += 1
            nxt.granted = True
            nxt.event.set()
            woke_any = True
        if woke_any and self.waiters:
            try:
                asyncio.get_running_loop().create_task(self._refresh_positions())
            except RuntimeError:
                pass

    def release_doc(self) -> None:
        self.active = max(0, self.active - 1)
        self._wake_doc_waiters()

    def _wake_call_waiters(self) -> None:
        limit = self.effective_call_limit()
        while self.active_calls < limit and self.call_waiters:
            nxt = self.call_waiters.pop(0)
            if nxt.cancelled:
                continue
            self.active_calls += 1
            nxt.granted = True
            nxt.event.set()

    def release_call(self) -> None:
        self.active_calls = max(0, self.active_calls - 1)
        self._wake_call_waiters()

    def record_throttle(
        self,
        retry_after_seconds: float | None,
        base_seconds: float,
        *,
        shrink_docs: bool = False,
    ) -> float:
        """Record cooldown wait before retry on HTTP 429 without reducing document or call concurrency slots."""
        _ = shrink_docs
        self.throttle_streak += 1
        self.clean_streak = 0
        if isinstance(retry_after_seconds, (int, float)) and 0.0 < float(retry_after_seconds) <= 65.0:
            cooldown = min(65.0, float(retry_after_seconds) + random.uniform(0.05, 0.35))
        else:
            cooldown = min(
                20.0,
                base_seconds * (2 ** min(self.throttle_streak - 1, 3)) + random.uniform(0.05, 0.35),
            )
        now = time.monotonic()
        self.cooldown_until = max(self.cooldown_until, now + cooldown)
        if self.waiters:
            try:
                asyncio.get_running_loop().create_task(self._refresh_positions())
            except RuntimeError:
                pass
        return cooldown

    def record_success(self) -> None:
        """Reset throttle backoff streak after consecutive clean responses."""
        self.clean_streak += 1
        if self.clean_streak >= 2 and self.throttle_streak > 0:
            self.throttle_streak = max(0, self.throttle_streak - 1)


class _LoopAuditScheduler:
    """Per-event-loop registry of per-model-key adaptive schedulers."""

    def __init__(self) -> None:
        self.buckets: dict[str, _ModelBucketScheduler] = {}

    def bucket(self, bucket_key: str = "global") -> _ModelBucketScheduler:
        key = bucket_key or "global"
        b = self.buckets.get(key)
        if b is None:
            b = _ModelBucketScheduler(key)
            self.buckets[key] = b
        return b

    @property
    def active(self) -> int:
        return sum(b.active for b in self.buckets.values())


_LOOP_AUDIT_SCHEDULERS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopAuditScheduler] = (
    globals().get("_LOOP_AUDIT_SCHEDULERS") or weakref.WeakKeyDictionary()
)


def _get_audit_scheduler() -> _LoopAuditScheduler:
    loop = asyncio.get_running_loop()
    sched = _LOOP_AUDIT_SCHEDULERS.get(loop)
    if sched is None:
        sched = _LoopAuditScheduler()
        _LOOP_AUDIT_SCHEDULERS[loop] = sched
    return sched


@asynccontextmanager
async def _acquire_document_audit_slot(
    store: HostDocumentRepository,
    document_id: str,
    *,
    bucket_key: str = "global",
    page_count: int | None = None,
):
    """Acquire a per-model-bucket document audit execution slot (short-report priority with anti-starvation)."""
    bucket = _get_audit_scheduler().bucket(bucket_key)
    limit = bucket.effective_doc_limit()
    if bucket.active < limit and not bucket.waiters:
        bucket.active += 1
    else:
        waiter = _AuditQueueWaiter(
            document_id=document_id,
            store=store,
            event=asyncio.Event(),
            page_count=page_count if isinstance(page_count, int) and page_count > 0 else None,
        )
        bucket.waiters.append(waiter)
        pos = sum(1 for w in bucket.waiters if not w.cancelled)
        try:
            await _progress(
                store,
                document_id,
                4,
                bucket.queue_message(pos),
            )
        except Exception:
            logger.debug("Initial queue progress update skipped for %s", document_id, exc_info=True)
        try:
            await waiter.event.wait()
        except BaseException:
            if waiter.granted:
                bucket.release_doc()
            else:
                waiter.cancelled = True
                try:
                    bucket.waiters.remove(waiter)
                except ValueError:
                    pass
                if bucket.waiters:
                    try:
                        asyncio.get_running_loop().create_task(bucket._refresh_positions())
                    except RuntimeError:
                        pass
            raise
    try:
        yield
    finally:
        bucket.release_doc()


@asynccontextmanager
async def _acquire_bucket_call_slot(
    bucket_key: str,
    *,
    on_queued: Any = None,
):
    """Acquire a per-model-bucket LLM request slot, queuing automatically during 429/502 cooldown."""
    bucket = _get_audit_scheduler().bucket(bucket_key)
    limit = bucket.effective_call_limit()
    queued_notified = False
    if bucket.active_calls < limit and not bucket.call_waiters:
        bucket.active_calls += 1
    else:
        waiter = _CallQueueWaiter(event=asyncio.Event())
        bucket.call_waiters.append(waiter)
        if callable(on_queued) and bucket.is_throttled():
            queued_notified = True
            try:
                maybe = on_queued()
                if asyncio.iscoroutine(maybe):
                    await maybe
            except Exception:
                logger.debug("Throttle queue notification skipped", exc_info=True)
        try:
            await waiter.event.wait()
        except BaseException:
            if waiter.granted:
                bucket.release_call()
            else:
                waiter.cancelled = True
                try:
                    bucket.call_waiters.remove(waiter)
                except ValueError:
                    pass
            raise
    try:
        while True:
            rem = bucket.cooldown_until - time.monotonic()
            if rem <= 0:
                break
            if not queued_notified and callable(on_queued):
                queued_notified = True
                try:
                    maybe = on_queued()
                    if asyncio.iscoroutine(maybe):
                        await maybe
                except Exception:
                    logger.debug("Cooldown queue notification skipped", exc_info=True)
            await asyncio.sleep(rem)
        yield bucket
    finally:
        bucket.release_call()


def _delivery_generated_at(delivery: dict[str, Any]) -> str:
    """Validate and return the immutable UTC generation timestamp from Word delivery."""
    value = str(delivery.get("report_generated_at") or "").strip()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError("Word delivery is missing its generation timestamp") from exc
    if parsed.tzinfo is None:
        raise RuntimeError("Word delivery generation timestamp must include a UTC offset")
    return value


def _rebase_snapshot_tree(copied_library: Path, source_library: Path) -> None:
    """Rebase absolute paths in copied JSON manifests to their new immutable location."""
    source_root = source_library.resolve()
    copied_root = copied_library.resolve()

    def rebase(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: rebase(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rebase(item) for item in value]
        if isinstance(value, str):
            candidate = Path(value)
            if candidate.is_absolute():
                try:
                    return str(copied_root / candidate.resolve().relative_to(source_root))
                except (OSError, ValueError):
                    return value
        return value

    for manifest in copied_root.rglob("*.json"):
        relative = manifest.relative_to(copied_root)
        if relative.parts and relative.parts[0] not in {"extract"} and manifest.name != "audit-library-snapshot.json":
            continue
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        manifest.write_text(json.dumps(rebase(payload), ensure_ascii=False, indent=2), encoding="utf-8")


def is_document_audit_active(store: HostDocumentRepository, document_id: str) -> bool:
    """Return whether a document is reserved, preparing, or running an audit."""
    active = _TASKS.get((store.task_scope, str(document_id)))
    if active is not None and not active[1].done():
        return True
    try:
        import desensitization_service
        return desensitization_service.is_document_preparing(store, document_id)
    except Exception:
        return False


def _previous_report_visual_dir(document: dict[str, Any], runs_root: Path, source_sha256: str | None) -> Path | None:
    """Offer the last attempt's report pages only for the same immutable upload."""
    previous_id = document.get("snapshot_attempt_id")
    if (not isinstance(previous_id, str) or not previous_id or Path(previous_id).name != previous_id
            or not source_sha256 or source_sha256 != document.get("sha256")):
        return None
    manifest = runs_root / previous_id / "visual" / "visual.json"
    try:
        if manifest.resolve() == manifest and manifest.is_file():
            return manifest.parent
    except (OSError, RuntimeError, ValueError):
        # A missing or stale cache must not prevent new visual inspection.
        return None
    return None


async def _thread_to_completion(function: Any, *args: Any, **kwargs: Any) -> Any:
    """Await a background filesystem worker to completion without occupying foreground threads."""
    worker = asyncio.create_task(run_in_bg_audit(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        try:
            await worker
        except Exception:  # noqa: BLE001 - retain cancellation after the worker has stopped
            pass
        raise


def _require_model_bridges(context: Any) -> None:
    """Retained for compatibility; bridge absence is reported in the published report."""
    return None


def _snapshot_requires_vision(library_dir: Path, frozen_manifest: dict[str, Any]) -> bool:
    """Return True when the frozen rule execution plan contains at least one enabled visual rule."""
    plan_path = library_dir / "rules" / "selected" / "execution_plan.json"
    if plan_path.is_file():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            plan = None
        if isinstance(plan, dict):
            summary = plan.get("summary")
            if isinstance(summary, dict) and summary.get("llm_visual") is not None:
                return int(summary.get("llm_visual") or 0) > 0
            rules = plan.get("rules")
            if isinstance(rules, list):
                return any(
                    isinstance(rule, dict)
                    and rule.get("enabled", True) is not False
                    and rule.get("audit_track") == "llm_visual"
                    for rule in rules
                )
    rules_meta = frozen_manifest.get("rules") if isinstance(frozen_manifest, dict) else None
    plan_summary = rules_meta.get("execution_plan_summary") if isinstance(rules_meta, dict) else None
    if isinstance(plan_summary, dict) and plan_summary.get("llm_visual") is not None:
        return int(plan_summary.get("llm_visual") or 0) > 0
    return False


async def _preflight_visual_model(
    context: Any,
    library_dir: Path,
    frozen_manifest: dict[str, Any],
) -> None:
    """Fail fast before reserving a background audit when visual rules lack a vision model."""
    if not await run_in_bg_audit(_snapshot_requires_vision, library_dir, frozen_manifest):
        return
    checker = getattr(context, "check_model_binding", None)
    identity_runner = getattr(context, "visual_cache_identity", None)
    if not callable(checker) and not callable(identity_runner):
        return
    try:
        if callable(checker):
            result = checker(skill_id=AUDIT_SKILL_ID, required_capabilities={"vision": True})
        else:
            import inspect

            kwargs: dict[str, Any] = {"skill_id": AUDIT_SKILL_ID}
            try:
                if "reasoning_effort" in inspect.signature(identity_runner).parameters:
                    kwargs["reasoning_effort"] = "none"
            except (TypeError, ValueError):
                pass
            result = identity_runner(**kwargs)
        if asyncio.iscoroutine(result):
            await result
    except Exception as exc:
        if (
            type(exc).__name__ == "ModelBindingError"
            or getattr(exc, "code", "") == "provider_model_unavailable"
        ):
            raise ProviderError(
                "当前选用的审核规则包含视觉检查项，但未绑定已开启视觉（Vision）能力的可用模型。"
                "请在「模型管理」中开启视觉模型的 Vision 开关，并确认已加入 audit-report 模型策略白名单后重试。",
                status_code=400,
                code="vision_model_not_configured",
            ) from exc
        if getattr(exc, "code", "") == "provider_model_authz_denied":
            raise


async def start_document_audit(
    context: Any, store: HostDocumentRepository, document: dict[str, Any], *,
    standard_ids: list[str] | None = None, attachment_ids: list[str] | None = None,
    retry_snapshot_id: str = "", draft_id: str = "", draft_revision: int | None = None,
    retry_incomplete_projects: bool = False,
    confirmation_receipt: dict[str, Any] | None = None,
) -> None:
    """Start one isolated LLM audit attempt with selected or frozen materials."""
    host = getattr(context, "host", context)
    file_path = Path(str(document.get("file_path") or ""))
    if not file_path.is_file():
        raise ProviderError("Original report file is missing", status_code=404, code="file_not_found")
    key = (store.task_scope, str(document["id"]))
    active = _TASKS.get(key)
    if active is not None and not active[1].done():
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")
    if document.get("status") in {"running", "preparing"}:
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")

    reservation = asyncio.current_task()
    _TASKS[key] = (str(document["id"]), reservation)
    previous_status = str(document.get("status") or "pending")
    audit_started_at = datetime.now(timezone.utc).isoformat()
    reserved = await store.reserve_audit(document["id"], str(document.get("user_id") or ""))
    if not reserved:
        _TASKS.pop(key, None)
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")

    attempt_id = uuid.uuid4().hex
    attempt_dir = report_data_dir(host) / "documents" / str(document["id"]) / "runs" / attempt_id
    selected_standards = list(standard_ids or [])
    selected_attachments = list(attachment_ids or [])
    library_dir = attempt_dir / "library"
    retry_visual_cache_dir: Path | None = None
    retry_project_run_dir: Path | None = None
    try:
        if draft_id:
            current = await store.material_draft(document["id"], str(document.get("user_id") or ""), draft_id)
            if current is None or int(current["revision"]) != int(draft_revision if draft_revision is not None else -1):
                raise ProviderError("Material draft changed; reload and confirm the selection.",
                                    status_code=409, code="draft_revision_conflict")
            if list(current["standard_ids"]) != selected_standards:
                raise ProviderError("Material draft changed; reload and confirm the selection.",
                                    status_code=409, code="draft_revision_conflict")
        if retry_snapshot_id:
            previous_library = (
                report_data_dir(host) / "documents" / str(document["id"]) / "runs"
                / retry_snapshot_id / "library"
            ).resolve()
            runs_root = (report_data_dir(host) / "documents" / str(document["id"]) / "runs").resolve()
            try:
                previous_library.relative_to(runs_root)
            except ValueError as exc:
                raise ProviderError("Frozen audit inputs are outside document storage.", status_code=409,
                                    code="snapshot_not_found") from exc
            if not (previous_library / "audit-library-snapshot.json").is_file():
                raise ProviderError("Frozen audit inputs are missing.", status_code=409, code="snapshot_not_found")
            previous_attempt = previous_library.parent.resolve()
            try:
                previous_attempt.relative_to(runs_root)
            except ValueError as exc:
                raise ProviderError("Visual retry inputs are outside document storage.", status_code=409,
                                    code="snapshot_not_found") from exc
            frozen_manifest = json.loads(
                (previous_library / "audit-library-snapshot.json").read_text(encoding="utf-8"),
            )
            await standards_service.validate_frozen_rule_access(context, frozen_manifest)
            frozen_materials = frozen_manifest.get("materials", [])
            selected_standards = list(dict.fromkeys(
                str(item["standard_id"]) for item in frozen_materials
                if isinstance(item, dict) and item.get("standard_id")
            ))
            selected_attachments = list(dict.fromkeys(
                str(item["attachment_id"]) for item in frozen_materials
                if isinstance(item, dict) and item.get("attachment_id")
            ))
            if not all([await standards_service.standard_authorized_for_retry(context, ident) for ident in selected_standards]):
                raise ProviderError(
                    "Shared material access changed since this audit; confirm the selected materials again.",
                    status_code=409, code="selection_revoked",
                )
            await _thread_to_completion(shutil.copytree, previous_library, library_dir)
            _rebase_snapshot_tree(library_dir, previous_library)
        else:
            if not all([await standards_service.standard_accessible(context, ident) for ident in selected_standards]):
                raise ProviderError(
                    "One or more selected shared materials are no longer available; confirm the selection.",
                    status_code=409, code="selection_revoked",
                )
            attachments = []
            for attachment_id in selected_attachments:
                record = await store.get_attachment(document["id"], attachment_id, str(document.get("user_id") or ""))
                if record is None:
                    raise ProviderError(
                        f"Selected report attachment is missing: {attachment_id}",
                        status_code=409, code="selected_attachment_unavailable",
                    )
                try:
                    Path(str(record.get("file_path") or "")).resolve().relative_to(
                        (report_data_dir(host) / "documents" / str(document["id"])).resolve(),
                    )
                except ValueError as exc:
                    raise ProviderError(
                        f"Selected report attachment is outside document storage: {attachment_id}",
                        status_code=409, code="selected_attachment_unavailable",
                    ) from exc
                attachments.append(record)
            try:
                await standards_service.snapshot_audit_library(host, library_dir,
                    standard_ids=selected_standards, attachment_records=attachments,
                    prepare_materials=False, access_context=context,
                )
            except (OSError, ValueError) as exc:
                raise ProviderError(
                    "Selected audit materials are unavailable or changed during snapshot. "
                    "Review the selected files and try again.",
                    status_code=409, code="selected_material_unavailable",
                ) from exc
        still_allowed = standards_service.standard_authorized_for_retry if retry_snapshot_id else standards_service.standard_accessible
        if not all([await still_allowed(context, ident) for ident in selected_standards]):
            raise ProviderError(
                "Shared material access changed while inputs were being frozen; confirm the selection again.",
                status_code=409, code="selection_revoked",
            )
        frozen_manifest = await run_in_bg_audit(
            standards_service.read_json, library_dir / "audit-library-snapshot.json",
        )
        await standards_service.validate_frozen_rule_access(context, frozen_manifest)
        await _preflight_visual_model(context, library_dir, frozen_manifest)
        if retry_snapshot_id:
            # A retry also retains the frozen material-image cache behavior.
            retry_visual_cache_dir = (previous_attempt / "visual").resolve()
            try:
                retry_visual_cache_dir.relative_to(runs_root)
            except ValueError as exc:
                raise ProviderError("Visual retry inputs are outside document storage.", status_code=409,
                                    code="snapshot_not_found") from exc
            if retry_incomplete_projects:
                retry_project_run_dir = previous_attempt
        # A retry copies the prior library. Its clock still belongs to the new attempt.
        await _thread_to_completion(standards_service.write_json, library_dir / "audit-library-snapshot.json",
                                    {**frozen_manifest, "audit_started_at": audit_started_at})
        if not retry_snapshot_id:
            await store.set_material_selection(document["id"], str(document.get("user_id") or ""), selected_standards, selected_attachments, reserved=True)
        await store.update(document["id"], snapshot_attempt_id=attempt_id)
    except BaseException:
        await run_in_bg_audit(shutil.rmtree, attempt_dir, True)
        await store.update(document["id"], status=previous_status,
                                progress=int(document.get("progress") or 0),
                                progress_text=str(document.get("progress_text") or ""))
        if _TASKS.get(key) == (str(document["id"]), reservation):
            _TASKS.pop(key, None)
        raise

    async def run() -> None:
        try:
            extra_kwargs: dict[str, Any] = {}
            if confirmation_receipt is not None:
                extra_kwargs["confirmation_receipt"] = confirmation_receipt
            if retry_visual_cache_dir is None:
                await _run_document_audit(context, store, document, attempt_dir, **extra_kwargs)
            else:
                await _run_document_audit(
                    context, store, document, attempt_dir,
                    visual_cache_dir=retry_visual_cache_dir,
                    **({"retry_project_run_dir": retry_project_run_dir} if retry_project_run_dir else {}),
                    **extra_kwargs,
                )
        finally:
            active_task = _TASKS.get(key)
            if active_task is not None and active_task[1] is asyncio.current_task():
                _TASKS.pop(key, None)

    async def prepare() -> None:
        await store.fail_interrupted(document["user_id"], document)
        await store.update(document["id"], status="running", progress=2,
            progress_text="正在准备审核", run_id="", error_code="", error_message="",
            report_path="", report_name="", report_format="", report_generated_at=None,
            desensitized_path="", desensitized_name="",
            findings_total=0, findings_review=0, grade_summary={},
        )
        _TASKS[key] = (document["id"], asyncio.create_task(run()))

    task = asyncio.create_task(prepare())
    _TASKS[key] = (document["id"], task)
    try:
        await asyncio.shield(task)
    finally:
        if task.done() and _TASKS.get(key) == (document["id"], task):
            _TASKS.pop(key)


async def start_confirmed_document_audit(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    *,
    attempt_dir: Path,
    attempt_id: str,
    standard_ids: list[str],
    attachment_ids: list[str],
    confirmation_receipt: dict[str, Any],
    allow_from_non_awaiting: bool = False,
) -> None:
    """Atomically transition awaiting_confirmation (or completed/pending on confirmed reuse) -> running."""
    doc_id = str(document["id"])
    user_id = str(document.get("user_id") or "")
    previous_status = str(document.get("status") or "awaiting_confirmation")
    key = (store.task_scope, doc_id)
    active = _TASKS.get(key)
    if active is not None and not active[1].done():
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")

    reservation = asyncio.current_task()
    if reservation is not None:
        _TASKS[key] = (doc_id, reservation)
    try:
        reserved = (
            await store.reserve_audit(doc_id, user_id)
            if allow_from_non_awaiting
            else await store.reserve_confirmed_audit(doc_id, user_id)
        )
    except BaseException:
        if _TASKS.get(key) == (doc_id, reservation):
            _TASKS.pop(key, None)
        raise
    if not reserved:
        if _TASKS.get(key) == (doc_id, reservation):
            _TASKS.pop(key, None)
        raise ProviderError("当前文档状态已变更，请刷新后重试。", status_code=409, code="audit_already_running")

    try:
        await store.set_material_selection(doc_id, user_id, standard_ids, attachment_ids, reserved=True)
        report_pdf_path = str(confirmation_receipt.get("report_desensitized_path") or "")
        await store.update(
            doc_id,
            status="running",
            progress=5,
            progress_text="脱敏已确认，正在启动 AI 审核",
            snapshot_attempt_id=attempt_id,
            run_id="",
            error_code="",
            error_message="",
            report_path="",
            report_name="",
            report_format="",
            report_generated_at=None,
            desensitized_path=report_pdf_path,
            desensitized_name=f"{Path(str(document.get('file_name') or 'report')).stem}_脱敏.pdf",
            findings_total=0,
            findings_review=0,
            grade_summary={},
        )
    except BaseException:
        if _TASKS.get(key) == (doc_id, reservation):
            _TASKS.pop(key, None)
        if allow_from_non_awaiting:
            fallback_status = previous_status if previous_status in {"pending", "completed", "failed", "awaiting_confirmation"} else "completed"
            await store.update(doc_id, status=fallback_status)
        else:
            await store.update(doc_id, status="awaiting_confirmation", progress=100, progress_text="文档脱敏已完成，请确认脱敏文档")
        raise

    async def run() -> None:
        try:
            await _run_document_audit(
                context, store, document, attempt_dir,
                confirmation_receipt=confirmation_receipt,
            )
        finally:
            active_task = _TASKS.get(key)
            if active_task is not None and active_task[1] is asyncio.current_task():
                _TASKS.pop(key, None)

    task = asyncio.create_task(run())
    _TASKS[key] = (doc_id, task)
    await asyncio.sleep(0)


async def start_report_regeneration(
    context: Any, store: HostDocumentRepository, document: dict[str, Any],
) -> None:
    """Queue local-only Word regeneration from the user's saved audit output."""
    key = (store.task_scope, str(document["id"]))
    active = _TASKS.get(key)
    if (active is not None and not active[1].done()) or document.get("status") == "running":
        raise ProviderError(
            "An audit is already running for this document.", status_code=409, code="audit_already_running",
        )
    host = getattr(context, "host", context)
    data_root = report_data_dir(host).resolve()
    doc_root = (data_root / "documents" / str(document["id"])).resolve()
    report_path = Path(str(document.get("report_path") or "")).resolve()
    try:
        report_path.relative_to(doc_root / "runs")
    except ValueError as exc:
        raise ProviderError("A saved audit report is not available for regeneration.",
                            status_code=409, code="report_not_regenerable") from exc
    source_attempt = report_path.parent
    if report_path.suffix.lower() not in {".pdf", ".docx"} or not report_path.is_file():
        raise ProviderError("A saved audit report is not available for regeneration.",
                            status_code=409, code="report_not_regenerable")
    if not (source_attempt / "audit-raw.md").is_file() or not (source_attempt / "audit-main-raw.md").is_file():
        raise ProviderError("Saved model output is incomplete; rerun the audit before regenerating.",
                            status_code=409, code="report_not_regenerable")
    prepared_pdf = Path(str(document.get("desensitized_path") or "")).resolve()
    try:
        prepared_pdf.relative_to(data_root)
    except ValueError as exc:
        raise ProviderError("The prepared report is outside provider storage.",
                            status_code=409, code="report_not_regenerable") from exc
    if not prepared_pdf.is_file():
        raise ProviderError("The prepared report is unavailable for local delivery.",
                            status_code=409, code="report_not_regenerable")

    reservation = asyncio.current_task()
    if reservation is not None:
        _TASKS[key] = (str(document["id"]), reservation)
    try:
        reserved = await store.reserve_audit(document["id"], str(document.get("user_id") or ""))
    except BaseException:
        if _TASKS.get(key) == (str(document["id"]), reservation):
            _TASKS.pop(key, None)
        raise
    if not reserved:
        if _TASKS.get(key) == (str(document["id"]), reservation):
            _TASKS.pop(key, None)
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")

    new_attempt = source_attempt.parent / uuid.uuid4().hex
    previous_status = str(document.get("status") or "completed")

    async def run() -> None:
        try:
            await store.update(document["id"], status="running", progress=96,
                progress_text="正在从已保存的审核结果重新生成 Word",
            )
            await _run_saved_report_regeneration(
                context, store, document, source_attempt, new_attempt, prepared_pdf,
            )
        except Exception as exc:  # noqa: BLE001 - keep the prior downloadable report on local render failure
            logger.exception("Saved report regeneration failed for %s", document["id"])
            await store.update(document["id"], status=previous_status, progress=100,
                progress_text="Word 重新生成失败，原报告仍可下载",
                error_code="report_regeneration_failed", error_message=str(exc)[:500],
            )
        finally:
            if _TASKS.get(key) is not None and _TASKS[key][1] is asyncio.current_task():
                _TASKS.pop(key, None)

    task = asyncio.create_task(run())
    _TASKS[key] = (str(document["id"]), task)
    await asyncio.sleep(0)


async def _automatic_page_pair(document: dict[str, Any]) -> bool:
    source = document.get("file_path")
    if not source:
        return False
    from audit_preparation import has_automatic_page_pair

    return await run_in_bg_audit(has_automatic_page_pair, source)


async def _run_saved_report_regeneration(
    context: Any, store: HostDocumentRepository, document: dict[str, Any],
    source_attempt: Path, new_attempt: Path, prepared_pdf: Path,
) -> None:
    """Copy an owned attempt and regenerate its report without invoking model bridges."""
    host = getattr(context, "host", context)
    data_root = report_data_dir(host).resolve()
    new_attempt.parent.mkdir(parents=True, exist_ok=True)
    await run_in_bg_audit(shutil.copytree, source_attempt, new_attempt)
    raw_markdown = await run_in_bg_audit(
        (new_attempt / "audit-raw.md").read_text, encoding="utf-8",
    )
    rules_dir = new_attempt / "library" / "rules"
    skill_dir = _skill_dir()
    scripts_dir = skill_dir / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import run_document_audit
    from _rules import load_rules

    from report_no import extract_report_no
    resolved_report_no = str(document.get("report_no") or "").strip() or extract_report_no(
        "", str(document.get("file_name") or ""),
    )
    rule_ids = await run_in_bg_audit(lambda: load_rules(rules_dir).ids)
    delivery = await run_document_audit.render_saved_report(
        raw_markdown, new_attempt, prepared_pdf, rule_ids,
        rules_dir=rules_dir,
        source_metadata={
            "file_name": document.get("file_name"),
            "automatic_page_pair": await _automatic_page_pair(document),
            "report_no": resolved_report_no,
            "size": document.get("size"),
            "sha256": document.get("sha256"),
        },
    )

    def _finalize_regen_verification_sync() -> tuple[dict[str, Any], dict[str, Any]]:
        rendered_md = (new_attempt / "audit.md").read_text(encoding="utf-8")
        ver, summ = _llm_report_metadata(rendered_md, rule_ids, allow_incomplete=True)
        comp_path = new_attempt / "completion.json"
        comp = json.loads(comp_path.read_text(encoding="utf-8")) if comp_path.is_file() else {}
        if comp.get("completion_status") == "needs_review":
            ver["completion_status"] = "needs_review"
            ver["warnings"] = list(dict.fromkeys([
                *ver.get("warnings", []), *comp.get("warnings", []),
            ]))
            ver["completeness"] = {
                **ver.get("completeness", {}),
                "pipeline_status": "needs_review",
                "pipeline_warnings": comp.get("warnings", []),
            }
        (new_attempt / "verification.json").write_text(
            json.dumps(ver, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        return ver, summ

    verification, summary = await run_in_bg_audit(_finalize_regen_verification_sync)
    report_path = Path(str(delivery.get("report_file") or delivery.get("report_docx") or "")).resolve()
    try:
        report_path.relative_to(data_root)
    except ValueError as exc:
        raise ProviderError("Generated report is outside provider storage.",
                            status_code=500, code="report_path_invalid") from exc
    if delivery.get("report_format") != "docx" or report_path.suffix.lower() != ".docx" or not report_path.is_file() or report_path.stat().st_size == 0:
        raise RuntimeError("Local report regeneration did not produce a downloadable Word document")
    await store.update(document["id"], status="completed", progress=100,
        progress_text=("报告已生成，部分结果待复核"
                       if verification.get("completion_status") == "needs_review" else "报告已重新生成"),
        findings_total=summary["findings_total"], findings_review=summary["findings_review"],
        grade_summary=summary["grade_summary"], report_path=str(report_path),
        report_name=report_path.name, report_format="docx",
        report_generated_at=_delivery_generated_at(delivery), error_code="", error_message="",
    )
    try:
        import admin_audit_service
        refreshed = await store.get(document["id"], str(document.get("user_id") or "")) or document
        await admin_audit_service.record_event(
            context,
            category="audit",
            action="audit.report_regenerate",
            target_type="document",
            target_id=str(document["id"]),
            target_name=str(document.get("file_name") or ""),
            document_id=str(document["id"]),
            summary=f"重新生成 Word 审核报告「{document.get('file_name')}」",
            details={"findings_total": summary["findings_total"], "grade_summary": summary["grade_summary"]},
            document_snapshot=refreshed,
        )
    except Exception:
        logger.debug("Admin audit event log skipped on report regeneration", exc_info=True)


async def reconcile_document(store: HostDocumentRepository, document: dict[str, Any]) -> dict[str, Any]:
    """Recover a document whose owning pipeline is no longer running or preparing."""
    status = str(document.get("status") or "")
    if status not in {"running", "preparing"}:
        return document
    if is_document_audit_active(store, str(document.get("id") or "")):
        return document
    await store.fail_interrupted(document["user_id"], document)
    return await store.get(document["id"], document["user_id"]) or document


def _estimate_queued_page_count(
    document: dict[str, Any],
    confirmation_receipt: dict[str, Any] | None = None,
) -> int | None:
    """Extract already-known page count without blocking on PDF parsing before queue entry."""
    for source in (document, confirmation_receipt or {}):
        for key in ("page_count", "report_page_count", "prepared_page_count", "source_page_count"):
            raw = source.get(key)
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                return raw
    prep_dir = str((confirmation_receipt or {}).get("preparation_dir") or "").strip()
    if prep_dir:
        prep_json = Path(prep_dir) / "preparation.json"
        try:
            if prep_json.is_file():
                payload = json.loads(prep_json.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    for key in ("prepared_page_count", "page_count", "source_page_count"):
                        val = payload.get(key)
                        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                            return val
        except (OSError, ValueError):
            pass
    return None


async def _run_document_audit(
    context: Any, store: HostDocumentRepository, document: dict[str, Any], attempt_dir: Path | None = None,
    *, visual_cache_dir: Path | None = None, retry_project_run_dir: Path | None = None,
    confirmation_receipt: dict[str, Any] | None = None,
) -> None:
    """Acquire a per-model-bucket execution slot, then run the LLM audit pipeline."""
    document_id = str(document["id"])
    bucket_key = await _resolve_model_bucket_key(context, kind="doc")
    est_pages = _estimate_queued_page_count(document, confirmation_receipt)
    async with _acquire_document_audit_slot(
        store, document_id, bucket_key=bucket_key, page_count=est_pages,
    ):
        await _run_document_audit_body(
            context,
            store,
            document,
            attempt_dir,
            visual_cache_dir=visual_cache_dir,
            retry_project_run_dir=retry_project_run_dir,
            confirmation_receipt=confirmation_receipt,
            model_bucket_key=bucket_key,
        )


async def _run_document_audit_body(
    context: Any, store: HostDocumentRepository, document: dict[str, Any], attempt_dir: Path | None = None,
    *, visual_cache_dir: Path | None = None, retry_project_run_dir: Path | None = None,
    confirmation_receipt: dict[str, Any] | None = None, model_bucket_key: str = "global",
) -> None:
    """Prepare a private snapshot, run the skill LLM workflow, and persist its PDF."""
    document_id = str(document["id"])
    host = getattr(context, "host", context)
    saw_payment_required_402 = False
    max_retry_after_seconds: float | None = None
    long_quota_error_by_kind: dict[str, BaseException] = {}
    try:
        if attempt_dir is None:
            attempt_dir = report_data_dir(host) / "documents" / document_id / "runs" / uuid.uuid4().hex
        await run_in_bg_audit(attempt_dir.mkdir, parents=True, exist_ok=True)
        slot_marker = attempt_dir / "slot-acquired.json"
        if not slot_marker.exists():
            try:
                await run_in_bg_audit(
                    standards_service.write_json,
                    slot_marker,
                    {"execution_started_at": datetime.now(timezone.utc).isoformat()},
                )
            except OSError:
                logger.debug("Slot timestamp marker write skipped for %s", document_id, exc_info=True)
        doc_dir = report_data_dir(host).resolve() / "documents" / document_id
        skill_dir = _skill_dir()
        scripts_dir = skill_dir / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import inspect as _inspect
        import audit_preparation
        import audit_workflow
        import run_document_audit
        prepared_dir = doc_dir / f"prepared-v{audit_preparation.PREPARATION_VERSION}"
        system_prompt_bytes = (skill_dir / "references" / "audit-system.md").read_bytes()
        text_system_prompt = system_prompt_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")

        def _stage_reasoning_effort(stage: str) -> str | None:
            """Disable thinking overhead on structural/repair stages; keep full reasoning for audit judgments."""
            normalized = str(stage or "").strip().lower()
            if (
                normalized == "index"
                or normalized.startswith("index-")
                or normalized == "cross-group-plan"
                or normalized.endswith(":contract-repair")
                or normalized.endswith(":provenance-repair")
            ):
                return "none"
            return None

        def _explicit_param_names(callable_obj: Any) -> set[str]:
            try:
                sig = _inspect.signature(callable_obj)
            except (TypeError, ValueError):
                return set()
            return {
                name
                for name, param in sig.parameters.items()
                if param.kind in (
                    _inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    _inspect.Parameter.KEYWORD_ONLY,
                )
            }

        await _progress(store, document_id, 4, "正在校验已确认的脱敏文档" if confirmation_receipt else "正在脱敏并准备报告")
        visual_cache_dir_shared = doc_dir / "visual-source-cache"
        confirmed_pdf_str = str((confirmation_receipt or {}).get("report_desensitized_path") or "").strip()
        signature_presence: list[dict[str, Any]] = []
        if confirmed_pdf_str and Path(confirmed_pdf_str).is_file():
            prepared_pdf = Path(confirmed_pdf_str).resolve()
            prep_meta_dir = Path(str((confirmation_receipt or {}).get("preparation_dir") or ""))
            prep_json_path = prep_meta_dir / "preparation.json"
            prepared: dict[str, Any] = {"pdf": str(prepared_pdf)}
            if prep_json_path.is_file():
                try:
                    loaded_prep = json.loads(prep_json_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_prep, dict):
                        prepared = {**loaded_prep, "pdf": str(prepared_pdf)}
                        # Drop stale table supplement if user uploaded a manual replacement PDF
                        live_pdf_sha = await run_in_bg_audit(audit_preparation.file_digest, prepared_pdf)
                        if str(loaded_prep.get("pdf_sha256") or "") != live_pdf_sha:
                            prepared.pop("table_supplement", None)
                except (OSError, ValueError):
                    pass
            sig_path_str = str((confirmation_receipt or {}).get("signature_presence_path") or "").strip()
            if sig_path_str and Path(sig_path_str).is_file():
                try:
                    loaded_sig = json.loads(Path(sig_path_str).read_text(encoding="utf-8"))
                    if isinstance(loaded_sig, list):
                        signature_presence = loaded_sig
                except (OSError, ValueError):
                    pass
        else:
            prepare_kwargs: dict[str, Any] = {}
            if "visual_cache_dir" in _explicit_param_names(audit_preparation.prepare_report):
                prepare_kwargs["visual_cache_dir"] = visual_cache_dir_shared
            prepared = await run_in_bg_audit(
                audit_preparation.prepare_report, document["file_path"], prepared_dir, **prepare_kwargs,
            )
            prepared_pdf = Path(str(prepared.get("pdf") or "")).resolve()
            if isinstance(prepared.get("signature_presence"), list):
                signature_presence = list(prepared["signature_presence"])
        try:
            prepared_pdf.relative_to(report_data_dir(host).resolve())
        except ValueError as exc:
            raise ProviderError("Prepared PDF is outside provider storage", status_code=500, code="prepared_path_invalid") from exc
        if not prepared_pdf.is_file():
            raise ProviderError("Desensitized PDF was not created", status_code=500, code="desensitize_failed")
        raw_source_path = Path(str(document.get("file_path") or "")).resolve() if document.get("file_path") else None
        if raw_source_path is not None and prepared_pdf == raw_source_path:
            raise ProviderError("主文档尚未脱敏，禁止将原始文件发送给大模型审核。", status_code=409, code="undesensitized_documents")
        await store.update(document_id, desensitized_path=str(prepared_pdf),
            desensitized_name=f"{Path(str(document.get('file_name') or 'report')).stem}_脱敏.pdf",
            progress=10, progress_text="脱敏 PDF 已就绪，正在读取共享资料",
        )
        visual_prepare_error = None
        report_visual_cache_dir = None
        try:
            visual_kwargs: dict[str, Any] = {}
            if "desensitized_pdf" in _explicit_param_names(audit_preparation.prepare_visual_pdf):
                visual_kwargs["desensitized_pdf"] = prepared_pdf
            visual_source = await run_in_bg_audit(
                audit_preparation.prepare_visual_pdf,
                document["file_path"],
                visual_cache_dir_shared,
                **visual_kwargs,
            )
            visual_pdf = Path(str(visual_source.get("pdf") or "")).resolve()
            if not visual_pdf.is_file():
                raise RuntimeError("visual source was not created")
            if visual_cache_dir is None:
                report_visual_cache_dir = _previous_report_visual_dir(
                    document, doc_dir / "runs", visual_source.get("source_sha256"),
                )
        except Exception as exc:  # noqa: BLE001 - publish text/partial results with a visible visual warning
            visual_pdf = None
            visual_prepare_error = type(exc).__name__

        library_dir = attempt_dir / "library"
        manifest_path = library_dir / "audit-library-snapshot.json"
        if manifest_path.is_file():
            snapshot_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            snapshot = {
                "material_paths": [Path(path) for path in snapshot_payload.get("material_paths", [])],
                "rules_dir": Path(str(snapshot_payload.get("rules_dir") or "")),
                "manifest": {
                    "materials": snapshot_payload.get("materials", []),
                    "rules": snapshot_payload.get("rules", {}),
                },
            }
        else:
            # Direct/internal callers must provide an explicit authorized rule selection.
            snapshot = await standards_service.snapshot_audit_library(host, library_dir,
                standard_ids=[], attachment_records=[],
            )
        material_paths = [Path(path) for path in snapshot["material_paths"]]
        rules_dir = Path(snapshot["rules_dir"])
        await _progress(store, document_id, 15, f"资料快照完成，共 {len(material_paths)} 份参考资料")

        model_requests: list[dict[str, Any]] = []
        model_requests_lock = asyncio.Lock()
        successful_model_calls = 0
        failed_model_calls = 0
        text_failures = 0
        visual_failures = 0
        rate_limit_failures = 0
        raw_max_retries_env = os.environ.get("AUDIT_MODEL_MAX_RETRIES")
        try:
            max_model_retries = max(0, int(raw_max_retries_env if raw_max_retries_env is not None else "3"))
        except ValueError:
            max_model_retries = 3
        try:
            max_throttle_retries = (
                max_model_retries
                if raw_max_retries_env is not None
                else max(max_model_retries, int(os.environ.get("AUDIT_MODEL_THROTTLE_MAX_RETRIES", "6")))
            )
        except ValueError:
            max_throttle_retries = max(max_model_retries, 6)
        try:
            retry_base_seconds = max(0.05, float(os.environ.get("AUDIT_MODEL_RETRY_BASE_SECONDS", "2.0")))
        except ValueError:
            retry_base_seconds = 2.0
        last_throttle_notice_at = 0.0

        async def _notify_throttle_queue() -> None:
            nonlocal last_throttle_notice_at
            now = time.monotonic()
            if now - last_throttle_notice_at < 2.5:
                return
            last_throttle_notice_at = now
            try:
                await store.update(
                    document_id,
                    progress_text="模型接口触发限流保护，已自动排队等待恢复…",
                )
            except Exception:
                logger.debug("Throttle progress text update skipped for %s", document_id, exc_info=True)

        async def save_model_requests() -> None:
            async with model_requests_lock:
                snapshot = {"requests": [request.copy() for request in model_requests]}
                writer = asyncio.create_task(run_in_bg_audit(
                    standards_service.write_json, attempt_dir / "model-requests.json", snapshot,
                ))
                try:
                    await asyncio.shield(writer)
                except asyncio.CancelledError:
                    await asyncio.gather(writer, return_exceptions=True)
                    raise
                except OSError:
                    logger.warning("Could not persist audit model request timing", exc_info=True)

        text_call_bucket_key = await _resolve_model_bucket_key(context, kind="text")
        visual_call_bucket_key = await _resolve_model_bucket_key(context, kind="visual")

        async def timed_model_call(kind: str, runner: Any, kwargs: dict[str, Any], *, track_progress: bool = False) -> Any:
            nonlocal successful_model_calls, failed_model_calls, text_failures, visual_failures
            nonlocal rate_limit_failures, max_retry_after_seconds, saw_payment_required_402

            cached_quota_exc = long_quota_error_by_kind.get(kind)
            if cached_quota_exc is not None:
                failed_model_calls += 1
                rate_limit_failures += 1
                if kind == "visual":
                    visual_failures += 1
                else:
                    text_failures += 1
                raise cached_quota_exc

            call_bucket_key = visual_call_bucket_key if kind == "visual" else text_call_bucket_key
            request: dict[str, Any] = {"kind": kind, "started_at": datetime.now(timezone.utc).isoformat()}
            model_requests.append(request)
            try:
                await save_model_requests()
                attempt_idx = 0
                while True:
                    try:
                        async with _acquire_bucket_call_slot(
                            call_bucket_key,
                            on_queued=_notify_throttle_queue,
                        ) as call_bucket:
                            result = await _run_model_attempt(runner, kwargs, track_progress=track_progress)
                            call_bucket.record_success()
                            if kind != "visual":
                                _get_audit_scheduler().bucket(model_bucket_key).record_success()
                        successful_model_calls += 1
                        if attempt_idx > 0:
                            request["retries"] = attempt_idx
                        return result
                    except Exception as call_exc:
                        info = _classify_model_call_error(call_exc)
                        ra = info.get("retry_after_seconds")
                        up_status = info.get("upstream_status")
                        # Only genuine HTTP 429 / explicit rate-limit shrinks shared bucket concurrency;
                        # 502 / 503 / 504 gateway errors back off per-request without locking out sibling documents.
                        is_rate_limit_signal = bool(
                            info["is_transient_retryable"]
                            and (info["is_rate_limit"] or up_status == 429)
                        )
                        is_gateway_transient = bool(
                            info["is_transient_retryable"]
                            and not is_rate_limit_signal
                            and up_status in {502, 503, 504}
                        )
                        if isinstance(ra, (int, float)):
                            max_retry_after_seconds = ra if max_retry_after_seconds is None else max(max_retry_after_seconds, float(ra))
                        retry_cap = max_throttle_retries if (is_rate_limit_signal or is_gateway_transient) else max_model_retries
                        if info["is_transient_retryable"] and attempt_idx < retry_cap:
                            attempt_idx += 1
                            if is_rate_limit_signal:
                                ra_float = float(ra) if isinstance(ra, (int, float)) else None
                                call_bucket = _get_audit_scheduler().bucket(call_bucket_key)
                                delay = call_bucket.record_throttle(
                                    ra_float,
                                    retry_base_seconds,
                                )
                                await _notify_throttle_queue()
                                logger.warning(
                                    "Model bucket %s rate-limited on %s for %s (status=%s, wait+retry %d/%d, cooldown=%.2fs): %s",
                                    call_bucket_key, kind, document_id, up_status, attempt_idx, retry_cap, delay, call_exc,
                                )
                                continue
                            if isinstance(ra, (int, float)) and 0.0 < ra <= 65.0:
                                delay = min(65.0, float(ra) + random.uniform(0.1, 0.6))
                            else:
                                delay = min(20.0, retry_base_seconds * (2 ** (attempt_idx - 1)) + random.uniform(0.05, 0.45))
                            logger.warning(
                                "Transient %s model error for %s (status=%s, retry %d/%d in %.2fs): %s",
                                kind, document_id, up_status, attempt_idx, retry_cap, delay, call_exc,
                            )
                            await asyncio.sleep(delay)
                            continue
                        failed_model_calls += 1
                        if kind == "visual":
                            visual_failures += 1
                        else:
                            text_failures += 1
                        if info.get("is_payment_required") or up_status == 402:
                            saw_payment_required_402 = True
                        if info["is_rate_limit"]:
                            rate_limit_failures += 1
                        if info["is_long_quota_exhausted"]:
                            long_quota_error_by_kind[kind] = call_exc
                        request["retries"] = attempt_idx
                        request["error_status"] = info.get("upstream_status")
                        raise
            finally:
                request["completed_at"] = datetime.now(timezone.utc).isoformat()
                await save_model_requests()

        async def submit(prompt: str) -> str:
            runner = getattr(context, "run_text", None)
            if not callable(runner):
                raise ProviderError(
                    "Text model bridge is unavailable",
                    status_code=503,
                    code="text_model_unavailable",
                )
            runner_params = _explicit_param_names(runner)
            call_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "system_prompt": text_system_prompt,
                "skill_id": AUDIT_SKILL_ID,
            }
            if "stream" in runner_params:
                call_kwargs["stream"] = True
            stage = audit_workflow.CURRENT_AUDIT_STAGE.get()
            if "reasoning_effort" in runner_params:
                stage_effort = _stage_reasoning_effort(stage)
                if stage_effort is not None:
                    call_kwargs["reasoning_effort"] = stage_effort
            track_progress = (
                {"stream", "on_stream_progress"} <= runner_params
                and stage.startswith("project-review:")
                and not stage.endswith((":contract-repair", ":evidence-repair"))
            )
            answer = await timed_model_call("text", runner, call_kwargs, track_progress=track_progress)
            answer = str(answer or "")
            if not answer.strip():
                raise ProviderError(
                    "Text model bridge returned an empty response",
                    status_code=502,
                    code="text_model_empty",
                )
            return answer

        async def submit_visual(prompt: str, images: list[dict[str, Any]]) -> str:
            runner = getattr(context, "run_visual", None)
            if not callable(runner):
                raise ProviderError(
                    "Visual model bridge is unavailable",
                    status_code=503,
                    code="visual_model_unavailable",
                )
            runner_params = _explicit_param_names(runner)
            call_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "system_prompt": text_system_prompt,
                "timeout_seconds": None,
                "skill_id": AUDIT_SKILL_ID,
                "images": images,
            }
            if "stream" in runner_params:
                call_kwargs["stream"] = True
            if "reasoning_effort" in runner_params:
                call_kwargs["reasoning_effort"] = "none"
            answer = await timed_model_call("visual", runner, call_kwargs)
            if not isinstance(answer, str) or not answer.strip():
                raise ProviderError(
                    "Visual model bridge returned an empty response",
                    status_code=502,
                    code="visual_model_empty",
                )
            return answer

        identity_runner = getattr(context, "visual_cache_identity", None)
        visual_identity_callback = None
        if callable(identity_runner):
            async def visual_identity_callback() -> str | None:
                try:
                    identity_params = _explicit_param_names(identity_runner)
                    identity_kwargs: dict[str, Any] = {"skill_id": AUDIT_SKILL_ID}
                    if "reasoning_effort" in identity_params:
                        identity_kwargs["reasoning_effort"] = "none"
                    identity = identity_runner(**identity_kwargs)
                    if asyncio.iscoroutine(identity):
                        identity = await identity
                    return identity if isinstance(identity, str) and identity else None
                except Exception:  # noqa: BLE001 - unavailable identity disables reuse only
                    return None

        highest_progress = 15
        progress_lock = asyncio.Lock()

        async def on_progress(event: dict[str, Any]) -> None:
            nonlocal highest_progress
            stage = str(event.get("stage") or "audit")
            phase = stage.split(":", 1)[0]
            completed = int(event.get("completed") or 0)
            total = max(1, int(event.get("total") or 1))
            ratio = min(1.0, max(0.0, completed / total))
            labels = {"index": "识别项目目录", "project-review": "审核检测项目",
                      "projects": "准备逐项目审核", "cross-review": "跨项目核查",
                      "visual": "审核报告视觉页面", "summary": "全局审核与汇总", "delivery": "生成审核报告",
                      "complete": "审核处理完成"}
            raw_progress = {
                "visual": 12 + int(23 * ratio),
                "index": 35 + int(3 * ratio),
                "projects": 38 + int(42 * ratio),
                "cross-review": 80 + int(5 * ratio),
                "summary": 85 + int(8 * ratio),
                "delivery": 93 + int(5 * ratio),
                "complete": 98,
            }.get(phase)
            # Parallel visual and text stages share one progress row for this attempt.
            async with progress_lock:
                progress = None
                if raw_progress is not None:
                    highest_progress = max(highest_progress, raw_progress)
                    progress = highest_progress
                await _progress(store, document_id, progress,
                                f"{labels.get(phase, stage)}（{completed}/{total}）{str(event.get('message') or '')[:100]}")

        audit_prepared_params = _explicit_param_names(run_document_audit.audit_prepared)
        extra_audit_kwargs: dict[str, Any] = {}
        if confirmation_receipt is not None and "confirmation_receipt" in audit_prepared_params:
            extra_audit_kwargs["confirmation_receipt"] = confirmation_receipt
            if "require_confirmation" in audit_prepared_params:
                extra_audit_kwargs["require_confirmation"] = True
        if signature_presence and "signature_presence" in audit_prepared_params:
            extra_audit_kwargs["signature_presence"] = signature_presence
        if "material_visual_cache_dir" in audit_prepared_params:
            try:
                from storage import tenant_report_root
                extra_audit_kwargs["material_visual_cache_dir"] = tenant_report_root(host) / "_visual_cache"
            except Exception:
                pass

        from report_no import extract_report_no
        resolved_report_no = str(document.get("report_no") or "").strip() or extract_report_no(
            "", str(document.get("file_name") or ""),
        )
        delivery = await run_document_audit.audit_prepared(
            prepared_pdf, material_paths, attempt_dir, submit,
            on_progress=on_progress, rules_dir=rules_dir,
            material_manifest=snapshot.get("manifest") or {},
            visual_pdf=visual_pdf, submit_visual=submit_visual, require_visual=True,
            visual_prepare_error=visual_prepare_error,
            visual_cache_dir=visual_cache_dir,
            visual_cache_identity=visual_identity_callback,
            visual_cache_context=hashlib.sha256(system_prompt_bytes).hexdigest(),
            **({"prepared_report": prepared} if "table_supplement" in prepared else {}),
            **({"report_visual_cache_dir": report_visual_cache_dir} if report_visual_cache_dir is not None else {}),
            **({"retry_project_run_dir": retry_project_run_dir} if retry_project_run_dir else {}),
            **extra_audit_kwargs,
            source_metadata={
                "file_name": document.get("file_name"),
                "automatic_page_pair": await _automatic_page_pair(document),
                "report_no": resolved_report_no,
                "size": document.get("size"),
                "sha256": document.get("sha256"),
                **{key: prepared.get(key) for key in (
                    "source_format", "conversion_renderer", "pagination_matches_source",
                    "pagination_basis", "source_page_count", "prepared_page_count",
                    "has_automatic_numbering", "has_page_number_fields",
                )},
            },
        )
        is_delivery_incomplete = delivery.get("completion_status") == "needs_review"
        if (successful_model_calls == 0 and rate_limit_failures > 0) or (
            long_quota_error_by_kind and is_delivery_incomplete
        ):
            if saw_payment_required_402:
                detail_msg = (
                    "上游 AI 模型账户余额或可用额度不足（HTTP 402），本次未取得有效审核结果，请充值或联系管理员切换可用模型后重试。"
                    if successful_model_calls == 0
                    else "上游 AI 模型账户余额或可用额度不足（HTTP 402），审核在中途停止且未完整完成，请充值或联系管理员切换可用模型后点击重试。"
                )
                raise ProviderError(
                    detail_msg,
                    status_code=402,
                    code="model_quota",
                )
            reset_hint = _format_quota_reset_hint(max_retry_after_seconds)
            detail_msg = (
                f"上游 AI 模型服务触发限流或配额已用尽（HTTP 429）{reset_hint}，本次未取得有效审核结果，请稍后重试或联系管理员切换可用模型。"
                if successful_model_calls == 0
                else f"上游 AI 模型配额在中途用尽（HTTP 429）{reset_hint}，审核未完整完成，请待配额恢复或联系管理员切换可用模型后点击重试。"
            )
            raise ProviderError(
                detail_msg,
                status_code=429,
                code="model_quota",
            )
        if successful_model_calls == 0 and failed_model_calls > 0:
            fail_code = "vision_model_failed" if (text_failures == 0 and visual_failures > 0) else "text_model_failed"
            raise ProviderError(
                "AI 模型服务调用全部失败，未取得有效审核结果，请检查模型配置或上游服务状态后重试。",
                status_code=502,
                code=fail_code,
            )
        report_path = Path(str(delivery.get("report_file") or delivery.get("report_docx") or "")).resolve()
        published_markdown_path = attempt_dir / "audit.md"
        raw_path = published_markdown_path if published_markdown_path.is_file() else attempt_dir / "audit-raw.md"
        try:
            report_path.relative_to(report_data_dir(host).resolve())
        except ValueError as exc:
            raise ProviderError("Generated report is outside provider storage", status_code=500, code="report_path_invalid") from exc
        if delivery.get("report_format") != "docx" or report_path.suffix.lower() != ".docx" or not report_path.is_file() or report_path.stat().st_size == 0:
            raise RuntimeError("Skill audit did not create a downloadable Word document")
        if not raw_path.is_file():
            raise RuntimeError("Skill audit did not create report Markdown")
        def _finalize_audit_verification_sync() -> tuple[dict[str, Any], dict[str, Any]]:
            raw_md = raw_path.read_text(encoding="utf-8")
            from _rules import load_rules
            ver, summ = _llm_report_metadata(
                raw_md, load_rules(rules_dir).ids, allow_incomplete=True,
            )
            comp_path = attempt_dir / "completion.json"
            if comp_path.is_file():
                comp = json.loads(comp_path.read_text(encoding="utf-8"))
                if comp.get("completion_status") == "needs_review":
                    ver["completion_status"] = "needs_review"
                    ver["warnings"] = list(dict.fromkeys([
                        *ver.get("warnings", []),
                        *comp.get("warnings", []),
                    ]))
                    ver["completeness"] = {
                        **ver.get("completeness", {}),
                        "pipeline_status": "needs_review",
                    }
            (attempt_dir / "verification.json").write_text(
                json.dumps(ver, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            return ver, summ

        verification, summary = await run_in_bg_audit(_finalize_audit_verification_sync)
        await store.update(document_id,
            status="completed",
            progress=100,
            progress_text=("报告已生成，部分结果待复核"
                           if verification.get("completion_status") == "needs_review" else "审核完成"),
            findings_total=summary["findings_total"],
            findings_review=summary["findings_review"],
            grade_summary=summary["grade_summary"],
            report_path=str(report_path),
            report_name=report_path.name,
            report_format="docx",
            report_generated_at=_delivery_generated_at(delivery),
            error_code="",
            error_message="",
        )
        try:
            import desensitization_service
            host_obj = _host(context)
            if host_obj is not None:
                refreshed_for_prune = await store.get(document_id, str(document.get("user_id") or "")) or document
                await run_in_bg_audit(
                    desensitization_service.prune_superseded_document_runs,
                    host_obj,
                    refreshed_for_prune,
                    extra_keep_ids={attempt_dir.name},
                )
        except Exception:
            logger.debug("Superseded run pruning skipped after audit completion", exc_info=True)
        try:
            import admin_audit_service
            refreshed = await store.get(document_id, str(document.get("user_id") or "")) or document
            gs = summary.get("grade_summary") or {}
            verdict_txt = str(verification.get("verdict") or ("不通过" if summary.get("findings_total") else "通过"))
            mc_text = sum(1 for r in model_requests if str(r.get("kind") or "text") != "visual")
            mc_visual = sum(1 for r in model_requests if str(r.get("kind") or "") == "visual")
            mc_total = mc_text + mc_visual
            await admin_audit_service.record_event(
                context,
                category="audit",
                action="audit.completed",
                target_type="document",
                target_id=document_id,
                target_name=str(document.get("file_name") or ""),
                document_id=document_id,
                summary=(
                    f"审核完成「{document.get('file_name')}」：总评 {verdict_txt}，"
                    f"发现问题 {summary.get('findings_total', 0)} 项（A:{gs.get('A', 0)} / B:{gs.get('B', 0)} / C:{gs.get('C', 0)}），"
                    f"模型调用 {mc_total} 次（文本 {mc_text} / 图像 {mc_visual}）"
                ),
                details={
                    "verdict": verdict_txt,
                    "findings_total": summary.get("findings_total", 0),
                    "grade_summary": gs,
                    "model_calls_total": mc_total,
                    "model_calls_text": mc_text,
                    "model_calls_visual": mc_visual,
                },
                document_snapshot=refreshed,
            )
        except Exception:
            logger.debug("Admin audit event log skipped on audit completion", exc_info=True)
    except ProviderError as exc:
        logger.warning("Audit failed for %s: %s", document_id, exc.detail)
        await store.update(document_id,
            status="failed",
            progress=100,
            progress_text="审核失败",
            error_code=exc.code,
            error_message=exc.detail[:500],
        )
        try:
            import admin_audit_service
            refreshed = await store.get(document_id, str(document.get("user_id") or "")) or document
            await admin_audit_service.record_event(
                context,
                category="audit",
                action="audit.failed",
                target_type="document",
                target_id=document_id,
                target_name=str(document.get("file_name") or ""),
                document_id=document_id,
                status="failed",
                summary=f"审核失败「{document.get('file_name')}」：{exc.detail[:120]}",
                details={"error_code": exc.code, "error_message": exc.detail[:300]},
                document_snapshot=refreshed,
            )
        except Exception:
            logger.debug("Admin audit event log skipped on ProviderError", exc_info=True)
    except Exception as exc:  # noqa: BLE001 - pipeline failures become document state
        err_info = _classify_model_call_error(exc)
        if saw_payment_required_402 or err_info.get("is_payment_required") or err_info.get("upstream_status") == 402:
            err_code = "model_quota"
            err_msg = "上游 AI 模型账户余额或可用额度不足（HTTP 402），本次未取得有效审核结果，请充值或联系管理员切换可用模型后重试。"
            logger.warning("Audit failed due to HTTP 402 quota/credits for %s: %s", document_id, exc)
        elif long_quota_error_by_kind or err_info.get("is_rate_limit"):
            err_code = "model_quota"
            ra_val = err_info.get("retry_after_seconds")
            ra_effective = float(ra_val) if isinstance(ra_val, (int, float)) else max_retry_after_seconds
            reset_hint = _format_quota_reset_hint(ra_effective)
            err_msg = f"上游 AI 模型服务触发限流或配额已用尽（HTTP 429）{reset_hint}，本次未取得有效审核结果，请稍后重试或联系管理员切换可用模型。"
            logger.warning("Audit failed due to HTTP 429 rate limit/quota for %s: %s", document_id, exc)
        else:
            err_code = "run_failed"
            err_msg = str(exc)[:500]
            logger.exception("Audit pipeline failed for %s", document_id)
        await store.update(document_id,
            status="failed",
            progress=100,
            progress_text="审核失败",
            error_code=err_code,
            error_message=err_msg[:500],
        )
        try:
            import admin_audit_service
            refreshed = await store.get(document_id, str(document.get("user_id") or "")) or document
            await admin_audit_service.record_event(
                context,
                category="audit",
                action="audit.failed",
                target_type="document",
                target_id=document_id,
                target_name=str(document.get("file_name") or ""),
                document_id=document_id,
                status="failed",
                summary=f"审核失败「{document.get('file_name')}」：{err_msg[:120]}",
                details={"error_code": err_code, "error_message": err_msg[:300]},
                document_snapshot=refreshed,
            )
        except Exception:
            logger.debug("Admin audit event log skipped on unexpected failure", exc_info=True)


def _main_coverage_cells(markdown: str, rule_ids: list[str]) -> list[list[str]] | None:
    """Read main-report coverage columns in canonical order, including legacy headerless tables."""
    scripts_dir = str(_skill_dir() / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from rule_tables import find_rule_tables, split_cells

    # Headings and rows inside quoted examples must not start coverage or end the main report.
    visible = re.sub(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[`~]*[ \t]*\r?$|\Z)", "", markdown)
    body = re.split(r"(?m)^#{1,6}[ \t]+(?:\d+[.、][ \t]*)?附录", visible, maxsplit=1)[0]
    tables = find_rule_tables(body, rule_ids, full_report=True)
    if tables:
        fields = ("rule_id", "module", "item", "severity", "result", "basis")
        return [
            [row.cells[table.columns[field]] for field in fields]
            if len(row.cells) == len(table.headers) else [row.cells[table.columns["rule_id"]]]
            for table in tables for row in table.rows
        ]
    # Older stored reports can omit the Markdown header or separator in the named section.
    section = re.search(r"(?ms)^#{1,2}[ \t]*[^\n]*(?:检查覆盖表|审核规则检查结果|检查详情)[^\n]*\n(.*?)(?=^#{1,6}[ \t]|\Z)", body)
    if section is None:
        return None
    rows = []
    for block in re.findall(r"(?m)(?:^[ \t]*\|[^\n]*(?:\n|$))+", section[1]):
        cells = [split_cells(line) for line in block.splitlines()]
        first = [value.strip("`*_ ") for value in cells[0]]
        if first and (first[0] in rule_ids or (
            len(first) == 6 and first[0] in {"#", "规则号", "规则", "编号"}
            and first[2] in {"检查项", "检查内容"} and first[4] in {"结论", "结果"}
        )):
            rows.extend(cells)
    return rows


def _llm_report_metadata(
    markdown: str,
    required_rule_ids: list[str] | tuple[str, ...],
    *,
    allow_incomplete: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read explicit report metadata, optionally retaining incomplete output for review."""
    main = re.split(r"(?m)^#\s*附录：分项目审核原文\s*$", markdown, maxsplit=1)[0]
    required_ids = list(dict.fromkeys(required_rule_ids))
    warnings: list[str] = []
    verdict_match = re.search(
        r"(?m)^\s*\*\*总评\s*[：:]\s*([^*\n]+?)\s*\*\*",
        main,
    )
    verdict = verdict_match.group(1).strip() if verdict_match else ""
    overall_verdict_complete = bool(verdict) and re.fullmatch(r"<[^<>]*>", verdict) is None
    if not overall_verdict_complete:
        if not allow_incomplete:
            raise RuntimeError("LLM report is missing its explicit overall verdict")
        verdict = "待复核（模型未给出结论）"
        warnings.append("overall_verdict_missing")
    coverage = _main_coverage_cells(main, required_ids)
    if coverage is None:
        if not allow_incomplete:
            raise RuntimeError("LLM report is missing its main coverage table")
        warnings.append("coverage_table_missing")
    rows: list[dict[str, str]] = []
    observed_rule_ids: list[str] = []
    for raw_cells in coverage or []:
        cells = [html.unescape(re.sub(r"[`*_]", "", cell.strip()))
                 for cell in raw_cells]
        if not cells or cells[0] not in required_ids:
            continue
        observed_rule_ids.append(cells[0])
        if len(cells) < 6:
            continue
        if not re.match(r"^(通过|不通过|不适用|待复核|证据不足)", cells[4]):
            continue
        rows.append({"rule": cells[0], "name": cells[2], "severity": cells[3],
                     "verdict": cells[4], "reason": cells[5]})
    row_ids = [item["rule"] for item in rows]
    duplicates = sorted({rule_id for rule_id in row_ids if row_ids.count(rule_id) > 1})
    if allow_incomplete:
        duplicates = sorted(set(duplicates) | {
            rule_id for rule_id in observed_rule_ids if observed_rule_ids.count(rule_id) > 1
        })
    if duplicates and not allow_incomplete:
        raise RuntimeError(f"LLM report contains duplicate coverage rows: {', '.join(duplicates)}")
    if duplicates:
        rows = [row for row in rows if row["rule"] not in duplicates]
        row_ids = [row["rule"] for row in rows]
        warnings.append(f"coverage_rows_duplicated:{','.join(duplicates)}")
    missing_rules = [rule_id for rule_id in required_ids if rule_id not in set(row_ids)]
    if missing_rules and not allow_incomplete:
        raise RuntimeError(f"LLM report is missing coverage rows: {', '.join(sorted(missing_rules))}")
    if missing_rules and coverage is not None:
        warnings.append(f"coverage_rows_missing:{','.join(missing_rules)}")
    for rule_id in missing_rules:
        rows.append({"rule": rule_id, "name": "", "severity": "", "verdict": "REVIEW",
                     "reason": "模型未提供此规则结论"})
    rule_pattern = "|".join(
        re.escape(rule_id) for rule_id in sorted(required_ids, key=len, reverse=True)
    ) or r"(?!)"
    counts = {"PASS": 0, "FAIL": 0, "REVIEW": 0, "NA": 0}
    for row in rows:
        raw_verdict = row["verdict"]
        if raw_verdict.startswith("不通过"):
            row["verdict"] = "FAIL"
        elif raw_verdict.startswith("通过"):
            row["verdict"] = "PASS"
        elif raw_verdict.startswith("不适用"):
            row["verdict"] = "NA"
        else:
            row["verdict"] = "REVIEW"
        counts[row["verdict"]] += 1
    finding_heads = list(re.finditer(r"(?m)^###\s+(F-[A-Za-z0-9-]+)(?:\s+\[([ABC])\])?\s+([^\n]+)", markdown))
    findings_by_id: dict[str, dict[str, str]] = {}
    for index, match in enumerate(finding_heads):
        finding_id, severity, title = match.groups()
        end = finding_heads[index + 1].start() if index + 1 < len(finding_heads) else len(markdown)
        section = markdown[match.end():end]
        rule_match = re.search(
            rf"(?:规则号|规则)\*{{0,2}}\s*[：:]\s*[`*]*({rule_pattern})(?![A-Za-z0-9])",
            section,
        )
        if not rule_match:
            rule_match = re.search(r"[（(]([A-Z]\d{2,})[）)]", title)
        page_match = re.search(r"(?:页码|页面)\*{0,2}\s*[：:]\s*([^\n|]+)", section)
        summary_match = re.search(r"(?:不规范说明|问题摘要|问题)\*{0,2}\s*[：:]\s*([^\n]+)", section)
        findings_by_id[finding_id] = {
            "id": finding_id,
            "rule": rule_match.group(1) if rule_match else "",
            "severity": severity or "",
            "title": re.sub(r"\s*[（(][A-Z]\d{2,}[）)]\s*$", "", title.strip()),
            "page": page_match.group(1).strip() if page_match else "",
            "problem": summary_match.group(1).strip(" `*_：:") if summary_match else title.strip(),
        }
    # The final LLM overview takes precedence over historical appendix grades.
    grade_column: int | None = None
    decision_column: int | None = None
    reason_column: int | None = None
    decisions: dict[str, tuple[str, str]] = {}
    duplicate_ids: set[str] = set()
    final_columns: dict[str, int] = {}
    identity_column: int | None = None
    disposition_table_seen = False
    current_disposition_table = False
    candidate_mapping_table_seen = False
    current_candidate_mapping_table = False
    disposition_row_ids: set[str] = set()
    disposition_rows: dict[str, list[dict[str, Any]]] = {}
    conflicted_disposition_ids: set[str] = set()

    def _same_fid_alias(record: dict[str, Any], finding_id: str) -> bool:
        """Recognize only an explicit same-fact self-merge disposition row."""
        target_match = re.search(r"并入\s*(F-[A-Za-z0-9-]+)", record["decision"] + " " + record["reason"])
        return bool(target_match and target_match.group(1) == finding_id
                    and "同一事实" in record["reason"])

    def _duplicate_merge_target(identity_value: str, decision: str, row_text: str) -> str | None:
        """Return the explicit canonical ID for a withdrawn duplicate mapping row."""
        if not re.search(r"(?:→|->|⟶|⇒)", identity_value):
            return None
        identifiers = re.findall(r"F-[A-Za-z0-9-]+", identity_value)
        if (len(identifiers) != 2 or not decision.startswith("撤回")
                or not re.search(r"重复合并|并入", decision)
                or "同一" not in row_text or "事实" not in row_text):
            return None
        return identifiers[-1]

    def _compatible_alias_rows(left: dict[str, Any], right: dict[str, Any]) -> bool:
        rules_match = (not left.get("rule") or not right.get("rule")
                       or left.get("rule") == right.get("rule"))
        return (left["verdict"] == right["verdict"]
                and left["grade"] == right["grade"] and rules_match)
    for line in main.splitlines():
        if not line.lstrip().startswith("|"):
            grade_column = decision_column = reason_column = None
            final_columns = {}
            current_disposition_table = False
            current_candidate_mapping_table = False
            continue
        cells = [re.sub(r"[`*_]", "", cell.strip()) for cell in line.strip().strip("|").split("|")]
        decision_header = next((cell for cell in cells if re.fullmatch(r"复核结果(?:[（(][^）)]*[）)])?", cell)), None)
        recognized_identity = next((cells.index(label) for label in ("序号/FID", "FID", "问题编号", "问题ID", "候选编号") if label in cells), None)
        has_candidate_mapping_columns = (
            any(label in cells for label in ("原候选编号", "原候选ID"))
            and any(label in cells for label in ("最终问题编号", "最终问题ID", "最终编号"))
        )
        if recognized_identity is None and has_candidate_mapping_columns:
            candidate_mapping_table_seen = True
            current_candidate_mapping_table = True
            current_disposition_table = False
            grade_column = decision_column = reason_column = identity_column = None
            final_columns = {}
            continue
        if "最终等级" in cells or "等级" in cells or decision_header is not None:
            current_candidate_mapping_table = False
            grade_column = cells.index("最终等级") if "最终等级" in cells else cells.index("等级") if "等级" in cells else None
            decision_column = cells.index(decision_header) if decision_header is not None else None
            reason_column = next((cells.index(label) for label in ("复核依据", "复核理由", "理由/依据") if label in cells), None)
            current_disposition_table = decision_header is not None
            disposition_table_seen = disposition_table_seen or current_disposition_table
            identity_column = recognized_identity
            if current_disposition_table and (identity_column is None or decision_column is None or grade_column is None):
                if not allow_incomplete:
                    raise RuntimeError("LLM report has a malformed final-disposition table schema")
                warnings.append("final_disposition_table_malformed")
                current_disposition_table = False
                continue
            final_columns = {
                field: next(cells.index(label) for label in labels if label in cells)
                for field, labels in {"rule": ("最终规则号", "规则号"), "title": ("问题摘要", "问题标题"), "page": ("页码", "PDF页码")}.items()
                if any(label in cells for label in labels)
            }
            continue
        if current_candidate_mapping_table:
            continue
        finding_id = None
        duplicate_merge_target = None
        if current_disposition_table and identity_column is not None:
            identity_value = cells[identity_column] if identity_column < len(cells) else ""
            id_match = re.search(r"\bF-[A-Za-z0-9-]+\b", identity_value)
            finding_id = id_match.group(0) if id_match else None
            decision = cells[decision_column] if decision_column is not None and decision_column < len(cells) else ""
            reason = cells[reason_column] if reason_column is not None and reason_column < len(cells) else ""
            duplicate_merge_target = _duplicate_merge_target(
                identity_value, decision, " ".join(cells),
            )
            if duplicate_merge_target in findings_by_id:
                finding_id = duplicate_merge_target
            if finding_id and finding_id not in findings_by_id:
                if not allow_incomplete:
                    raise RuntimeError(f"LLM report has a final disposition without detailed evidence: {finding_id}")
                warnings.append(f"final_disposition_without_evidence:{finding_id}")
                finding_id = None
        elif not disposition_table_seen:
            finding_id = next((cell for cell in cells if cell in findings_by_id), None)
        if finding_id and decision_column is not None and decision_column < len(cells):
            decision = cells[decision_column]
            if current_disposition_table and not re.match(r"^(?:成立|待复核|撤回)(?:$|[（(：:\s])", decision):
                if not allow_incomplete:
                    raise RuntimeError(f"LLM report has an unrecognized final disposition for {finding_id}: {decision!r}")
                warnings.append(f"final_disposition_unrecognized:{finding_id}")
                continue
            if re.match(r"^(?:成立|待复核|撤回)(?:$|[（(：:\s])", decision):
                reason = cells[reason_column] if reason_column is not None and reason_column < len(cells) else ""
                grade_text = cells[grade_column] if grade_column is not None and grade_column < len(cells) else ""
                valid_grade = re.match(r"^([ABC])(?:$|\s*·|[（(])", grade_text)
                no_grade = grade_text in {"—", "-"} and decision.startswith(("撤回", "待复核"))
                if current_disposition_table and not (valid_grade or no_grade):
                    if not allow_incomplete:
                        raise RuntimeError(f"LLM report is missing a valid final grade for {finding_id}")
                    warnings.append(f"final_disposition_grade_missing:{finding_id}")
                    continue
                if not current_disposition_table:
                    # Preserve legacy, non-authoritative table handling; canonicalization is
                    # scoped only to the authoritative final-disposition table.
                    decisions[finding_id] = (decision, reason)
                else:
                    finding_verdict = next((value for value in ("成立", "待复核", "撤回")
                                            if decision.startswith(value)), "")
                    row_record = {
                        "decision": decision,
                        "reason": reason,
                        "verdict": finding_verdict,
                        "grade": valid_grade.group(1) if valid_grade else None,
                        "rule": (cells[final_columns["rule"]]
                                 if "rule" in final_columns and final_columns["rule"] < len(cells) else ""),
                        "alias": bool(duplicate_merge_target),
                        "alias_kind": "duplicate_merge" if duplicate_merge_target else None,
                    }
                    if not row_record["alias"]:
                        row_record["alias"] = _same_fid_alias(row_record, finding_id)
                        if row_record["alias"]:
                            row_record["alias_kind"] = "same_fid"
                    existing_rows = disposition_rows.setdefault(finding_id, [])
                    if finding_id in conflicted_disposition_ids:
                        existing_rows.append(row_record)
                        continue
                    if not existing_rows:
                        existing_rows.append(row_record)
                        disposition_row_ids.add(finding_id)
                        if row_record["alias"]:
                            # An alias may precede its canonical row; keep it pending until then.
                            continue
                        decisions[finding_id] = (decision, reason)
                    else:
                        prior_canonical = [row for row in existing_rows if not row["alias"]]
                        accepted_alias_pair = False
                        if row_record["alias"] and prior_canonical:
                            if row_record["alias_kind"] == "duplicate_merge":
                                compatible = all(
                                    row.get("rule") == row_record.get("rule")
                                    for row in prior_canonical
                                )
                            else:
                                compatible = (all(_compatible_alias_rows(row, row_record)
                                                  for row in prior_canonical)
                                              and all(_same_fid_alias(row, finding_id)
                                                      for row in existing_rows if row["alias"]))
                            existing_rows.append(row_record)
                            if compatible:
                                # The explicit same-FID alias is a reference to the canonical row,
                                # not a second disposition. Preserve the canonical decision.
                                continue
                        elif (not row_record["alias"] and not prior_canonical and all(
                            row.get("alias_kind") == "duplicate_merge"
                            and row.get("rule") == row_record.get("rule")
                            for row in existing_rows
                        )):
                            existing_rows.append(row_record)
                            decisions[finding_id] = (decision, reason)
                            accepted_alias_pair = True
                        elif not row_record["alias"] and not prior_canonical and all(
                            row["alias"] and _same_fid_alias(row, finding_id)
                            and _compatible_alias_rows(row, row_record)
                            for row in existing_rows
                        ):
                            existing_rows.append(row_record)
                            decisions[finding_id] = (decision, reason)
                            accepted_alias_pair = True
                        elif row_record["alias"] and not prior_canonical and all(
                            row["alias"] and _compatible_alias_rows(row, row_record)
                            for row in existing_rows
                        ):
                            existing_rows.append(row_record)
                            continue
                        else:
                            existing_rows.append(row_record)
                        if not accepted_alias_pair:
                            if not allow_incomplete:
                                raise RuntimeError(f"LLM report contains duplicate final dispositions: {finding_id}")
                            decisions.pop(finding_id, None)
                            conflicted_disposition_ids.add(finding_id)
                            warning = f"final_disposition_duplicated:{finding_id}"
                            if warning not in warnings:
                                warnings.append(warning)
                            continue
                if (re.search(r"不另计|不再计|不重复计|合并计", decision + " " + grade_text)
                        or re.fullmatch(r"成立[（(]重复[）)]", decision)
                        or re.search(r"(?:本行|本条|该候选|该项)(?:不另计|不再计|不重复计)", reason)):
                    duplicate_ids.add(finding_id)
                for field, column in final_columns.items():
                    if column < len(cells) and cells[column] not in {"", "—", "-"}:
                        findings_by_id[finding_id][field] = cells[column]
                        if field == "title":
                            findings_by_id[finding_id]["problem"] = cells[column]
        if finding_id and (current_disposition_table or not disposition_table_seen) and grade_column is not None and grade_column < len(cells):
            grade = re.match(r"^([ABC])(?:$|\s*·|[（(])", cells[grade_column])
            if grade:
                findings_by_id[finding_id]["severity"] = grade.group(1)
    missing_disposition_reason = "模型未提供最终复核结论"
    if candidate_mapping_table_seen and not disposition_table_seen:
        if not allow_incomplete:
            raise RuntimeError("LLM report is missing its authoritative final-disposition table")
        disposition_table_seen = True
        warnings.append("final_disposition_table_missing")
        missing_disposition_reason = "最终问题清单缺失，无法确认每个问题的最终结论。"
    missing_dispositions: list[str] = []
    if disposition_table_seen:
        missing_dispositions = sorted(set(findings_by_id) - set(decisions))
        if missing_dispositions:
            if not allow_incomplete:
                raise RuntimeError(f"LLM report is missing final dispositions: {', '.join(missing_dispositions)}")
            warnings.append(f"missing_final_dispositions:{','.join(missing_dispositions)}")
        unknown = sorted(disposition_row_ids - set(findings_by_id))
        if unknown:
            if not allow_incomplete:
                raise RuntimeError(f"LLM report has final dispositions without detailed evidence: {', '.join(unknown)}")
            warnings.append(f"final_dispositions_without_evidence:{','.join(unknown)}")
    withdrawn_findings, review_findings, duplicate_findings = [], [], []
    for finding_id, (decision, reason) in decisions.items():
        if finding_id in duplicate_ids or decision.startswith(("撤回", "待复核")):
            finding = findings_by_id.pop(finding_id)
            finding.update({"review_status": decision, "review_reason": reason})
            destination = duplicate_findings if finding_id in duplicate_ids else withdrawn_findings if decision.startswith("撤回") else review_findings
            destination.append(finding)
    if allow_incomplete:
        for finding_id in missing_dispositions:
            finding = findings_by_id.pop(finding_id)
            finding.update({
                "review_status": "待复核",
                "review_reason": (
                    "同一问题的最终结论或等级存在冲突，需人工复核。"
                    if finding_id in conflicted_disposition_ids else missing_disposition_reason
                ),
            })
            if candidate_mapping_table_seen and not decisions:
                finding["severity"] = ""
            review_findings.append(finding)
    ids = list(findings_by_id)
    grade_summary = {grade: sum(1 for item in findings_by_id.values() if item["severity"] == grade) for grade in ("A", "B", "C")}
    verification = {"verdict": verdict, "counts": counts, "results": rows,
                    "findings": list(findings_by_id.values()), "finding_ids": ids}
    if decisions or missing_dispositions:
        verification.update({"withdrawn_findings": withdrawn_findings, "review_findings": review_findings,
                             "duplicate_findings": duplicate_findings})
    if allow_incomplete:
        verification.update({
            "completion_status": "needs_review" if warnings else "complete",
            "warnings": warnings,
            "completeness": {
                "overall_verdict": overall_verdict_complete,
                "coverage_table": coverage is not None,
                "required_rules": len(required_ids),
                "reported_rules": len(required_ids) - len(missing_rules),
                "missing_rules": missing_rules,
            },
        })
    summary = {"findings_total": len(ids), "findings_review": counts["REVIEW"], "grade_summary": grade_summary}
    return verification, summary


async def _run_batch(
    host: Any,
    store: HostDocumentRepository,
    document_id: str,
    rules: list[batch_audit.Rule],
    chunk: batch_audit.TextChunk,
    total_chunks: int,
    total_pages: int = 0,
    rule_packs: list[str] | None = None,
) -> list[batch_audit.Verdict]:
    """Judge one rule batch against one chunk, asking again for rules left out."""
    agent = getattr(host, "agent", None)
    if agent is None:
        raise ProviderError("Agent runtime is unavailable", status_code=503, code="agent_unavailable")
    scripts_dir = str(_skill_dir() / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from audit_project_prompts import render_prompt_template

    collected: dict[str, batch_audit.Verdict] = {}
    retry_note = ""
    last_error = ""
    for _attempt in range(BATCH_ATTEMPTS):
        pending = [rule for rule in rules if rule.rule_id not in collected]
        if not pending:
            break
        prompt = batch_audit.build_prompt(
            pending, chunk, total_chunks, retry_note, total_pages, rule_packs or (),
        )
        handle = await agent.start_run(
            prompt=prompt,
            metadata={"document_id": document_id, "rules": ",".join(rule.rule_id for rule in pending)},
        )
        await store.update(document_id, run_id=handle.run_id)
        snapshot = await handle.wait()
        if snapshot.get("status") != "succeeded":
            error = snapshot.get("error") or {}
            last_error = str(error.get("message") or error.get("code") or "run_failed")
            retry_note = render_prompt_template("batch-error-retry.md", ERROR=last_error[:120])
        else:
            parsed = batch_audit.parse_answer(str(snapshot.get("final_answer") or ""), pending)
            collected.update({item.rule: item for item in parsed})
            last_error = "" if parsed else "model returned no parsable verdicts"
            retry_note = render_prompt_template("batch-missing-retry.md")
        if collected and len(collected) < len(rules):
            logger.warning(
                "Audit batch missing rules for %s %s: %s",
                document_id,
                chunk.label,
                ",".join(rule.rule_id for rule in rules if rule.rule_id not in collected),
            )
    verdicts = [collected[rule.rule_id] for rule in rules if rule.rule_id in collected]
    for rule in rules:
        if rule.rule_id in collected:
            continue
        verdicts.append(
            batch_audit.Verdict(
                rule=rule.rule_id,
                verdict="REVIEW",
                severity=rule.severity,
                problem=f"自动判定失败：{last_error[:160] or '模型未返回结构化结果'}",
            )
        )
    return verdicts


async def _terminate_async_proc_tree(proc: Any) -> None:
    """Terminate an asyncio subprocess and any child process tree cleanly."""
    if getattr(proc, "returncode", None) is not None:
        return
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and pid:
        sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").strip()
        tk_exe = (
            str(Path(sys_root) / "System32" / "taskkill.exe")
            if sys_root and (Path(sys_root) / "System32" / "taskkill.exe").is_file()
            else "taskkill"
        )
        try:
            killer = await asyncio.create_subprocess_exec(
                tk_exe, "/F", "/T", "/PID", str(pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(killer.wait(), timeout=10)
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        await proc.communicate()
    except Exception:
        pass


async def _extract_document(document: dict[str, Any], extract_dir: Path) -> tuple[Path, dict[str, Any]]:
    """Extract page text with the skill script and return its markdown and manifest."""
    script = _skill_dir() / "scripts" / "extract_report.py"
    if not script.is_file():
        raise ProviderError("Document extraction tool is missing", status_code=500, code="extract_tool_missing")
    if extract_dir.is_dir():
        await run_in_bg_audit(shutil.rmtree, extract_dir, True)
    extract_dir.parent.mkdir(parents=True, exist_ok=True)
    extract_timeout = max(30, int(os.environ.get("AUDIT_EXTRACT_SUBPROC_TIMEOUT_SECONDS", "420")))
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(script), str(document["file_path"]), "--out", str(extract_dir), "--no-images",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=extract_timeout)
    except asyncio.TimeoutError as exc:
        await _terminate_async_proc_tree(proc)
        raise ProviderError(f"文档文本提取超时（超过 {extract_timeout}s）", status_code=422, code="extract_timeout") from exc
    except asyncio.CancelledError:
        await _terminate_async_proc_tree(proc)
        raise
    markdown_files = sorted(extract_dir.glob("*/document.md"), key=lambda item: item.stat().st_mtime)
    if proc.returncode != 0 or not markdown_files:
        detail = stderr.decode("utf-8", "replace").strip()[-300:] or stdout.decode("utf-8", "replace").strip()[-300:]
        raise ProviderError(f"文档文本提取失败：{detail or 'no output'}", status_code=422, code="extract_failed")
    markdown_path = markdown_files[-1]
    manifest: dict[str, Any] = {}
    manifest_path = markdown_path.parent / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    return markdown_path, manifest


async def _render_report(source: Path, destination: Path, report_no: str = "") -> None:
    """Render the audit markdown into the deliverable HTML report."""
    script = _skill_dir() / "scripts" / "render_report.py"
    destination.parent.mkdir(parents=True, exist_ok=True)
    clean_no = str(report_no or "").strip()
    cmd = [sys.executable, str(script), str(source), "--out", str(destination), "--delivery"]
    if clean_no and clean_no not in {"—", "-", "未提供"}:
        cmd.extend(["--title", f"{clean_no}审核报告"])
    render_timeout = max(30, int(os.environ.get("AUDIT_RENDER_SUBPROC_TIMEOUT_SECONDS", "180")))
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(source.parent),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=render_timeout)
    except asyncio.TimeoutError as exc:
        await _terminate_async_proc_tree(proc)
        raise ProviderError(f"审核报告渲染超时（超过 {render_timeout}s）", status_code=500, code="render_timeout") from exc
    except asyncio.CancelledError:
        await _terminate_async_proc_tree(proc)
        raise
    if proc.returncode != 0 or not destination.is_file():
        detail = stderr.decode("utf-8", "replace").strip()[-300:]
        raise ProviderError(f"审核报告渲染失败：{detail or 'no output'}", status_code=500, code="render_failed")


def _skill_dir() -> Path:
    """Return the bundled audit-report skill directory."""
    return Path(__file__).resolve().parents[1] / "skills" / "audit-report"


async def _progress(store: HostDocumentRepository, document_id: str, progress: int | None, text: str) -> None:
    from app.atlasclaw.core.provider_storage import ProviderStorageConflict

    fields: dict[str, Any] = {"progress_text": str(text or "")[:200]}
    if progress is not None:
        fields["progress"] = int(progress)
    for attempt in range(3):
        try:
            await store.update(document_id, **fields)
            return
        except ProviderStorageConflict:
            if attempt < 2:
                await asyncio.sleep(0.05 * (attempt + 1))
    # A missed progress notification must not abort an otherwise valid audit stage.
    logger.warning("Skipped audit progress update for %s after repeated database conflicts", document_id)
