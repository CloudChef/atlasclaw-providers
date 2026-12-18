# -*- coding: utf-8 -*-
"""Shared bounded background executor helper for audit-report skill scripts.

Shares ``sys._atlasclaw_bg_audit_executor`` with ``api/bg_executors.py`` when
hosted inside AtlasClaw so skill-level PDF rasterization, text extraction,
precheck operators, and DOCX/HTML delivery never occupy Python's foreground
default ``asyncio.to_thread`` executor.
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

_INIT_LOCK = threading.Lock()


def _bg_worker_count() -> int:
    raw = os.environ.get("AUDIT_BG_WORKER_THREADS", "").strip()
    if raw:
        try:
            return max(1, min(32, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return max(2, min(6, max(2, cpus - 2)))


def get_bg_audit_executor() -> ThreadPoolExecutor:
    pool = getattr(sys, "_atlasclaw_bg_audit_executor", None)
    if isinstance(pool, ThreadPoolExecutor) and not getattr(pool, "_shutdown", False):
        return pool
    with _INIT_LOCK:
        pool = getattr(sys, "_atlasclaw_bg_audit_executor", None)
        if not isinstance(pool, ThreadPoolExecutor) or getattr(pool, "_shutdown", False):
            pool = ThreadPoolExecutor(
                max_workers=_bg_worker_count(),
                thread_name_prefix="audit-bg-worker",
            )
            setattr(sys, "_atlasclaw_bg_audit_executor", pool)
    return pool


async def run_bg_audit(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Run *func* on the dedicated background audit executor with contextvars preserved."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_bg_audit_executor(), call)
