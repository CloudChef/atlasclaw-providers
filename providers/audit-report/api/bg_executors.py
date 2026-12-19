# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Dedicated bounded background thread pools for AI audit and document desensitization.

Isolating background CPU/IO work from Python's default ``asyncio.to_thread``
executor guarantees that foreground HTTP routes (login, document list, interactive
PDF previews, uploads, and admin audit queries) never queue behind background
PyMuPDF rasterization, LibreOffice conversion, OCR, or Word report rendering.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextvars
import functools
import os
import sys
import threading
from typing import Any, Callable

from pathlib import Path

_INIT_LOCK = threading.Lock()
_LOADED_MTIME_NS = Path(__file__).stat().st_mtime_ns if Path(__file__).is_file() else 0


def bg_audit_worker_count() -> int:
    """Bounded worker count for background AI audit local CPU/IO tasks."""
    raw = os.environ.get("AUDIT_BG_WORKER_THREADS", "").strip()
    if raw:
        try:
            return max(1, min(32, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return max(2, min(6, max(2, cpus - 2)))


def bg_desens_worker_count() -> int:
    """Bounded worker count for background document/standard desensitization tasks."""
    raw = os.environ.get("AUDIT_BG_DESENS_THREADS", "").strip()
    if raw:
        try:
            return max(1, min(16, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return max(2, min(4, max(2, cpus // 2)))


def bg_preview_worker_count() -> int:
    """Bounded worker count for interactive previews, upload probing, and lightweight checks."""
    raw = os.environ.get("AUDIT_BG_PREVIEW_THREADS", "").strip()
    if raw:
        try:
            return max(1, min(16, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return max(2, min(6, max(4, cpus // 2)))


def bg_admin_worker_count() -> int:
    """Bounded worker count for admin audit ledger inspection, ZIP archiving, and admin previews."""
    raw = os.environ.get("AUDIT_BG_ADMIN_THREADS", "").strip()
    if raw:
        try:
            return max(1, min(12, int(raw)))
        except ValueError:
            pass
    return 3


def get_bg_audit_executor() -> ThreadPoolExecutor:
    """Return the process-wide singleton executor for background audit work."""
    pool = getattr(sys, "_atlasclaw_bg_audit_executor", None)
    if isinstance(pool, ThreadPoolExecutor) and not getattr(pool, "_shutdown", False):
        return pool
    with _INIT_LOCK:
        pool = getattr(sys, "_atlasclaw_bg_audit_executor", None)
        if not isinstance(pool, ThreadPoolExecutor) or getattr(pool, "_shutdown", False):
            pool = ThreadPoolExecutor(
                max_workers=bg_audit_worker_count(),
                thread_name_prefix="audit-bg-worker",
            )
            setattr(sys, "_atlasclaw_bg_audit_executor", pool)
    return pool


def get_bg_desens_executor() -> ThreadPoolExecutor:
    """Return the process-wide singleton executor for background desensitization work."""
    pool = getattr(sys, "_atlasclaw_bg_desens_executor", None)
    if isinstance(pool, ThreadPoolExecutor) and not getattr(pool, "_shutdown", False):
        return pool
    with _INIT_LOCK:
        pool = getattr(sys, "_atlasclaw_bg_desens_executor", None)
        if not isinstance(pool, ThreadPoolExecutor) or getattr(pool, "_shutdown", False):
            pool = ThreadPoolExecutor(
                max_workers=bg_desens_worker_count(),
                thread_name_prefix="audit-bg-desens",
            )
            setattr(sys, "_atlasclaw_bg_desens_executor", pool)
    return pool


def get_bg_preview_executor() -> ThreadPoolExecutor:
    """Return the process-wide singleton executor for interactive previews and upload checks."""
    pool = getattr(sys, "_atlasclaw_bg_preview_executor", None)
    if isinstance(pool, ThreadPoolExecutor) and not getattr(pool, "_shutdown", False):
        return pool
    with _INIT_LOCK:
        pool = getattr(sys, "_atlasclaw_bg_preview_executor", None)
        if not isinstance(pool, ThreadPoolExecutor) or getattr(pool, "_shutdown", False):
            pool = ThreadPoolExecutor(
                max_workers=bg_preview_worker_count(),
                thread_name_prefix="audit-bg-preview",
            )
            setattr(sys, "_atlasclaw_bg_preview_executor", pool)
    return pool


def get_bg_admin_executor() -> ThreadPoolExecutor:
    """Return the process-wide singleton executor for admin audit inspection and archiving."""
    pool = getattr(sys, "_atlasclaw_bg_admin_executor", None)
    if isinstance(pool, ThreadPoolExecutor) and not getattr(pool, "_shutdown", False):
        return pool
    with _INIT_LOCK:
        pool = getattr(sys, "_atlasclaw_bg_admin_executor", None)
        if not isinstance(pool, ThreadPoolExecutor) or getattr(pool, "_shutdown", False):
            pool = ThreadPoolExecutor(
                max_workers=bg_admin_worker_count(),
                thread_name_prefix="audit-bg-admin",
            )
            setattr(sys, "_atlasclaw_bg_admin_executor", pool)
    return pool


async def run_in_bg_audit(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Execute *func* on the dedicated background audit thread pool with contextvars preserved."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_bg_audit_executor(), call)


async def run_in_bg_desens(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Execute *func* on the dedicated background desensitization thread pool with contextvars preserved."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_bg_desens_executor(), call)


async def run_in_bg_preview(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Execute *func* on the dedicated preview/upload thread pool so foreground & batch tasks stay isolated."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_bg_preview_executor(), call)


async def run_in_bg_admin(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Execute *func* on the dedicated admin audit thread pool."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_bg_admin_executor(), call)
